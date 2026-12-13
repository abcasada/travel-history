"""Transfers: handing trips and vehicles to another account (work-order item 35, T36, D-360).

1. `trips_transferoffer` gets `summary` (what the offerer shows the recipient), `expires_at`
   (30 days by default; a pending offer past it counts as expired everywhere) and the
   `withdrawn` and `expired` statuses; one pending offer per trip or vehicle.
2. Row-level security replaces core 0002's: an offer is read by its offerer and its recipient
   only (no longer the Admin: a private trip's title is in the summary); rows are never
   inserted or deleted directly (`app.offer_transfers` makes them; they are the history of who
   gave what to whom). A plain update may only decline (the recipient) or withdraw (the
   offerer) a pending offer, or mark one past its date expired (a guard trigger); accepting is
   only `app.accept_transfer_offers`.
3. `app.offer_transfers(recipient, trips, vehicles, expires)`: SECURITY DEFINER, because a
   Viewer may hand on the trips they own (frozen since trips 0013, and this is the only way to
   pass them on) but can't lock them for update under RLS. It checks, after locking each row,
   that the caller owns each confirmed trip / manages each unmerged vehicle, that the
   recipient is an active Admin or Member other than the caller, and that nothing is offered
   twice. One batch id per call (a bulk offer from the trip list is one batch).
4. `app.accept_transfer_offers(ids)`: one transaction, SECURITY DEFINER, because the recipient
   has no right to update a trip they don't own yet (`trip_update` needs the owner), and the
   owner change itself is closed to everyone else (core 0002's guard). It checks inside that
   the caller is an Admin or Member, that every offer is theirs, pending and not expired, and
   that each trip is still the offerer's (each vehicle still managed by them). A trip changes
   `owner` only: nothing is recomputed (routes untouched, rule 5), contributions keep their
   authors, consent is unchanged, participants stay (the old owner keeps seeing the trip only
   if their person is on it or it is shared with the family). The purpose moves to the
   recipient's purpose of the same name (made if they have none), since a trip takes only its
   owner's purposes. Detection evidence, drawn from the old owner's raw history, is dropped and
   its fingerprint remembered as rejected (as a join does). A vehicle's `created_by` becomes
   the recipient; if today's owner is a person with an account (the offerer's), the
   recipient's person owns it from today. One audit row lists every moved id.
5. Trips: a pending offer refuses a merge or join (trips 0014, now through
   `app.transfer_pending`, which ignores expired offers); deleting a trip or a vehicle
   withdraws its offers; merging a vehicle that is offered (either side) is refused.
6. Vehicles: the instant handover of item 23 (D-240) is replaced by offers for people with
   accounts. `app.replace_vehicle_ownership` refuses a history whose new managing user is
   another account reached through today's owner person, and a direct write of a period that
   makes another account today's owner is refused; recording a person without an account (or
   an outside owner) is unchanged. `created_by` changes only through a transfer.
"""

import django.utils.timezone
from django.db import migrations, models

