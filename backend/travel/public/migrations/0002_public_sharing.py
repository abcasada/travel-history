"""Public sharing, core (work-order item 38, T37; permissions.md §6.5, §6.6; D-420).

1. The snapshot tables are rebuilt with their final allowlist (none held a row: no trip could be
   public before T37, D-109): trip snapshots gain `stops`, lose `profile_slug`, `times` and the
   `media` list; one `public_publicmediafile` row per photo (both stripped re-encodes); profile
   snapshots are keyed by user. Two private tables: `public_publictripstate` (the builder's
   queue and what each snapshot was built with) and `public_publicsettings` (the privacy-zone
   radius in force, one row, at least 200 m).
2. The snapshot builder is SQL, owned by the owner role, and the only code that writes the
   snapshot tables (`travel_app` has no privilege on any `public_*` table, core/db_privileges):
   - `public.public_trip_content(trip, preview)` computes the allowlisted content: title, the
     owner's public description, dates at the trip's precision (no times, Q-11), every
     published leg's current route simplified (~30 m) and then clipped by the privacy zones
     (ST_Difference, D-25) with its mode, stops outside the zones as town-level labels with a
     local date, consenting participants' names, consented notes, and photos the owner picked
     whose author agreed. Legs: someone else's contributed leg only with that person's consent;
     the owner's legs unless only people who didn't consent were on them. Notes and photos:
     their own flag and, unless the owner wrote them, the author's participant consent; a name
     only with consent. Zones: every non-rejected home period with a point of the owner, every
     participant (trip-level and per leg) and every contributor, plus their accounts' Google
     HOME hints, buffered by the radius. Nothing for a trip that isn't confirmed and public or
     whose owner's account is inactive.
   - `public.public_build_trip(trip)` writes (or withdraws) one snapshot and its photo rows,
     records the build in the state table and rebuilds the owner's profile snapshot.
   - Callable by `travel_app` (schema `app`): `app.public_rebuild(trip)` and
     `app.public_process_queue(n)` (build from the database's own state; no input but ids),
     `app.public_queue_stale()` (the hourly sweep and post-migrate: trips built with another
     radius or builder version, failed builds, snapshots of trips no longer public),
     `app.public_preview(trip)` and `app.public_status(trip)` (core editors only, as reading
     the sharing settings, §6.3), `app.set_public_photos(trip, ids)` (the trip's owner picks
     the photos for the public page).
3. Rebuilt on every relevant change through the job system: triggers on trips, legs, stops,
   places, participants, leg overrides, notes, tracks, photos, home periods, Google HOME hints,
   persons and accounts mark each public trip they touch dirty and defer the worker task
   `public.build_snapshots` (Procrastinate's SQL defer function, in the same transaction). Turning
   sharing off, deleting the trip or a failed build withdraws the snapshot at once. A
   transferred trip stops being public (it becomes `family`, with a new link): its new owner
   hasn't chosen to publish it (D-360, D-420). Profiles are rebuilt in the same transaction as
   their row changes.
4. Guards: only the trip's owner (an Admin or Member) makes a trip public or changes its public
   mode, also in SQL; a participant row inserted with consent needs the participant's managing
   user (as updates already do, core 0002); only the trip's owner picks photos
   (`public_selected`).
"""

import uuid

import django.contrib.gis.db.models.fields
import django.db.models.deletion
from django.db import migrations, models

