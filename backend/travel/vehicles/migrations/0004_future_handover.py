"""A future-dated ownership period can't hand a vehicle over (delta review M-1, D-400).

Trips 0015 (D-360) made a handover to another account an offer they accept, but both checks
looked only at today: recording "person P (account B) from next month" passed, and on that day
`app.vehicle_manager` made B the managing user, plate and VIN included, without B accepting
anything.

1. `app.replace_vehicle_ownership` also refuses a period that starts after today whose person
   has an active account other than the caller's.
2. `app.guard_ownership_handover` (direct writes as `travel_app`) checks every period that
   hasn't ended, not only today's.

People without an account, outside owners, the caller's own person and past periods are as
before.
"""

from django.db import migrations

FORWARD = r"""
CREATE OR REPLACE FUNCTION app.guard_ownership_handover() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE
  account bigint;
BEGIN
  -- Today's owner and any later one (M-1): a period that starts in the future makes its
  -- person's account the managing user on that day, just as surely.
  IF current_user = 'travel_owner' OR NEW.owner_person_id IS NULL
     OR NOT (NEW.valid_to IS NULL OR NEW.valid_to > current_date) THEN
    RETURN NEW;
  END IF;
  account := app.person_active_account(NEW.owner_person_id);
  IF account IS NOT NULL AND account IS DISTINCT FROM app.vehicle_manager(NEW.vehicle_id) THEN
    RAISE EXCEPTION 'someone with an account becomes the owner only by accepting a transfer offer'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;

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
  -- A future owner with an account other than the caller's needs an offer as well (M-1):
  -- on that day they would become the managing user without having accepted anything.
  IF EXISTS (
       SELECT 1 FROM jsonb_array_elements(periods) AS p(x)
        WHERE nullif(x->>'owner_person_id', '') IS NOT NULL
          AND nullif(x->>'valid_from', '')::date > current_date
          AND app.person_active_account((x->>'owner_person_id')::bigint)
                IS DISTINCT FROM app.user_id()
          AND app.person_active_account((x->>'owner_person_id')::bigint) IS NOT NULL) THEN
    RAISE EXCEPTION 'someone with an account becomes an owner only by accepting a transfer offer'
      USING ERRCODE = 'check_violation';
  END IF;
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
CREATE OR REPLACE FUNCTION app.guard_ownership_handover() RETURNS trigger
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


class Migration(migrations.Migration):
    dependencies = [
        ("vehicles", "0003_vehicle_api"),
        ("trips", "0015_transfers"),
    ]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