FORWARD = r"""
DROP POLICY transfer_select ON trips_transferoffer;
DROP POLICY transfer_insert ON trips_transferoffer;
DROP POLICY transfer_update ON trips_transferoffer;
DROP POLICY transfer_delete ON trips_transferoffer;
CREATE POLICY transfer_select ON trips_transferoffer FOR SELECT TO travel_app
  USING (app.is_family() AND (from_user_id = app.user_id() OR to_user_id = app.user_id()));
CREATE POLICY transfer_insert ON trips_transferoffer FOR INSERT TO travel_app
  WITH CHECK (false);
CREATE POLICY transfer_update ON trips_transferoffer FOR UPDATE TO travel_app
  USING (app.is_family() AND (from_user_id = app.user_id() OR to_user_id = app.user_id()))
  WITH CHECK (app.is_family() AND (from_user_id = app.user_id() OR to_user_id = app.user_id()));
CREATE POLICY transfer_delete ON trips_transferoffer FOR DELETE TO travel_app
  USING (false);

CREATE FUNCTION app.guard_transfer_offer() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF current_user = 'travel_owner' THEN
    RETURN NEW;
  END IF;
  IF (NEW.from_user_id, NEW.to_user_id, NEW.kind, NEW.object_id, NEW.batch, NEW.summary,
      NEW.created_at, NEW.expires_at)
     IS DISTINCT FROM (OLD.from_user_id, OLD.to_user_id, OLD.kind, OLD.object_id, OLD.batch,
                       OLD.summary, OLD.created_at, OLD.expires_at) THEN
    RAISE EXCEPTION 'an offer''s content is fixed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NEW.status = OLD.status AND NEW.decided_at IS NOT DISTINCT FROM OLD.decided_at THEN
    RETURN NEW;
  END IF;
  IF OLD.status <> 'pending' OR NOT (
       (NEW.status = 'declined' AND OLD.to_user_id = app.user_id())
    OR (NEW.status = 'withdrawn' AND OLD.from_user_id = app.user_id())
    OR (NEW.status = 'expired' AND OLD.expires_at <= now())) THEN
    RAISE EXCEPTION 'only the recipient declines and only the offerer withdraws a pending offer'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  NEW.decided_at := now();
  RETURN NEW;
END $$;
CREATE TRIGGER transfer_offer_guard BEFORE UPDATE ON trips_transferoffer
FOR EACH ROW EXECUTE FUNCTION app.guard_transfer_offer();

-- Who may receive: an active Admin or Member other than the caller (Viewers own nothing new:
-- a trip they received would be frozen at once).
CREATE FUNCTION app.can_receive_transfer(u bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT coalesce(app.is_family() AND u <> app.user_id() AND EXISTS (
    SELECT 1 FROM accounts_user
     WHERE id = u AND is_active AND role IN ('admin', 'member')), false)
$$;

CREATE FUNCTION app.transfer_recipient_ids() RETURNS SETOF bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT id FROM accounts_user
   WHERE app.is_family() AND is_active AND role IN ('admin', 'member')
     AND id <> app.user_id()
   ORDER BY id
$$;

-- A trip or vehicle the caller can see waits for an answer to a transfer offer.
CREATE FUNCTION app.transfer_pending(k text, o bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT coalesce(
    CASE k WHEN 'trip' THEN app.can_view_trip(o) WHEN 'vehicle' THEN app.can_view_vehicle(o)
           ELSE false END
    AND EXISTS (SELECT 1 FROM trips_transferoffer
                 WHERE kind = k AND object_id = o AND status = 'pending'
                   AND expires_at > now()), false)
$$;

-- The account linked to a person, if active (the directory shows the same to the family).
CREATE FUNCTION app.person_active_account(p bigint) RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT id FROM accounts_user WHERE app.is_family() AND person_id = p AND is_active LIMIT 1
$$;

-- Trips 0014's lock, with expired offers no longer blocking.
CREATE OR REPLACE FUNCTION app.lock_trips_for_merge(s bigint, o bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF s IS NULL OR o IS NULL OR s = o THEN
    RAISE EXCEPTION 'a trip can''t be merged with itself' USING ERRCODE = 'check_violation';
  END IF;
  IF NOT (app.can_merge_trips(s, o) OR app.can_join_trip(s, o)) THEN
    RAISE EXCEPTION 'not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  PERFORM 1 FROM trips_trip WHERE id IN (s, o) ORDER BY id FOR UPDATE;
  PERFORM pg_advisory_xact_lock(hashtextextended('trips_leg.sequence:' || least(s, o), 0));
  PERFORM pg_advisory_xact_lock(hashtextextended('trips_leg.sequence:' || greatest(s, o), 0));
  IF app.transfer_pending('trip', s) OR app.transfer_pending('trip', o) THEN
    RAISE EXCEPTION 'a transfer of one of these trips is waiting for an answer'
      USING ERRCODE = 'object_in_use';
  END IF;
END $$;

CREATE FUNCTION app.offer_transfers(recipient bigint, trip_ids bigint[], vehicle_ids bigint[],
                                    expires timestamptz) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  me bigint := app.user_id();
  b uuid := gen_random_uuid();
  tids bigint[];
  vids bigint[];
  x bigint;
  t trips_trip;
  v vehicles_vehicle;
BEGIN
  IF NOT app.is_family() THEN
    RAISE EXCEPTION 'not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF recipient IS NULL OR NOT app.can_receive_transfer(recipient) THEN
    RAISE EXCEPTION 'only an active Admin or Member other than you can receive trips and vehicles'
      USING ERRCODE = 'check_violation';
  END IF;
  SELECT coalesce(array_agg(DISTINCT i ORDER BY i), '{}') INTO tids
    FROM unnest(coalesce(trip_ids, '{}')) AS i WHERE i IS NOT NULL;
  SELECT coalesce(array_agg(DISTINCT i ORDER BY i), '{}') INTO vids
    FROM unnest(coalesce(vehicle_ids, '{}')) AS i WHERE i IS NOT NULL;
  IF cardinality(tids) + cardinality(vids) = 0 THEN
    RAISE EXCEPTION 'nothing to offer' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  IF expires IS NULL OR expires <= now() OR expires > now() + interval '90 days' THEN
    RAISE EXCEPTION 'an offer lasts between a moment and 90 days'
      USING ERRCODE = 'invalid_parameter_value';
  END IF;

  PERFORM 1 FROM trips_trip WHERE id = ANY (tids) ORDER BY id FOR UPDATE;
  PERFORM 1 FROM vehicles_vehicle WHERE id = ANY (vids) ORDER BY id FOR UPDATE;
  UPDATE trips_transferoffer SET status = 'expired', decided_at = now()
   WHERE status = 'pending' AND expires_at <= now()
     AND ((kind = 'trip' AND object_id = ANY (tids))
          OR (kind = 'vehicle' AND object_id = ANY (vids)));

  FOREACH x IN ARRAY tids LOOP
    SELECT * INTO t FROM trips_trip WHERE id = x;
    IF NOT FOUND OR t.owner_id IS DISTINCT FROM me THEN
      RAISE EXCEPTION 'only a trip''s owner offers it' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF t.status <> 'confirmed' THEN
      RAISE EXCEPTION 'only confirmed trips can be offered' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM trips_transferoffer
                WHERE kind = 'trip' AND object_id = x AND status = 'pending') THEN
      RAISE EXCEPTION 'that trip is already offered to someone' USING ERRCODE = 'object_in_use';
    END IF;
    INSERT INTO trips_transferoffer
      (from_user_id, to_user_id, kind, object_id, status, batch, summary, created_at,
       expires_at)
    VALUES (me, recipient, 'trip', x, 'pending', b,
            jsonb_build_object('title', t.title, 'start_date', t.start_date,
                               'end_date', t.end_date),
            now(), expires);
  END LOOP;

  FOREACH x IN ARRAY vids LOOP
    SELECT * INTO v FROM vehicles_vehicle WHERE id = x;
    IF NOT FOUND OR app.vehicle_manager(x) IS DISTINCT FROM me THEN
      RAISE EXCEPTION 'only a vehicle''s managing user offers it'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF v.merged_into_id IS NOT NULL THEN
      RAISE EXCEPTION 'that vehicle was merged into another' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM vehicles_vehicleownership vo
                JOIN accounts_user u ON u.person_id = vo.owner_person_id AND u.is_active
               WHERE vo.vehicle_id = x
                 AND (vo.valid_from IS NULL OR vo.valid_from <= current_date)
                 AND (vo.valid_to IS NULL OR vo.valid_to > current_date))
       AND (SELECT person_id FROM accounts_user WHERE id = recipient) IS NULL THEN
      RAISE EXCEPTION 'they become its owner from today, so they need a person first (Me: Add me)'
        USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM trips_transferoffer
                WHERE kind = 'vehicle' AND object_id = x AND status = 'pending') THEN
      RAISE EXCEPTION 'that vehicle is already offered to someone'
        USING ERRCODE = 'object_in_use';
    END IF;
    INSERT INTO trips_transferoffer
      (from_user_id, to_user_id, kind, object_id, status, batch, summary, created_at,
       expires_at)
    VALUES (me, recipient, 'vehicle', x, 'pending', b,
            jsonb_build_object('name', coalesce(nullif(btrim(v.nickname), ''),
                                                nullif(concat_ws(' ', v.year::text,
                                                                 nullif(v.make, ''),
                                                                 nullif(v.model, '')), ''),
                                                'Vehicle')),
            now(), expires);
  END LOOP;
  RETURN b;
END $$;

CREATE FUNCTION app.accept_transfer_offers(ids bigint[]) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  me bigint := app.user_id();
  my_person bigint;
  wanted bigint[];
  o trips_transferoffer;
  t trips_trip;
  v vehicles_vehicle;
  cur vehicles_vehicleownership;
  pname text;
  pvis text;
  np bigint;
  trips bigint[] := '{}';
  vehicles bigint[] := '{}';
  offers bigint[] := '{}';
  givers bigint[] := '{}';
  purposes jsonb := '[]';
  detections bigint[] := '{}';
  ownership jsonb := '[]';
  audit bigint;
BEGIN
  IF NOT app.can_create() THEN
    RAISE EXCEPTION 'only Admins and Members receive trips and vehicles'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT coalesce(array_agg(DISTINCT i ORDER BY i), '{}') INTO wanted
    FROM unnest(coalesce(ids, '{}')) AS i WHERE i IS NOT NULL;
  IF cardinality(wanted) = 0 THEN
    RAISE EXCEPTION 'no offers given' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  PERFORM 1 FROM trips_transferoffer WHERE id = ANY (wanted) ORDER BY id FOR UPDATE;
  IF (SELECT count(*) FROM trips_transferoffer WHERE id = ANY (wanted) AND to_user_id = me)
     <> cardinality(wanted) THEN
    RAISE EXCEPTION 'not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT person_id INTO my_person FROM accounts_user WHERE id = me;

  FOR o IN SELECT * FROM trips_transferoffer WHERE id = ANY (wanted) ORDER BY kind, object_id
  LOOP
    IF o.status <> 'pending' THEN
      RAISE EXCEPTION 'that offer was already answered or withdrawn'
        USING ERRCODE = 'object_not_in_prerequisite_state';
    END IF;
    IF o.expires_at <= now() THEN
      RAISE EXCEPTION 'that offer has expired' USING ERRCODE = 'object_not_in_prerequisite_state';
    END IF;

    IF o.kind = 'trip' THEN
      SELECT * INTO t FROM trips_trip WHERE id = o.object_id FOR UPDATE;
      IF NOT FOUND OR t.owner_id <> o.from_user_id OR t.status <> 'confirmed' THEN
        RAISE EXCEPTION 'that trip is no longer theirs to give'
          USING ERRCODE = 'object_not_in_prerequisite_state';
      END IF;
      np := NULL;
      IF t.purpose_id IS NOT NULL THEN
        SELECT name, default_visibility INTO pname, pvis FROM trips_purpose WHERE id = t.purpose_id;
        SELECT id INTO np FROM trips_purpose WHERE owner_id = me AND lower(name) = lower(pname);
        IF np IS NULL THEN
          INSERT INTO trips_purpose (owner_id, name, default_visibility, sort, archived)
          VALUES (me, pname, pvis,
                  (SELECT coalesce(max(sort), 0) + 1 FROM trips_purpose WHERE owner_id = me),
                  false)
          RETURNING id INTO np;
          purposes := purposes || jsonb_build_object('trip', t.id, 'from', t.purpose_id,
                                                     'to', np, 'created', true);
        ELSE
          purposes := purposes || jsonb_build_object('trip', t.id, 'from', t.purpose_id,
                                                     'to', np, 'created', false);
        END IF;
      END IF;
      IF EXISTS (SELECT 1 FROM trips_tripdetection WHERE trip_id = t.id) THEN
        INSERT INTO trips_rejectedcandidate (owner_id, fingerprint, time_range, rejected_at)
        SELECT owner_id, fingerprint, time_range, now() FROM trips_tripdetection
         WHERE trip_id = t.id AND fingerprint <> ''
        ON CONFLICT (owner_id, fingerprint) DO NOTHING;
        DELETE FROM trips_tripdetection WHERE trip_id = t.id;
        detections := detections || t.id;
      END IF;
      UPDATE trips_trip SET owner_id = me, purpose_id = np, updated_at = now() WHERE id = t.id;
      trips := trips || t.id;

    ELSIF o.kind = 'vehicle' THEN
      SELECT * INTO v FROM vehicles_vehicle WHERE id = o.object_id FOR UPDATE;
      IF NOT FOUND OR v.merged_into_id IS NOT NULL
         OR app.vehicle_manager(v.id) IS DISTINCT FROM o.from_user_id THEN
        RAISE EXCEPTION 'that vehicle is no longer theirs to give'
          USING ERRCODE = 'object_not_in_prerequisite_state';
      END IF;
      SELECT vo.* INTO cur FROM vehicles_vehicleownership vo
        JOIN accounts_user u ON u.person_id = vo.owner_person_id AND u.is_active
       WHERE vo.vehicle_id = v.id
         AND (vo.valid_from IS NULL OR vo.valid_from <= current_date)
         AND (vo.valid_to IS NULL OR vo.valid_to > current_date)
       LIMIT 1;
      IF FOUND THEN
        IF my_person IS NULL THEN
          RAISE EXCEPTION 'you become its owner from today: add yourself as a person first (Me: Add me)'
            USING ERRCODE = 'check_violation';
        END IF;
        IF cur.valid_from = current_date THEN
          UPDATE vehicles_vehicleownership SET owner_person_id = my_person WHERE id = cur.id;
        ELSE
          UPDATE vehicles_vehicleownership SET valid_to = current_date WHERE id = cur.id;
          INSERT INTO vehicles_vehicleownership
            (vehicle_id, owner_person_id, outside_owner_name, outside_owner_kind, valid_from,
             valid_to, created_by_id, created_at)
          VALUES (v.id, my_person, '', '', current_date, cur.valid_to, me, now());
        END IF;
        ownership := ownership || jsonb_build_object(
          'vehicle', v.id, 'previous_owner_person', cur.owner_person_id,
          'previous_valid_from', cur.valid_from, 'previous_valid_to', cur.valid_to,
          'from', current_date);
      END IF;
      UPDATE vehicles_vehicle SET created_by_id = me, updated_at = now() WHERE id = v.id;
      vehicles := vehicles || v.id;

    ELSE
      RAISE EXCEPTION 'that kind of offer can''t be accepted' USING ERRCODE = 'check_violation';
    END IF;

    UPDATE trips_transferoffer SET status = 'accepted', decided_at = now() WHERE id = o.id;
    offers := offers || o.id;
    IF NOT o.from_user_id = ANY (givers) THEN
      givers := givers || o.from_user_id;
    END IF;
  END LOOP;

  INSERT INTO accounts_auditlog (actor_id, action, object_type, object_id, at, details)
  VALUES (me, 'transfer_accept', 'transfer_offer', offers[1]::text, now(), jsonb_build_object(
    'offers', to_jsonb(offers), 'from_users', to_jsonb(givers), 'to_user', me,
    'trips', to_jsonb(trips), 'vehicles', to_jsonb(vehicles), 'purposes', purposes,
    'detection_dropped', to_jsonb(detections), 'vehicle_ownership', ownership))
  RETURNING id INTO audit;

  RETURN jsonb_build_object('trips', to_jsonb(trips), 'vehicles', to_jsonb(vehicles),
                            'offers', to_jsonb(offers), 'from_users', to_jsonb(givers),
                            'audit_id', audit);
END $$;

-- Deleting what was offered withdraws the offer.
CREATE FUNCTION app.withdraw_offers_of_deleted() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  UPDATE trips_transferoffer SET status = 'withdrawn', decided_at = now()
   WHERE kind = TG_ARGV[0] AND object_id = OLD.id AND status = 'pending';
  RETURN OLD;
END $$;
CREATE TRIGGER trip_offers_withdrawn AFTER DELETE ON trips_trip
FOR EACH ROW EXECUTE FUNCTION app.withdraw_offers_of_deleted('trip');
CREATE TRIGGER vehicle_offers_withdrawn AFTER DELETE ON vehicles_vehicle
FOR EACH ROW EXECUTE FUNCTION app.withdraw_offers_of_deleted('vehicle');

-- A vehicle waiting for an answer is not merged (either side): the offer names what it shows.
CREATE FUNCTION app.guard_vehicle_offered() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NEW.merged_into_id IS NOT NULL AND OLD.merged_into_id IS NULL
     AND EXISTS (SELECT 1 FROM trips_transferoffer
                  WHERE kind = 'vehicle' AND object_id IN (OLD.id, NEW.merged_into_id)
                    AND status = 'pending' AND expires_at > now()) THEN
    RAISE EXCEPTION 'a transfer of one of these vehicles is waiting for an answer'
      USING ERRCODE = 'object_in_use';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER vehicle_offered_guard BEFORE UPDATE OF merged_into_id ON vehicles_vehicle
FOR EACH ROW EXECUTE FUNCTION app.guard_vehicle_offered();

-- A vehicle's creator (its managing user when today's owner has no account) changes only
-- through a transfer.
CREATE FUNCTION app.guard_vehicle_creator() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF NEW.created_by_id IS DISTINCT FROM OLD.created_by_id AND current_user <> 'travel_owner' THEN
    RAISE EXCEPTION 'a vehicle changes hands only through a transfer'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER vehicle_creator_guard BEFORE UPDATE OF created_by_id ON vehicles_vehicle
FOR EACH ROW EXECUTE FUNCTION app.guard_vehicle_creator();

-- Direct writes: a period that makes another account today's owner is a handover.
CREATE FUNCTION app.guard_ownership_handover() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE
  account bigint;
BEGIN
  IF current_user = 'travel_owner' OR NEW.owner_person_id IS NULL
     OR NOT ((NEW.valid_from IS NULL OR NEW.valid_from <= current_date)
             AND (NEW.valid_to IS NULL OR NEW.valid_to > current_date)) THEN
    RETURN NEW;
  END IF;
  account := app.person_active_account(NEW.owner_person_id);
  IF account IS NOT NULL AND account IS DISTINCT FROM app.vehicle_manager(NEW.vehicle_id) THEN
    RAISE EXCEPTION 'someone with an account becomes the owner only by accepting a transfer offer'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER ownership_handover_guard BEFORE INSERT OR UPDATE ON vehicles_vehicleownership
FOR EACH ROW EXECUTE FUNCTION app.guard_ownership_handover();

-- Vehicles 0003's whole-history replace, refusing a handover to another account.
CREATE OR REPLACE FUNCTION app.replace_vehicle_ownership(v bigint, periods jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  e jsonb;
  before bigint;
  after bigint;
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
  before := app.vehicle_manager(v);
  DELETE FROM vehicles_vehicleownership WHERE vehicle_id = v;
  INSERT INTO vehicles_vehicleownership
    (vehicle_id, owner_person_id, outside_owner_name, outside_owner_kind, valid_from, valid_to,
     created_by_id, created_at)
  SELECT v, nullif(x->>'owner_person_id', '')::bigint, coalesce(x->>'outside_owner_name', ''),
         coalesce(x->>'outside_owner_kind', ''), nullif(x->>'valid_from', '')::date,
         nullif(x->>'valid_to', '')::date, app.user_id(), now()
    FROM jsonb_array_elements(periods) AS p(x);
  after := app.vehicle_manager(v);
  IF after IS DISTINCT FROM before AND EXISTS (
       SELECT 1 FROM vehicles_vehicleownership vo
         JOIN accounts_user u ON u.person_id = vo.owner_person_id AND u.is_active
        WHERE vo.vehicle_id = v AND u.id = after
          AND (vo.valid_from IS NULL OR vo.valid_from <= current_date)
          AND (vo.valid_to IS NULL OR vo.valid_to > current_date)) THEN
    RAISE EXCEPTION 'someone with an account becomes the owner only by accepting a transfer offer'
      USING ERRCODE = 'check_violation';
  END IF;
END $$;
"""