FORWARD = r"""
INSERT INTO public_publicsettings (id, radius_m, updated_at) VALUES (1, 1000, now());

-- Public trips are few; the triggers below look them up on every change.
CREATE INDEX trip_public_partial_idx ON trips_trip (id) WHERE visibility = 'public';

-- Bump in a later migration whenever the content rules change: the sweep rebuilds every
-- snapshot made by an older version.
CREATE FUNCTION public.public_builder_version() RETURNS integer
LANGUAGE sql IMMUTABLE AS $$ SELECT 1 $$;

CREATE FUNCTION public.public_radius_m() RETURNS integer
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
  SELECT coalesce((SELECT radius_m FROM public_publicsettings WHERE id = 1), 1000)
$$;

-- 128 random bits as 22 base64url characters (the format of Trip.public_slug).
CREATE FUNCTION public.public_new_slug() RETURNS text
LANGUAGE sql VOLATILE SET search_path = public, pg_temp AS $$
  SELECT translate(rtrim(encode(gen_random_bytes(16), 'base64'), '='), '+/', '-_')
$$;

-- The owner and every author of anything on the trip.
CREATE FUNCTION public.public_trip_users(t bigint) RETURNS bigint[]
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
  SELECT coalesce(array_agg(DISTINCT u) FILTER (WHERE u IS NOT NULL), '{}') FROM (
    SELECT owner_id AS u FROM trips_trip WHERE id = t
    UNION ALL SELECT author_id FROM trips_leg WHERE trip_id = t
    UNION ALL SELECT author_id FROM trips_stop WHERE trip_id = t
    UNION ALL SELECT author_id FROM trips_tripnote WHERE trip_id = t
    UNION ALL SELECT author_id FROM trips_trackcontribution WHERE trip_id = t
    UNION ALL SELECT author_id FROM media_media WHERE trip_id = t
  ) x
$$;

-- Everyone on the trip: trip-level participants, people added to a leg, and the persons of
-- the owner and of every author.
CREATE FUNCTION public.public_trip_people(t bigint) RETURNS bigint[]
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
  SELECT coalesce(array_agg(DISTINCT p) FILTER (WHERE p IS NOT NULL), '{}') FROM (
    SELECT person_id AS p FROM trips_tripparticipant WHERE trip_id = t
    UNION ALL
    SELECT o.person_id FROM trips_legparticipantoverride o JOIN trips_leg l ON l.id = o.leg_id
     WHERE l.trip_id = t AND o.include
    UNION ALL
    SELECT u.person_id FROM accounts_user u WHERE u.id = ANY(public.public_trip_users(t))
  ) x
$$;

-- The privacy zones (D-25): every home of everyone on the trip, buffered by the radius.
CREATE FUNCTION public.public_trip_zones(t bigint, radius integer) RETURNS geometry
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
  WITH people AS (SELECT unnest(public.public_trip_people(t)) AS p),
  accounts AS (
    SELECT unnest(public.public_trip_users(t)) AS u
    UNION SELECT u.id FROM accounts_user u JOIN people ON people.p = u.person_id
  ),
  homes AS (
    SELECT h.point AS pt FROM history_homeperiod h JOIN people ON people.p = h.person_id
     WHERE h.point IS NOT NULL AND h.status <> 'rejected'
    UNION ALL
    SELECT ph.point FROM history_placehint ph JOIN accounts a ON a.u = ph.owner_id
     WHERE ph.label = 'HOME'
  )
  SELECT ST_Union(ST_Buffer(pt::geography, radius, 'quad_segs=16')::geometry) FROM homes
$$;

-- Whether a leg may appear: someone else's own leg only with their consent; the owner's legs
-- unless every person on them is someone else who didn't consent.
CREATE FUNCTION public.public_leg_allowed(
  leg bigint, trip_owner bigint, owner_person bigint, consenting bigint[]
) RETURNS boolean
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
  WITH l AS (SELECT * FROM trips_leg WHERE id = leg),
  base AS (
    SELECT tp.person_id AS p FROM trips_tripparticipant tp, l
     WHERE tp.trip_id = l.trip_id AND l.participant_scope = 'trip'
    UNION
    SELECT u.person_id FROM accounts_user u, l
     WHERE u.id = l.author_id AND l.participant_scope = 'author' AND u.person_id IS NOT NULL
    UNION
    SELECT o.person_id FROM trips_legparticipantoverride o WHERE o.leg_id = leg AND o.include
  ),
  people AS (
    SELECT p FROM base WHERE p NOT IN (
      SELECT person_id FROM trips_legparticipantoverride WHERE leg_id = leg AND NOT include)
  )
  SELECT coalesce(CASE
    WHEN (SELECT is_contribution AND author_id <> trip_owner FROM l) THEN
      (SELECT u.person_id = ANY(consenting) FROM accounts_user u, l WHERE u.id = l.author_id)
    ELSE
      NOT EXISTS (SELECT 1 FROM people)
      OR EXISTS (SELECT 1 FROM people WHERE p = owner_person OR p = ANY(consenting))
  END, false)
$$;

-- A stop's name at town level, never the place's own name or address: the GeoNames town it is
-- or is near (D-170), else its region, else its country.
CREATE FUNCTION public.public_place_label(pl bigint) RETURNS text
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
  SELECT coalesce(
    (SELECT concat_ws(', ', g.name, nullif(g.admin1_name, ''), nullif(g.country_name, ''))
       FROM geo_geonamesplace g WHERE g.geonameid = coalesce(p.geonames_id, p.near_geonames_id)),
    (SELECT concat_ws(', ', r.name, nullif(c.name, ''))
       FROM geo_region r LEFT JOIN geo_geonamescountry c ON c.iso_a2 = r.country_iso_a2
      WHERE r.iso_3166_2 = nullif(p.region_code, '') ORDER BY r.id LIMIT 1),
    (SELECT c.name FROM geo_geonamescountry c WHERE c.iso_a2 = nullif(p.country_code, '')))
  FROM trips_place p WHERE p.id = pl
$$;

-- The allowlist (§6.5). `preview` computes it for a trip that isn't public yet.
CREATE FUNCTION public.public_trip_content(t bigint, preview boolean) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path = public, pg_temp AS $$
DECLARE
  tr trips_trip;
  radius integer := public.public_radius_m();
  owner_person bigint;
  consenting bigint[];
  zones geometry;
  lg record;
  g geometry;
  n integer;
  first_line integer := 0;
  lines geometry[] := '{}';
  legs jsonb := '[]';
  credits text[] := '{}';
  stops jsonb;
  participants jsonb;
  notes jsonb;
  photos jsonb;
BEGIN
  SELECT * INTO tr FROM trips_trip WHERE id = t;
  IF NOT FOUND OR tr.status <> 'confirmed' OR (NOT preview AND tr.visibility <> 'public') THEN
    RETURN NULL;
  END IF;
  SELECT person_id INTO owner_person FROM accounts_user WHERE id = tr.owner_id AND is_active;
  IF NOT FOUND THEN
    RETURN NULL;  -- an inactive owner can't withdraw anything, so nothing stays public
  END IF;
  SELECT coalesce(array_agg(person_id), '{}') INTO consenting
    FROM trips_tripparticipant WHERE trip_id = t AND public_consent;
  zones := public.public_trip_zones(t, radius);

  FOR lg IN
    SELECT l.id, l.mode, r.geom, r.attribution
      FROM trips_leg l JOIN trips_route r ON r.id = l.current_route_id
     WHERE l.trip_id = t
     ORDER BY l.sequence, l.id
  LOOP
    CONTINUE WHEN NOT public.public_leg_allowed(lg.id, tr.owner_id, owner_person, consenting);
    -- Simplify first and clip last, so no published vertex lies inside a zone.
    g := ST_SimplifyPreserveTopology(lg.geom, 0.0003);
    IF zones IS NOT NULL THEN
      g := ST_Difference(g, zones);
    END IF;
    g := ST_Multi(ST_CollectionExtract(g, 2));
    CONTINUE WHEN g IS NULL OR ST_IsEmpty(g);
    n := ST_NumGeometries(g);
    FOR i IN 1..n LOOP
      lines := lines || ST_GeometryN(g, i);
    END LOOP;
    legs := legs || jsonb_build_object('mode', lg.mode, 'first', first_line, 'count', n);
    first_line := first_line + n;
    IF coalesce(lg.attribution, '') <> '' AND NOT lg.attribution = ANY(credits) THEN
      credits := credits || lg.attribution;
    END IF;
  END LOOP;

  SELECT coalesce(jsonb_agg(jsonb_build_object('label', s.label, 'date', s.d)
                            ORDER BY s.at NULLS LAST, s.id), '[]')
    INTO stops
    FROM (
      SELECT st.id, coalesce(st.arrive_utc, st.depart_utc) AS at,
             CASE WHEN st.time_precision IN ('exact', 'day')
                       AND coalesce(st.arrive_utc, st.depart_utc) IS NOT NULL
                  THEN to_char((coalesce(st.arrive_utc, st.depart_utc)
                                AT TIME ZONE coalesce(nullif(st.tz, ''), 'UTC'))::date,
                               'YYYY-MM-DD')
             END AS d,
             public.public_place_label(pl.id) AS label
        FROM trips_stop st JOIN trips_place pl ON pl.id = st.place_id
       WHERE st.trip_id = t AND (zones IS NULL OR NOT ST_Intersects(pl.point, zones))
    ) s
   WHERE s.label IS NOT NULL;

  SELECT coalesce(jsonb_agg(pe.display_name ORDER BY lower(pe.display_name), pe.id), '[]')
    INTO participants
    FROM trips_tripparticipant tp JOIN accounts_person pe ON pe.id = tp.person_id
   WHERE tp.trip_id = t AND tp.public_consent;

  SELECT coalesce(jsonb_agg(jsonb_build_object(
           'author', CASE WHEN u.person_id = ANY(consenting) THEN pe.display_name END,
           'body', n.body) ORDER BY n.created_at, n.id), '[]')
    INTO notes
    FROM trips_tripnote n JOIN accounts_user u ON u.id = n.author_id
    LEFT JOIN accounts_person pe ON pe.id = u.person_id
   WHERE n.trip_id = t AND n.public_consent
     AND (n.author_id = tr.owner_id OR u.person_id = ANY(consenting));

  SELECT coalesce(jsonb_agg(jsonb_build_object(
           'media_id', m.id, 'width', m.width, 'height', m.height)
           ORDER BY (m.id = tr.cover_media_id) DESC NULLS LAST, m.captured_at NULLS LAST, m.id),
         '[]')
    INTO photos
    FROM media_media m JOIN accounts_user u ON u.id = m.author_id
   WHERE m.trip_id = t AND m.source = 'local' AND m.display_path <> '' AND m.thumb_path <> ''
     AND m.public_selected AND m.public_consent
     AND (m.author_id = tr.owner_id OR u.person_id = ANY(consenting));

  RETURN jsonb_build_object(
    'title', tr.title,
    'description', tr.public_description,
    'start_date', tr.start_date,
    'end_date', tr.end_date,
    'date_precision', tr.date_precision,
    'mode', nullif(tr.public_mode, ''),
    'geometry', CASE WHEN cardinality(lines) > 0
                     THEN ST_AsGeoJSON(ST_Multi(ST_Collect(lines)), 6)::jsonb END,
    'legs', legs,
    'stops', stops,
    'participants', participants,
    'notes', notes,
    'media', photos,
    'attribution', to_jsonb(credits),
    'radius_m', radius);
END $$;

CREATE FUNCTION public.public_build_profile(u bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  pr accounts_publicprofile;
BEGIN
  IF u IS NULL THEN
    RETURN;
  END IF;
  SELECT * INTO pr FROM accounts_publicprofile WHERE user_id = u;
  IF NOT FOUND OR NOT pr.enabled OR pr.slug = '' OR pr.display_name = ''
     OR NOT EXISTS (SELECT 1 FROM accounts_user WHERE id = u AND is_active) THEN
    DELETE FROM public_publicprofilesnapshot WHERE user_id = u;
    RETURN;
  END IF;
  INSERT INTO public_publicprofilesnapshot AS s
    (user_id, slug, display_name, bio, trips, generated_at)
  VALUES (u, pr.slug, pr.display_name, pr.bio,
    (SELECT coalesce(jsonb_agg(jsonb_build_object(
              'slug', sn.slug, 'title', sn.title, 'start_date', sn.start_date,
              'end_date', sn.end_date, 'date_precision', sn.date_precision)
              ORDER BY sn.start_date DESC, sn.id), '[]')
       FROM public_publictripsnapshot sn JOIN trips_trip tr ON tr.id = sn.trip_id
      WHERE tr.owner_id = u AND sn.mode = 'listed'),
    now())
  ON CONFLICT (user_id) DO UPDATE SET slug = EXCLUDED.slug, display_name = EXCLUDED.display_name,
    bio = EXCLUDED.bio, trips = EXCLUDED.trips, generated_at = EXCLUDED.generated_at;
END $$;

CREATE FUNCTION public.public_build_trip(t bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  c jsonb;
  trip_owner bigint;
  trip_slug text;
  snap bigint;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('public_snapshot:' || t, 0));
  SELECT owner_id, public_slug INTO trip_owner, trip_slug FROM trips_trip WHERE id = t;
  c := public.public_trip_content(t, false);
  IF c IS NULL THEN
    DELETE FROM public_publictripsnapshot WHERE trip_id = t;
    DELETE FROM public_publictripstate WHERE trip_id = t;
  ELSE
    INSERT INTO public_publictripsnapshot AS s
      (trip_id, slug, mode, title, description, start_date, end_date, date_precision, geometry,
       legs, stops, participants, notes, attribution, generated_at)
    VALUES (t, trip_slug, c->>'mode', c->>'title', c->>'description',
      (c->>'start_date')::date, (c->>'end_date')::date, c->>'date_precision',
      CASE WHEN jsonb_typeof(c->'geometry') = 'object'
           THEN ST_SetSRID(ST_GeomFromGeoJSON(c->'geometry'), 4326) END,
      c->'legs', c->'stops', c->'participants', c->'notes', c->'attribution', now())
    ON CONFLICT (trip_id) DO UPDATE SET slug = EXCLUDED.slug, mode = EXCLUDED.mode,
      title = EXCLUDED.title, description = EXCLUDED.description,
      start_date = EXCLUDED.start_date, end_date = EXCLUDED.end_date,
      date_precision = EXCLUDED.date_precision, geometry = EXCLUDED.geometry,
      legs = EXCLUDED.legs, stops = EXCLUDED.stops, participants = EXCLUDED.participants,
      notes = EXCLUDED.notes, attribution = EXCLUDED.attribution,
      generated_at = EXCLUDED.generated_at
    RETURNING s.id INTO snap;
    DELETE FROM public_publicmediafile WHERE snapshot_id = snap;
    -- Ids follow the slug (stable across rebuilds, new with a new link), never the photo's id.
    INSERT INTO public_publicmediafile
      (id, snapshot_id, position, display_path, thumb_path, width, height)
    SELECT md5(trip_slug || ':pm:' || m.id)::uuid, snap, e.ord - 1, m.display_path,
           m.thumb_path, m.width, m.height
      FROM jsonb_array_elements(c->'media') WITH ORDINALITY AS e(item, ord)
      JOIN media_media m ON m.id = (e.item->>'media_id')::bigint;
    INSERT INTO public_publictripstate AS st
      (trip_id, dirty, queued_at, built_at, radius_m, builder_version, failed_at)
    VALUES (t, false, NULL, now(), (c->>'radius_m')::integer, public.public_builder_version(),
            NULL)
    ON CONFLICT (trip_id) DO UPDATE SET dirty = false, built_at = EXCLUDED.built_at,
      radius_m = EXCLUDED.radius_m, builder_version = EXCLUDED.builder_version,
      failed_at = NULL;
  END IF;
  PERFORM public.public_build_profile(trip_owner);
END $$;

-- The worker task that empties the queue (travel/public/tasks.py). One task at a time (lock).
CREATE FUNCTION public.public_defer_build() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  PERFORM procrastinate_defer_jobs_v1(ARRAY[ROW(
    'maintenance', 'public.build_snapshots', 0, 'public-snapshots', NULL, '{}'::jsonb, NULL
  )::procrastinate_job_to_defer_v1]);
END $$;

-- Queue a rebuild of a trip that is public or still has a snapshot; anything else is ignored.
CREATE FUNCTION public.public_mark_trip(t bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  marked boolean;
BEGIN
  IF t IS NULL THEN
    RETURN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM trips_trip WHERE id = t AND visibility = 'public')
     AND NOT EXISTS (SELECT 1 FROM public_publictripsnapshot WHERE trip_id = t) THEN
    RETURN;
  END IF;
  INSERT INTO public_publictripstate AS s (trip_id, dirty, queued_at) VALUES (t, true, now())
  ON CONFLICT (trip_id) DO UPDATE SET dirty = true, queued_at = now() WHERE NOT s.dirty
  RETURNING true INTO marked;
  IF marked THEN
    PERFORM public.public_defer_build();
  END IF;
END $$;

-- Trips that are public or have a snapshot (few: the partial index above).
CREATE FUNCTION public.public_live_trips() RETURNS SETOF bigint
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
  SELECT id FROM trips_trip WHERE visibility = 'public'
  UNION SELECT trip_id FROM public_publictripsnapshot
$$;

CREATE FUNCTION public.public_mark_person(p bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  t bigint;
BEGIN
  IF p IS NULL THEN
    RETURN;
  END IF;
  FOR t IN SELECT public.public_live_trips() LOOP
    IF p = ANY(public.public_trip_people(t)) THEN
      PERFORM public.public_mark_trip(t);
    END IF;
  END LOOP;
END $$;

CREATE FUNCTION public.public_mark_user(u bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  t bigint;
  p bigint;
BEGIN
  IF u IS NULL THEN
    RETURN;
  END IF;
  SELECT person_id INTO p FROM accounts_user WHERE id = u;
  FOR t IN SELECT public.public_live_trips() LOOP
    IF u = ANY(public.public_trip_users(t))
       OR (p IS NOT NULL AND p = ANY(public.public_trip_people(t))) THEN
      PERFORM public.public_mark_trip(t);
    END IF;
  END LOOP;
END $$;

-- --- Trigger functions (they can't be called directly) ----------------------------------------

-- Before a trip row is written: only its owner (an Admin or Member) makes it public or changes
-- how (unlisted or listed); a transfer withdraws it (D-420).
CREATE FUNCTION app.public_guard_trip() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF TG_OP = 'UPDATE' AND NEW.owner_id IS DISTINCT FROM OLD.owner_id
     AND NEW.visibility = 'public' THEN
    NEW.visibility := 'family';
    NEW.public_mode := '';
    NEW.public_slug := public.public_new_slug();
    RETURN NEW;
  END IF;
  IF current_user = 'travel_owner' THEN
    RETURN NEW;
  END IF;
  IF NEW.visibility = 'public'
     AND (TG_OP = 'INSERT' OR OLD.visibility <> 'public'
          OR NEW.public_mode IS DISTINCT FROM OLD.public_mode)
     AND NOT (NEW.owner_id = app.user_id() AND app.can_create()) THEN
    RAISE EXCEPTION 'only the trip''s owner shares it publicly'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER trip_public_guard BEFORE INSERT OR UPDATE ON trips_trip
FOR EACH ROW EXECUTE FUNCTION app.public_guard_trip();

CREATE FUNCTION app.public_trip_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    DELETE FROM public_publictripsnapshot WHERE trip_id = OLD.id;
    DELETE FROM public_publictripstate WHERE trip_id = OLD.id;
    IF OLD.visibility = 'public' THEN
      PERFORM public.public_build_profile(OLD.owner_id);
    END IF;
    RETURN NULL;
  END IF;
  IF NEW.visibility = 'public' AND NEW.status = 'confirmed' THEN
    PERFORM public.public_mark_trip(NEW.id);
  ELSIF TG_OP = 'UPDATE' AND (OLD.visibility = 'public'
        OR EXISTS (SELECT 1 FROM public_publictripsnapshot WHERE trip_id = NEW.id)) THEN
    -- Sharing turned off (or the trip left `confirmed`): withdrawn in this transaction.
    DELETE FROM public_publictripsnapshot WHERE trip_id = NEW.id;
    DELETE FROM public_publictripstate WHERE trip_id = NEW.id;
    PERFORM public.public_build_profile(NEW.owner_id);
  END IF;
  IF TG_OP = 'UPDATE' AND NEW.owner_id IS DISTINCT FROM OLD.owner_id THEN
    PERFORM public.public_build_profile(OLD.owner_id);
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER trip_public_changed AFTER INSERT OR UPDATE OR DELETE ON trips_trip
FOR EACH ROW EXECUTE FUNCTION app.public_trip_changed();

-- Rows that carry their trip: legs, stops, participants, notes, tracks, photos.
CREATE FUNCTION app.public_row_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF TG_OP <> 'INSERT' THEN
    PERFORM public.public_mark_trip(OLD.trip_id);
  END IF;
  IF TG_OP = 'INSERT' OR (TG_OP = 'UPDATE' AND NEW.trip_id IS DISTINCT FROM OLD.trip_id) THEN
    PERFORM public.public_mark_trip(NEW.trip_id);
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER leg_public_changed AFTER INSERT OR UPDATE OR DELETE ON trips_leg
FOR EACH ROW EXECUTE FUNCTION app.public_row_changed();
CREATE TRIGGER stop_public_changed AFTER INSERT OR UPDATE OR DELETE ON trips_stop
FOR EACH ROW EXECUTE FUNCTION app.public_row_changed();
CREATE TRIGGER participant_public_changed AFTER INSERT OR UPDATE OR DELETE
ON trips_tripparticipant FOR EACH ROW EXECUTE FUNCTION app.public_row_changed();
CREATE TRIGGER note_public_changed AFTER INSERT OR UPDATE OR DELETE ON trips_tripnote
FOR EACH ROW EXECUTE FUNCTION app.public_row_changed();
CREATE TRIGGER track_public_changed AFTER INSERT OR UPDATE OR DELETE
ON trips_trackcontribution FOR EACH ROW EXECUTE FUNCTION app.public_row_changed();
CREATE TRIGGER media_public_changed AFTER INSERT OR UPDATE OR DELETE ON media_media
FOR EACH ROW EXECUTE FUNCTION app.public_row_changed();

CREATE FUNCTION app.public_override_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF TG_OP <> 'INSERT' THEN
    PERFORM public.public_mark_trip((SELECT trip_id FROM trips_leg WHERE id = OLD.leg_id));
  END IF;
  IF TG_OP <> 'DELETE' THEN
    PERFORM public.public_mark_trip((SELECT trip_id FROM trips_leg WHERE id = NEW.leg_id));
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER legoverride_public_changed AFTER INSERT OR UPDATE OR DELETE
ON trips_legparticipantoverride FOR EACH ROW EXECUTE FUNCTION app.public_override_changed();

CREATE FUNCTION app.public_place_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF (NEW.point, NEW.geonames_id, NEW.near_geonames_id, NEW.region_code, NEW.country_code)
     IS DISTINCT FROM
     (OLD.point, OLD.geonames_id, OLD.near_geonames_id, OLD.region_code, OLD.country_code) THEN
    PERFORM public.public_mark_trip(s.trip_id)
       FROM (SELECT DISTINCT trip_id FROM trips_stop WHERE place_id = NEW.id) s;
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER place_public_changed AFTER UPDATE ON trips_place
FOR EACH ROW EXECUTE FUNCTION app.public_place_changed();

CREATE FUNCTION app.public_home_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF TG_OP = 'UPDATE' AND (NEW.person_id, NEW.point, NEW.status)
     IS NOT DISTINCT FROM (OLD.person_id, OLD.point, OLD.status) THEN
    RETURN NULL;
  END IF;
  IF TG_OP <> 'INSERT' THEN
    PERFORM public.public_mark_person(OLD.person_id);
  END IF;
  IF TG_OP = 'INSERT' OR (TG_OP = 'UPDATE' AND NEW.person_id IS DISTINCT FROM OLD.person_id) THEN
    PERFORM public.public_mark_person(NEW.person_id);
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER homeperiod_public_changed AFTER INSERT OR UPDATE OR DELETE
ON history_homeperiod FOR EACH ROW EXECUTE FUNCTION app.public_home_changed();

CREATE FUNCTION app.public_hint_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF TG_OP <> 'INSERT' AND OLD.label = 'HOME' THEN
    PERFORM public.public_mark_user(OLD.owner_id);
  END IF;
  IF TG_OP <> 'DELETE' AND NEW.label = 'HOME' AND (TG_OP = 'INSERT'
     OR (NEW.owner_id, NEW.point, NEW.label) IS DISTINCT FROM (OLD.owner_id, OLD.point, OLD.label))
  THEN
    PERFORM public.public_mark_user(NEW.owner_id);
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER placehint_public_changed AFTER INSERT OR UPDATE OR DELETE
ON history_placehint FOR EACH ROW EXECUTE FUNCTION app.public_hint_changed();

CREATE FUNCTION app.public_person_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NEW.display_name IS DISTINCT FROM OLD.display_name THEN
    PERFORM public.public_mark_person(NEW.id);
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER person_public_changed AFTER UPDATE ON accounts_person
FOR EACH ROW EXECUTE FUNCTION app.public_person_changed();

CREATE FUNCTION app.public_user_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF (NEW.person_id, NEW.is_active) IS DISTINCT FROM (OLD.person_id, OLD.is_active) THEN
    PERFORM public.public_mark_user(NEW.id);
    PERFORM public.public_mark_person(OLD.person_id);
    PERFORM public.public_build_profile(NEW.id);
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER user_public_changed AFTER UPDATE ON accounts_user
FOR EACH ROW EXECUTE FUNCTION app.public_user_changed();

CREATE FUNCTION app.public_profile_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF TG_OP <> 'INSERT' THEN
    PERFORM public.public_build_profile(OLD.user_id);
  END IF;
  IF TG_OP = 'INSERT' OR (TG_OP = 'UPDATE' AND NEW.user_id <> OLD.user_id) THEN
    PERFORM public.public_build_profile(NEW.user_id);
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER publicprofile_changed AFTER INSERT OR UPDATE OR DELETE ON accounts_publicprofile
FOR EACH ROW EXECUTE FUNCTION app.public_profile_changed();

-- A participant row inserted with consent: only by the participant's managing user, as core
-- 0002's guard already requires for a change of consent (§6.6).
CREATE FUNCTION app.public_guard_participant_insert() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF NEW.public_consent AND current_user <> 'travel_owner'
     AND NOT app.manages_person(NEW.person_id) THEN
    RAISE EXCEPTION 'only the participant decides their public consent'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER participant_consent_insert_guard BEFORE INSERT ON trips_tripparticipant
FOR EACH ROW EXECUTE FUNCTION app.public_guard_participant_insert();

-- The owner picks the public page's photos (§6.5 `public_selected`); authors agree with
-- `public_consent`. Anyone who may update a photo may still unpick it.
CREATE FUNCTION app.public_guard_media_selected() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF current_user = 'travel_owner' THEN
    RETURN NEW;
  END IF;
  IF NEW.public_selected
     AND (TG_OP = 'INSERT' OR NOT OLD.public_selected OR NEW.trip_id IS DISTINCT FROM OLD.trip_id)
     AND NOT (NEW.trip_id IS NOT NULL AND app.can_create()
              AND app.trip_owner(NEW.trip_id) = app.user_id()) THEN
    RAISE EXCEPTION 'only the trip''s owner picks photos for its public page'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER media_public_selected_guard BEFORE INSERT OR UPDATE ON media_media
FOR EACH ROW EXECUTE FUNCTION app.public_guard_media_selected();

-- --- Entry points for travel_app ---------------------------------------------------------------

-- Rebuild (or withdraw) one trip's snapshot from the database's state; reveals nothing.
CREATE FUNCTION app.public_rebuild(t bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  PERFORM public.public_build_trip(t);
END $$;

-- The worker: build up to `n` queued trips. A trip whose build fails is withdrawn (fail closed)
-- and retried by the next sweep.
CREATE FUNCTION app.public_process_queue(n integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  t bigint;
  done integer := 0;
BEGIN
  FOR t IN
    SELECT trip_id FROM public_publictripstate WHERE dirty
     ORDER BY queued_at NULLS FIRST, trip_id
     LIMIT greatest(1, least(coalesce(n, 50), 500))
     FOR UPDATE SKIP LOCKED
  LOOP
    BEGIN
      PERFORM public.public_build_trip(t);
    EXCEPTION WHEN OTHERS THEN
      DELETE FROM public_publictripsnapshot WHERE trip_id = t;
      UPDATE public_publictripstate SET dirty = false, failed_at = now() WHERE trip_id = t;
      PERFORM public.public_build_profile((SELECT owner_id FROM trips_trip WHERE id = t));
      RAISE WARNING 'public snapshot of trip % withdrawn: build failed (%)', t, SQLSTATE;
    END;
    done := done + 1;
  END LOOP;
  RETURN done;
END $$;

-- Queue what is out of date: public trips never built, built with another radius or builder
-- version, or whose build failed; snapshots of trips that are no longer public.
CREATE FUNCTION app.public_queue_stale() RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  marked integer;
BEGIN
  INSERT INTO public_publictripstate AS s (trip_id, dirty, queued_at)
  SELECT t.id, true, now() FROM trips_trip t
   WHERE t.visibility = 'public' AND t.status = 'confirmed'
     AND NOT EXISTS (
       SELECT 1 FROM public_publictripstate x
        WHERE x.trip_id = t.id AND NOT x.dirty AND x.failed_at IS NULL
          AND x.radius_m = public.public_radius_m()
          AND x.builder_version = public.public_builder_version())
  UNION
  SELECT sn.trip_id, true, now() FROM public_publictripsnapshot sn
   WHERE NOT EXISTS (SELECT 1 FROM trips_trip t WHERE t.id = sn.trip_id
                      AND t.visibility = 'public' AND t.status = 'confirmed')
  ON CONFLICT (trip_id) DO UPDATE SET dirty = true, queued_at = now() WHERE NOT s.dirty;
  GET DIAGNOSTICS marked = ROW_COUNT;
  IF marked > 0 THEN
    PERFORM public.public_defer_build();
  END IF;
  RETURN marked;
END $$;

-- What the public page would show, for those who may read the trip's sharing settings (§6.3):
-- the same content the builder writes, with the photos' own ids (shown through the private
-- photo endpoints) and how much of the trip it leaves out.
CREATE FUNCTION app.public_preview(t bigint) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  c jsonb;
BEGIN
  IF NOT coalesce(app.can_edit_trip_core(t), false) THEN
    RAISE EXCEPTION 'not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  c := public.public_trip_content(t, true);
  IF c IS NULL THEN
    RETURN NULL;
  END IF;
  RETURN c || jsonb_build_object(
    'legs_total', (SELECT count(*) FROM trips_leg WHERE trip_id = t),
    'notes_total', (SELECT count(*) FROM trips_tripnote WHERE trip_id = t),
    'photos_total', (SELECT count(*) FROM media_media WHERE trip_id = t),
    'stops_total', (SELECT count(*) FROM trips_stop WHERE trip_id = t));
END $$;

CREATE FUNCTION app.public_status(t bigint) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT CASE WHEN coalesce(app.can_edit_trip_core(t), false) THEN jsonb_build_object(
    'published_at', (SELECT generated_at FROM public_publictripsnapshot WHERE trip_id = t),
    'pending', coalesce((SELECT dirty FROM public_publictripstate WHERE trip_id = t), false),
    'failed', coalesce((SELECT failed_at IS NOT NULL FROM public_publictripstate
                         WHERE trip_id = t), false)) END
$$;

-- The trip's owner picks which of its photos the public page may show (each still needs its
-- author's consent). Returns how many are picked.
CREATE FUNCTION app.set_public_photos(t bigint, ids bigint[]) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  wanted bigint[] := coalesce(ids, '{}');
BEGIN
  IF NOT (app.can_create() AND app.trip_owner(t) = app.user_id()) THEN
    RAISE EXCEPTION 'not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF EXISTS (SELECT 1 FROM unnest(wanted) i
              WHERE NOT EXISTS (SELECT 1 FROM media_media m WHERE m.id = i AND m.trip_id = t))
  THEN
    RAISE EXCEPTION 'not a photo of this trip' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  UPDATE media_media SET public_selected = (id = ANY(wanted))
   WHERE trip_id = t AND public_selected IS DISTINCT FROM (id = ANY(wanted));
  RETURN (SELECT count(*) FROM media_media WHERE trip_id = t AND public_selected);
END $$;

-- Helpers stay with the owner role: travel_app calls only the app.* entry points above.
REVOKE EXECUTE ON FUNCTION public.public_builder_version() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_radius_m() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_new_slug() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_trip_users(bigint) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_trip_people(bigint) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_trip_zones(bigint, integer) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_leg_allowed(bigint, bigint, bigint, bigint[]) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_place_label(bigint) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_trip_content(bigint, boolean) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_build_profile(bigint) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_build_trip(bigint) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_defer_build() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_mark_trip(bigint) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_live_trips() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_mark_person(bigint) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_mark_user(bigint) FROM PUBLIC;
"""

