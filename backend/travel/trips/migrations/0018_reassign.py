"""The Admin's direct owner change (work-order item 47, D-500; permissions.md §6.3, §6.4).

Adam's request (2026-12-15): the Admin hands trips to another family account without an
offer/accept round, one from the trip page or many from the trip list, and from the server
(`manage reassign_trips`). Transfers by offer (trips 0015, D-360) stay as they are for everyone
else.

1. `app.can_reassign_trip(t)`: an active Admin (not through an upload token), on a confirmed
   trip they can see (`app.can_view_trip`). Mirrors `policy.can_reassign_trip`.
2. `app.can_own_trips(u)`: an active Admin or Member (a Viewer would own a frozen trip, D-300);
   as the caller, so it tells nobody but the Admin another account's role.
3. `app.reassign_trips_core(trips, recipient, actor, via)`: the change itself, for the two
   callers below. It runs only as the owner role (it raises for anyone else, so `travel_app`,
   which may execute every function in schema `app`, can't call it directly). After locking the
   trips it does what an accepted transfer does (`app.accept_transfer_offers`): the owner
   changes, the purpose moves to the recipient's purpose of the same name (made if they have
   none), detection evidence (drawn from the old owner's history) is dropped and its fingerprint
   remembered as rejected for the old owner, and a pending transfer offer of the trip is
   withdrawn (it would no longer be its offerer's to give). Nothing else is recomputed (rule 5).
   The public triggers (public 0004, N-2) reset the giver's sharing on the owner change: the page
   withdrawn, times, description and photo picks cleared, a new link. Trips the recipient already
   owns are left alone and listed as `unchanged`. One `trip_reassign` audit row lists it all.
4. `app.reassign_trips(trips, recipient)`: SECURITY DEFINER, the API's way in; it locks the
   trips, checks `app.can_reassign_trip` for each, and calls the core with the caller as actor.
   The server command calls the core directly as the owner role (actor NULL, via `command`).
"""

from django.db import migrations