BACKWARD = r"""
CREATE OR REPLACE FUNCTION app.replace_vehicle_ownership(v bigint, periods jsonb) RETURNS void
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
DROP TRIGGER ownership_handover_guard ON vehicles_vehicleownership;
DROP FUNCTION app.guard_ownership_handover();
DROP TRIGGER vehicle_creator_guard ON vehicles_vehicle;
DROP FUNCTION app.guard_vehicle_creator();
DROP TRIGGER vehicle_offered_guard ON vehicles_vehicle;
DROP FUNCTION app.guard_vehicle_offered();
DROP TRIGGER vehicle_offers_withdrawn ON vehicles_vehicle;
DROP TRIGGER trip_offers_withdrawn ON trips_trip;
DROP FUNCTION app.withdraw_offers_of_deleted();
DROP FUNCTION app.accept_transfer_offers(bigint[]);
DROP FUNCTION app.offer_transfers(bigint, bigint[], bigint[], timestamptz);
CREATE OR REPLACE FUNCTION app.lock_trips_for_merge(s bigint, o bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF s IS NULL OR o IS NULL OR s = o THEN
    RAISE EXCEPTION 'a trip can''t be merged with itself' USING ERRCODE = 'check_violation';
  END IF;
  IF NOT (app.can_merge_trips(s, o) OR app.can_join_trip(s, o)) THEN
    RAISE EXCEPTION 'not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  PERFORM 1 FROM trips_trip WHERE id IN (s, o) ORDER BY id FOR UPDATE;
  PERFORM pg_advisory_xact_lock(hashtextextended('trips_leg.sequence:' || least(s, o), 0));
  PERFORM pg_advisory_xact_lock(hashtextextended('trips_leg.sequence:' || greatest(s, o), 0));
  IF EXISTS (SELECT 1 FROM trips_transferoffer
              WHERE kind = 'trip' AND object_id IN (s, o) AND status = 'pending') THEN
    RAISE EXCEPTION 'a transfer of one of these trips is waiting for an answer'
      USING ERRCODE = 'object_in_use';
  END IF;
END $$;
DROP FUNCTION app.person_active_account(bigint);
DROP FUNCTION app.transfer_pending(text, bigint);
DROP FUNCTION app.transfer_recipient_ids();
DROP FUNCTION app.can_receive_transfer(bigint);
DROP TRIGGER transfer_offer_guard ON trips_transferoffer;
DROP FUNCTION app.guard_transfer_offer();
DROP POLICY transfer_delete ON trips_transferoffer;
DROP POLICY transfer_update ON trips_transferoffer;
DROP POLICY transfer_insert ON trips_transferoffer;
DROP POLICY transfer_select ON trips_transferoffer;
CREATE POLICY transfer_select ON trips_transferoffer FOR SELECT TO travel_app
  USING (app.is_family() AND (from_user_id = app.user_id() OR to_user_id = app.user_id()
                              OR app.is_admin()));
CREATE POLICY transfer_insert ON trips_transferoffer FOR INSERT TO travel_app
  WITH CHECK (app.is_family() AND (from_user_id = app.user_id() OR app.is_admin()));
CREATE POLICY transfer_update ON trips_transferoffer FOR UPDATE TO travel_app
  USING (app.is_family() AND (from_user_id = app.user_id() OR to_user_id = app.user_id()))
  WITH CHECK (app.is_family() AND (from_user_id = app.user_id() OR to_user_id = app.user_id()));
CREATE POLICY transfer_delete ON trips_transferoffer FOR DELETE TO travel_app
  USING (app.is_family() AND (from_user_id = app.user_id() OR app.is_admin()));
"""


