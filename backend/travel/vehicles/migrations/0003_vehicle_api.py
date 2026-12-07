"""Database rules the vehicles API relies on (work-order item 23, T21, D-240).

1. `app.vehicle_plate_matches(v, last4)`: "is it this one?" Compares the last four characters
   of a vehicle's plate with a guess and answers only true or false. SECURITY DEFINER, because
   the plate is in `vehicles_vehicleprivate`, which only the managing user can read. It answers
   false for a vehicle the caller can't see (a hidden one, a missing id), so it never reveals
   that a vehicle exists, and it can only test a guess against one vehicle the caller already
   sees: it can't look a plate up. The API rate-limits the guesses (a rolled-back transaction
   would undo a counter kept here).
2. `app.replace_vehicle_ownership(v, periods)`: the ownership history is replaced as a whole.
   Row by row under RLS this fails half way: deleting the current period changes the vehicle's
   managing user (`app.vehicle_manager`) before the new periods are written. The function
   checks the caller's right once, at the start, and every owner person must be visible to
   the caller (a guessed id would otherwise put a private person's name on a vehicle the
   family sees). The deferred triggers of migration 0002 still check, at commit, that the
   periods leave no gap and no vehicle without an owner; the exclusion constraint refuses
   overlaps.
3. `app.merge_vehicle(source, target, use_source_ownership)`: a duplicate is folded into the
   vehicle that stays. Both must be managed by the caller. Every leg that names the source
   (on anyone's trip; the caller learns nothing about them) moves to the target, vehicles
   already merged into the source now point at the target, the source keeps its rows and gets
   `merged_into`. With `use_source_ownership` the target's history is replaced by a copy of
   the source's. Plate and VIN fill the target's blanks only when one account manages both,
   so a merge never shows one user's plate to another. Each merge is written to the audit log
   with the moved leg ids and the target's replaced history, so it can be undone by hand.
4. A vehicle that a leg names, or that others were merged into, can't be deleted: the foreign
   keys would silently clear other people's legs (referential actions bypass RLS).
5. Direct writes to ownership periods (as `travel_app`) may name only a person the caller can
   see, like trip participants (trips migration 0003). The owner role is exempt.
"""

from django.db import migrations

