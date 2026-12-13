"""The unused `transfer` RLS context exempts nothing any more (delta review M-6, D-410).

Transfers run inside SECURITY DEFINER functions owned by the owner role (trips migration 0015,
D-360), which the guards already exempt (`current_user = 'travel_owner'`); no code sets
`app.ctx = 'transfer'`, so the exemption was only a way around the three guards for anyone
who could set the context by hand. `travel.core.rls.SYSTEM_CONTEXTS` no longer accepts it.
"""

from django.db import migrations

FORWARD = r"""
CREATE OR REPLACE FUNCTION app.guard_trip_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF NEW.owner_id IS DISTINCT FROM OLD.owner_id AND current_user <> 'travel_owner' THEN
    RAISE EXCEPTION 'trip ownership changes only through a transfer'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION app.guard_leg_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF current_user <> 'travel_owner' AND
     (NEW.author_id, NEW.is_contribution, NEW.trip_id)
       IS DISTINCT FROM (OLD.author_id, OLD.is_contribution, OLD.trip_id) THEN
    RAISE EXCEPTION 'leg author, trip and contribution status cannot change'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION app.guard_author_fixed() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.author_id IS DISTINCT FROM OLD.author_id AND current_user <> 'travel_owner' THEN
    RAISE EXCEPTION 'the author of a contribution cannot change'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
"""

REVERSE = r"""
CREATE OR REPLACE FUNCTION app.guard_trip_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF NEW.owner_id IS DISTINCT FROM OLD.owner_id
     AND app.ctx() <> 'transfer' AND current_user <> 'travel_owner' THEN
    RAISE EXCEPTION 'trip ownership changes only through a transfer'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION app.guard_leg_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF current_user <> 'travel_owner' AND app.ctx() <> 'transfer' AND
     (NEW.author_id, NEW.is_contribution, NEW.trip_id)
       IS DISTINCT FROM (OLD.author_id, OLD.is_contribution, OLD.trip_id) THEN
    RAISE EXCEPTION 'leg author, trip and contribution status cannot change'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION app.guard_author_fixed() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.author_id IS DISTINCT FROM OLD.author_id AND current_user <> 'travel_owner'
     AND app.ctx() <> 'transfer' THEN
    RAISE EXCEPTION 'the author of a contribution cannot change'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0003_job_user_enumerator"), ("trips", "0016_companion_trip")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