FORWARD = r"""
CREATE FUNCTION app.can_reassign_trip(t bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT coalesce(app.is_admin() AND app.upload_token() IS NULL AND app.can_view_trip(t)
                  AND EXISTS (SELECT 1 FROM trips_trip WHERE id = t AND status = 'confirmed'),
                  false)
$$;

-- Not SECURITY DEFINER: a role is private (D-76), so for `travel_app` this reads only what
-- row-level security lets the caller see of `accounts_user` (the Admin: every account).
CREATE FUNCTION app.can_own_trips(u bigint) RETURNS boolean
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM accounts_user
                  WHERE id = u AND is_active AND role IN ('admin', 'member'))
$$;

CREATE FUNCTION app.reassign_trips_core(trip_ids bigint[], recipient bigint, actor bigint,
                                        via text) RETURNS jsonb
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE
  wanted bigint[];
  t trips_trip;
  pname text;
  pvis text;
  np bigint;
  moved bigint[] := '{}';
  unchanged bigint[] := '{}';
  givers jsonb := '{}';
  from_users bigint[] := '{}';
  purposes jsonb := '[]';
  detections bigint[] := '{}';
  withdrawn bigint[] := '{}';
  audit bigint;
BEGIN
  IF current_user <> 'travel_owner' THEN
    RAISE EXCEPTION 'not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF recipient IS NULL OR NOT app.can_own_trips(recipient) THEN
    RAISE EXCEPTION 'only an active Admin or Member can own trips'
      USING ERRCODE = 'check_violation';
  END IF;
  SELECT coalesce(array_agg(DISTINCT i ORDER BY i), '{}') INTO wanted
    FROM unnest(coalesce(trip_ids, '{}')) AS i WHERE i IS NOT NULL;
  IF cardinality(wanted) = 0 THEN
    RAISE EXCEPTION 'no trips given' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  PERFORM 1 FROM trips_trip WHERE id = ANY (wanted) ORDER BY id FOR UPDATE;
  IF (SELECT count(*) FROM trips_trip WHERE id = ANY (wanted)) <> cardinality(wanted) THEN
    RAISE EXCEPTION 'trip not found' USING ERRCODE = 'no_data_found';
  END IF;

  FOR t IN SELECT * FROM trips_trip WHERE id = ANY (wanted) ORDER BY id LOOP
    IF t.status <> 'confirmed' THEN
      RAISE EXCEPTION 'only confirmed trips change owner' USING ERRCODE = 'check_violation';
    END IF;
    IF t.owner_id = recipient THEN
      unchanged := unchanged || t.id;
      CONTINUE;
    END IF;
    np := NULL;
    IF t.purpose_id IS NOT NULL THEN
      SELECT name, default_visibility INTO pname, pvis FROM trips_purpose WHERE id = t.purpose_id;
      SELECT id INTO np FROM trips_purpose WHERE owner_id = recipient AND lower(name) = lower(pname);
      IF np IS NULL THEN
        INSERT INTO trips_purpose (owner_id, name, default_visibility, sort, archived)
        VALUES (recipient, pname, pvis,
                (SELECT coalesce(max(sort), 0) + 1 FROM trips_purpose WHERE owner_id = recipient),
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
    WITH w AS (
      UPDATE trips_transferoffer SET status = 'withdrawn', decided_at = now()
       WHERE kind = 'trip' AND object_id = t.id AND status = 'pending'
      RETURNING id)
    SELECT withdrawn || coalesce(array_agg(id), '{}') INTO withdrawn FROM w;
    UPDATE trips_trip SET owner_id = recipient, purpose_id = np, updated_at = now()
     WHERE id = t.id;
    moved := moved || t.id;
    givers := givers || jsonb_build_object(t.id::text, t.owner_id);
    IF NOT t.owner_id = ANY (from_users) THEN
      from_users := from_users || t.owner_id;
    END IF;
  END LOOP;

  IF cardinality(moved) > 0 THEN
    INSERT INTO accounts_auditlog (actor_id, action, object_type, object_id, at, details)
    VALUES (actor, 'trip_reassign', 'trip', moved[1]::text, now(), jsonb_build_object(
      'via', via, 'trips', to_jsonb(moved), 'from_users', givers, 'to_user', recipient,
      'unchanged', to_jsonb(unchanged), 'purposes', purposes,
      'detection_dropped', to_jsonb(detections), 'offers_withdrawn', to_jsonb(withdrawn)))
    RETURNING id INTO audit;
  END IF;

  RETURN jsonb_build_object('trips', to_jsonb(moved), 'unchanged', to_jsonb(unchanged),
                            'from_users', to_jsonb(from_users), 'to_user', recipient,
                            'offers_withdrawn', to_jsonb(withdrawn), 'audit_id', audit);
END $$;

CREATE FUNCTION app.reassign_trips(trip_ids bigint[], recipient bigint) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  i bigint;
BEGIN
  IF NOT app.is_admin() OR app.upload_token() IS NOT NULL THEN
    RAISE EXCEPTION 'only the Admin changes a trip''s owner directly'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  PERFORM 1 FROM trips_trip WHERE id = ANY (coalesce(trip_ids, '{}')) ORDER BY id FOR UPDATE;
  FOREACH i IN ARRAY coalesce(trip_ids, '{}') LOOP
    IF i IS NOT NULL AND NOT app.can_reassign_trip(i) THEN
      RAISE EXCEPTION 'not allowed' USING ERRCODE = 'insufficient_privilege';
    END IF;
  END LOOP;
  RETURN app.reassign_trips_core(trip_ids, recipient, app.user_id(), 'app');
END $$;
"""

REVERSE = r"""
DROP FUNCTION app.reassign_trips(bigint[], bigint);
DROP FUNCTION app.reassign_trips_core(bigint[], bigint, bigint, text);
DROP FUNCTION app.can_own_trips(bigint);
DROP FUNCTION app.can_reassign_trip(bigint);
"""


class Migration(migrations.Migration):
    dependencies = [
        ("trips", "0017_token_trip_closed"),
    ]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