FORWARD = r"""
CREATE FUNCTION app.vehicle_plate_matches(v bigint, last4 text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT coalesce(
    app.can_create() AND app.can_view_vehicle(v)
    AND length(regexp_replace(coalesce(last4, ''), '[^A-Za-z0-9]', '', 'g')) BETWEEN 1 AND 4
    AND EXISTS (
      SELECT 1 FROM vehicles_vehicleprivate p
       WHERE p.vehicle_id = v AND p.plate_last4 <> ''
         AND upper(p.plate_last4)
             = upper(regexp_replace(last4, '[^A-Za-z0-9]', '', 'g'))),
    false)
$$;

CREATE FUNCTION app.replace_vehicle_ownership(v bigint, periods jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  e jsonb;
BEGIN
  IF NOT app.can_create() OR NOT app.can_view_vehicle(v) OR NOT app.can_manage_vehicle(v) THEN
    RAISE EXCEPTION 'only the vehicle''s managing user changes its owners'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF jsonb_typeof(periods) IS DISTINCT FROM 'array' OR jsonb_array_length(periods) = 0 THEN
    RAISE EXCEPTION 'a vehicle needs at least one owner' USING ERRCODE = 'check_violation';
  END IF;
  FOR e IN SELECT * FROM jsonb_array_elements(periods) LOOP
    IF nullif(e->>'owner_person_id', '') IS NOT NULL
       AND NOT app.can_view_person((e->>'owner_person_id')::bigint) THEN
      RAISE EXCEPTION 'unknown person' USING ERRCODE = 'insufficient_privilege';
    END IF;
  END LOOP;
  DELETE FROM vehicles_vehicleownership WHERE vehicle_id = v;
  INSERT INTO vehicles_vehicleownership
    (vehicle_id, owner_person_id, outside_owner_name, outside_owner_kind, valid_from, valid_to,
     created_by_id, created_at)
  SELECT v, nullif(x->>'owner_person_id', '')::bigint, coalesce(x->>'outside_owner_name', ''),
         coalesce(x->>'outside_owner_kind', ''), nullif(x->>'valid_from', '')::date,
         nullif(x->>'valid_to', '')::date, app.user_id(), now()
    FROM jsonb_array_elements(periods) AS p(x);
END $$;

CREATE FUNCTION app.merge_vehicle(source bigint, target bigint, use_source_ownership boolean)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  moved bigint[];
  replaced jsonb;
  filled text[] := '{}';
  src vehicles_vehicleprivate;
BEGIN
  IF NOT app.can_create()
     OR NOT app.can_view_vehicle(source) OR NOT app.can_manage_vehicle(source)
     OR NOT app.can_view_vehicle(target) OR NOT app.can_manage_vehicle(target) THEN
    RAISE EXCEPTION 'only the managing user of both vehicles merges them'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF source = target THEN
    RAISE EXCEPTION 'a vehicle can''t be merged into itself' USING ERRCODE = 'check_violation';
  END IF;
  IF EXISTS (SELECT 1 FROM vehicles_vehicle
              WHERE id IN (source, target) AND merged_into_id IS NOT NULL) THEN
    RAISE EXCEPTION 'that vehicle was already merged' USING ERRCODE = 'check_violation';
  END IF;
  -- Serialize merges and leg edits that name either vehicle.
  PERFORM 1 FROM vehicles_vehicle WHERE id IN (source, target) ORDER BY id FOR UPDATE;

  WITH m AS (
    UPDATE trips_leg SET vehicle_id = target, updated_at = now()
     WHERE vehicle_id = source RETURNING id)
  SELECT coalesce(array_agg(id ORDER BY id), '{}') INTO moved FROM m;
  UPDATE vehicles_vehicle SET merged_into_id = target, updated_at = now()
   WHERE merged_into_id = source;

  IF use_source_ownership THEN
    SELECT coalesce(jsonb_agg(to_jsonb(o) - 'id' ORDER BY o.valid_from NULLS FIRST), '[]')
      INTO replaced FROM vehicles_vehicleownership o WHERE o.vehicle_id = target;
    DELETE FROM vehicles_vehicleownership WHERE vehicle_id = target;
    INSERT INTO vehicles_vehicleownership
      (vehicle_id, owner_person_id, outside_owner_name, outside_owner_kind, valid_from,
       valid_to, created_by_id, created_at)
    SELECT target, owner_person_id, outside_owner_name, outside_owner_kind, valid_from,
           valid_to, app.user_id(), now()
      FROM vehicles_vehicleownership WHERE vehicle_id = source;
  END IF;

  IF app.vehicle_manager(source) = app.vehicle_manager(target) THEN
    SELECT * INTO src FROM vehicles_vehicleprivate WHERE vehicle_id = source;
    IF FOUND AND (src.plate <> '' OR src.plate_last4 <> '' OR src.vin <> '') THEN
      INSERT INTO vehicles_vehicleprivate (vehicle_id, plate, plate_last4, vin)
      VALUES (target, '', '', '') ON CONFLICT (vehicle_id) DO NOTHING;
      UPDATE vehicles_vehicleprivate t SET
        plate = CASE WHEN t.plate = '' AND t.plate_last4 = '' THEN src.plate ELSE t.plate END,
        plate_last4 = CASE WHEN t.plate = '' AND t.plate_last4 = ''
                           THEN src.plate_last4 ELSE t.plate_last4 END,
        vin = CASE WHEN t.vin = '' THEN src.vin ELSE t.vin END
       WHERE t.vehicle_id = target;
      filled := array_remove(ARRAY[
        CASE WHEN src.plate_last4 <> '' THEN 'plate' END,
        CASE WHEN src.vin <> '' THEN 'vin' END], NULL);
    END IF;
  END IF;

  UPDATE vehicles_vehicle t SET
    merged_into_id = CASE WHEN t.id = source THEN target ELSE t.merged_into_id END,
    photo_id = CASE WHEN t.id = target THEN coalesce(t.photo_id, s.photo_id) ELSE t.photo_id END,
    updated_at = now()
    FROM vehicles_vehicle s
   WHERE s.id = source AND t.id IN (source, target);

  INSERT INTO accounts_auditlog (actor_id, action, object_type, object_id, at, details)
  VALUES (app.user_id(), 'vehicle_merge', 'vehicle', target::text, now(),
          jsonb_build_object('source', source, 'target', target, 'legs_moved', to_jsonb(moved),
                             'use_source_ownership', use_source_ownership,
                             'replaced_ownership', replaced,
                             'private_copied_if_blank', to_jsonb(filled)));
END $$;

CREATE FUNCTION app.guard_vehicle_delete() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM trips_leg WHERE vehicle_id = OLD.id)
     OR EXISTS (SELECT 1 FROM vehicles_vehicle WHERE merged_into_id = OLD.id) THEN
    RAISE EXCEPTION 'vehicle % is in use: merge or hide it instead', OLD.id
      USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN OLD;
END $$;
CREATE TRIGGER vehicle_delete_guard BEFORE DELETE ON vehicles_vehicle
FOR EACH ROW EXECUTE FUNCTION app.guard_vehicle_delete();

CREATE FUNCTION app.guard_ownership_person() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF current_user <> 'travel_owner' AND NEW.owner_person_id IS NOT NULL
     AND (TG_OP = 'INSERT' OR NEW.owner_person_id IS DISTINCT FROM OLD.owner_person_id)
     AND NOT app.can_view_person(NEW.owner_person_id) THEN
    RAISE EXCEPTION 'unknown person' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER ownership_person_guard BEFORE INSERT OR UPDATE OF owner_person_id
ON vehicles_vehicleownership FOR EACH ROW EXECUTE FUNCTION app.guard_ownership_person();
"""

REVERSE = r"""
DROP TRIGGER ownership_person_guard ON vehicles_vehicleownership;
DROP FUNCTION app.guard_ownership_person();
DROP TRIGGER vehicle_delete_guard ON vehicles_vehicle;
DROP FUNCTION app.guard_vehicle_delete();
DROP FUNCTION app.merge_vehicle(bigint, bigint, boolean);
DROP FUNCTION app.replace_vehicle_ownership(bigint, jsonb);
DROP FUNCTION app.vehicle_plate_matches(bigint, text);
"""


class Migration(migrations.Migration):
    dependencies = [
        ("vehicles", "0002_ownership_continuity"),
        ("core", "0003_job_user_enumerator"),
        ("trips", "0010_tripdetection"),
        ("accounts", "0001_initial"),
    ]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