BACKWARD = r"""
DROP TRIGGER media_public_selected_guard ON media_media;
DROP TRIGGER participant_consent_insert_guard ON trips_tripparticipant;
DROP TRIGGER publicprofile_changed ON accounts_publicprofile;
DROP TRIGGER user_public_changed ON accounts_user;
DROP TRIGGER person_public_changed ON accounts_person;
DROP TRIGGER placehint_public_changed ON history_placehint;
DROP TRIGGER homeperiod_public_changed ON history_homeperiod;
DROP TRIGGER place_public_changed ON trips_place;
DROP TRIGGER legoverride_public_changed ON trips_legparticipantoverride;
DROP TRIGGER media_public_changed ON media_media;
DROP TRIGGER track_public_changed ON trips_trackcontribution;
DROP TRIGGER note_public_changed ON trips_tripnote;
DROP TRIGGER participant_public_changed ON trips_tripparticipant;
DROP TRIGGER stop_public_changed ON trips_stop;
DROP TRIGGER leg_public_changed ON trips_leg;
DROP TRIGGER trip_public_changed ON trips_trip;
DROP TRIGGER trip_public_guard ON trips_trip;
DROP FUNCTION app.set_public_photos(bigint, bigint[]);
DROP FUNCTION app.public_status(bigint);
DROP FUNCTION app.public_preview(bigint);
DROP FUNCTION app.public_queue_stale();
DROP FUNCTION app.public_process_queue(integer);
DROP FUNCTION app.public_rebuild(bigint);
DROP FUNCTION app.public_guard_media_selected();
DROP FUNCTION app.public_guard_participant_insert();
DROP FUNCTION app.public_profile_changed();
DROP FUNCTION app.public_user_changed();
DROP FUNCTION app.public_person_changed();
DROP FUNCTION app.public_hint_changed();
DROP FUNCTION app.public_home_changed();
DROP FUNCTION app.public_place_changed();
DROP FUNCTION app.public_override_changed();
DROP FUNCTION app.public_row_changed();
DROP FUNCTION app.public_trip_changed();
DROP FUNCTION app.public_guard_trip();
DROP FUNCTION public.public_mark_user(bigint);
DROP FUNCTION public.public_mark_person(bigint);
DROP FUNCTION public.public_live_trips();
DROP FUNCTION public.public_mark_trip(bigint);
DROP FUNCTION public.public_defer_build();
DROP FUNCTION public.public_build_trip(bigint);
DROP FUNCTION public.public_build_profile(bigint);
DROP FUNCTION public.public_trip_content(bigint, boolean);
DROP FUNCTION public.public_place_label(bigint);
DROP FUNCTION public.public_leg_allowed(bigint, bigint, bigint, bigint[]);
DROP FUNCTION public.public_trip_zones(bigint, integer);
DROP FUNCTION public.public_trip_people(bigint);
DROP FUNCTION public.public_trip_users(bigint);
DROP FUNCTION public.public_new_slug();
DROP FUNCTION public.public_radius_m();
DROP FUNCTION public.public_builder_version();
DROP INDEX trip_public_partial_idx;
DELETE FROM public_publicsettings;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("public", "0001_initial"),
        ("accounts", "0009_upload_token_scopes"),
        ("geo", "0006_territory_territorypiece"),
        ("history", "0016_home_period_write_policy"),
        ("media", "0005_photo_upload_origin"),
        ("trips", "0017_token_trip_closed"),
    ]

    operations = [
        migrations.DeleteModel(name="PublicMediaFile"),
        migrations.DeleteModel(name="PublicTripSnapshot"),
        migrations.DeleteModel(name="PublicProfileSnapshot"),
        migrations.CreateModel(
            name="PublicProfileSnapshot",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("user_id", models.BigIntegerField(unique=True)),
                ("slug", models.SlugField(max_length=64, unique=True)),
                ("display_name", models.CharField(max_length=150)),
                ("bio", models.TextField(blank=True)),
                ("trips", models.JSONField(default=list)),
                ("generated_at", models.DateTimeField()),
            ],
        ),
        migrations.CreateModel(
            name="PublicTripSnapshot",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("trip_id", models.BigIntegerField(unique=True)),
                ("slug", models.CharField(max_length=22, unique=True)),
                ("mode", models.CharField(max_length=16)),
                ("title", models.CharField(max_length=200)),
                ("description", models.TextField(blank=True)),
                ("start_date", models.DateField()),
                ("end_date", models.DateField()),
                (
                    "date_precision",
                    models.CharField(
                        choices=[
                            ("exact", "Exact"),
                            ("day", "Day"),
                            ("month", "Month"),
                            ("year", "Year"),
                            ("approximate", "Approximate"),
                        ],
                        max_length=16,
                    ),
                ),
                (
                    "geometry",
                    django.contrib.gis.db.models.fields.MultiLineStringField(
                        blank=True, null=True, srid=4326
                    ),
                ),
                ("legs", models.JSONField(default=list)),
                ("stops", models.JSONField(default=list)),
                ("participants", models.JSONField(default=list)),
                ("notes", models.JSONField(default=list)),
                ("attribution", models.JSONField(default=list)),
                ("generated_at", models.DateTimeField()),
            ],
        ),
        migrations.CreateModel(
            name="PublicTripState",
            fields=[
                ("trip_id", models.BigIntegerField(primary_key=True, serialize=False)),
                ("dirty", models.BooleanField(default=True)),
                ("queued_at", models.DateTimeField(blank=True, null=True)),
                ("built_at", models.DateTimeField(blank=True, null=True)),
                ("radius_m", models.PositiveIntegerField(blank=True, null=True)),
                ("builder_version", models.PositiveIntegerField(blank=True, null=True)),
                ("failed_at", models.DateTimeField(blank=True, null=True)),
            ],
        ),
        migrations.CreateModel(
            name="PublicSettings",
            fields=[
                (
                    "id",
                    models.PositiveSmallIntegerField(default=1, primary_key=True, serialize=False),
                ),
                ("radius_m", models.PositiveIntegerField(default=1000)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("id", 1)), name="publicsettings_one_row"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("radius_m__gte", 200)),
                        name="publicsettings_radius_floor",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="PublicMediaFile",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("position", models.PositiveIntegerField()),
                ("display_path", models.CharField(max_length=500)),
                ("thumb_path", models.CharField(max_length=500)),
                ("width", models.PositiveIntegerField(blank=True, null=True)),
                ("height", models.PositiveIntegerField(blank=True, null=True)),
                (
                    "snapshot",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.DB_CASCADE,
                        related_name="files",
                        to="public.publictripsnapshot",
                    ),
                ),
            ],
        ),
        migrations.RunSQL(FORWARD, BACKWARD),
    ]