class Migration(migrations.Migration):
    dependencies = [
        ("trips", "0014_trip_merge"),
        ("vehicles", "0003_vehicle_api"),
        ("accounts", "0007_access_request_decisions"),
    ]

    operations = [
        migrations.AddField(
            model_name="transferoffer",
            name="summary",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="transferoffer",
            name="expires_at",
            field=models.DateTimeField(default=django.utils.timezone.now),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name="transferoffer",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pending"),
                    ("accepted", "Accepted"),
                    ("declined", "Declined"),
                    ("withdrawn", "Withdrawn"),
                    ("expired", "Expired"),
                ],
                default="pending",
                max_length=16,
            ),
        ),
        migrations.AddConstraint(
            model_name="transferoffer",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "pending")),
                fields=("kind", "object_id"),
                name="transferoffer_one_pending",
            ),
        ),
        migrations.AddIndex(
            model_name="transferoffer",
            index=models.Index(fields=["to_user", "status"], name="transferoffer_to_idx"),
        ),
        migrations.AddIndex(
            model_name="transferoffer",
            index=models.Index(fields=["from_user", "status"], name="transferoffer_from_idx"),
        ),
        migrations.AddIndex(
            model_name="transferoffer",
            index=models.Index(fields=["batch"], name="transferoffer_batch_idx"),
        ),
        migrations.RunSQL(FORWARD, BACKWARD),
    ]
