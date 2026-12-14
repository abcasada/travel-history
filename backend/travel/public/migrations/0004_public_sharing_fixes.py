"""Public sharing fixes from the second delta review (work-order item 42d; docs/review/
2026-12-14-delta-2.md; permissions.md §6.5, §6.6; D-450). Builder version 3, so the sweep and
`migrate` rebuild every snapshot.

1. S-1, zones and trims keyed by the crossing, not the trip. 0003's trim was a fresh draw per
   trip, leg, piece and end, so many pages leaving one home along one road averaged it away and
   found the zone's edge, and three edges the home. Now:
   - each home's zone is centred a keyed distance (up to a third of the radius) in a keyed
     direction off the home and is that much wider, so the home keeps the full radius on every
     side and even exact edges locate only the shifted centre. The shift is keyed by the home's
     0.01° grid cell, so two records of one home (a pinned period and the Timeline's HOME hint,
     two people living there) share it rather than giving independent samples;
   - an end on a zone's edge is trimmed 100 to 300 m by a keyed amount for that zone and the
     crossing's 10° sector from its centre: every page, leg and direction leaving a home along
     one road is cut at the same place, so many pages give one sample.
2. S-2, a home without a map pin protects nothing: a public trip of anyone with a non-rejected
   home without a point is not published (fail closed; withdrawn if it was) until every such
   home has a pin. The preview and the sharing status count them (never which or whose); the
   API refuses turning sharing on while any exist.
3. S-3, a trip left dirty with no job: the hourly sweep queues a build whenever any row is
   dirty (not only rows it marked), and a build that had to skip a row another transaction held
   leaves a retry a minute later.
4. N-1, public photo addresses are an HMAC with the builder's key (as `avatar_id`), not md5 of
   the slug and the photo's id.
5. N-2, an owner change (a transfer) also resets the giver's times opt-in, description, photo
   picks and link, whether or not the trip was public at that moment.
6. N-3, `app.public_unshare(trip)`: the trip's owner takes its page down whatever their role
   (a Viewer included); the preview and status answer the owner too.
7. N-4, a stop on a leg the consent rules leave out is left out too.
8. N-5, a new link when sharing is turned on again and when a listed trip becomes unlisted.
9. N-6, the public description and link are the owner's (an Admin or Member) in SQL as well.
"""

import importlib
import re

from django.db import migrations

FORWARD = r"""
CREATE OR REPLACE FUNCTION public.public_builder_version() RETURNS integer
LANGUAGE sql IMMUTABLE AS $$ SELECT 3 $$;

-- A number in [0, 1) from the key and a label: four bytes (`part` picks which) of an HMAC.
CREATE FUNCTION public.public_keyed_unit(key bytea, label text, part integer)
RETURNS double precision
LANGUAGE sql IMMUTABLE SET search_path = public, pg_temp AS $$
  SELECT (('x' || encode(substring(hmac(convert_to(label, 'UTF8'), key, 'sha256')
                                   FROM 1 + 4 * part FOR 4), 'hex'))::bit(32)::bigint
         )::double precision / 4294967296.0
$$;

-- Non-rejected homes without a map pin of everyone on the trip: they make no zone (S-2).
CREATE FUNCTION public.public_trip_pinless_homes(t bigint) RETURNS integer
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
  SELECT count(*)::integer FROM history_homeperiod h
   WHERE h.person_id = ANY(public.public_trip_people(t))
     AND h.point IS NULL AND h.status <> 'rejected'
$$;

-- The privacy zones one by one (D-25, D-450): every home of everyone on the trip, its centre
-- moved a keyed distance (up to radius / 3) in a keyed direction, the circle widened by
-- radius / 3 so the home keeps the full radius on every side. Keyed by the home's 0.01° cell,
-- so records of one home share the move.
CREATE FUNCTION public.public_trip_zone_set(t bigint, radius integer)
RETURNS TABLE (zone_key text, zone_centre geometry, zone_circle geometry)
LANGUAGE plpgsql STABLE SET search_path = public, pg_temp AS $$
DECLARE
  k bytea := public.public_trim_key();
  shift double precision := radius / 3.0;
BEGIN
  IF k IS NULL THEN
    RAISE EXCEPTION 'public_publicsettings has no trim key';
  END IF;
  RETURN QUERY
  WITH people AS (SELECT unnest(public.public_trip_people(t)) AS p),
  accounts AS (
    SELECT unnest(public.public_trip_users(t)) AS u
    UNION SELECT au.id FROM accounts_user au JOIN people ON people.p = au.person_id
  ),
  homes AS (
    SELECT h.point AS pt FROM history_homeperiod h JOIN people ON people.p = h.person_id
     WHERE h.point IS NOT NULL AND h.status <> 'rejected'
    UNION
    SELECT ph.point FROM history_placehint ph JOIN accounts a ON a.u = ph.owner_id
     WHERE ph.label = 'HOME'
  ),
  keyed AS (
    SELECT homes.pt, ST_AsText(ST_SnapToGrid(homes.pt, 0.01)) AS cell FROM homes
  ),
  moved AS (
    SELECT keyed.cell,
           ST_Project(keyed.pt::geography,
                      shift * sqrt(public.public_keyed_unit(k, 'zone:' || keyed.cell, 0)),
                      2 * pi() * public.public_keyed_unit(k, 'zone:' || keyed.cell, 1)
                     )::geometry AS centre
      FROM keyed
  )
  SELECT moved.cell, moved.centre,
         ST_Buffer(moved.centre::geography, radius + shift, 'quad_segs=16')::geometry
    FROM moved;
END $$;

CREATE OR REPLACE FUNCTION public.public_trip_zones(t bigint, radius integer) RETURNS geometry
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
  SELECT ST_Union(zone_circle) FROM public.public_trip_zone_set(t, radius)
$$;

-- How far (100 to 300 m) to trim a line where it crosses one zone's edge in one 10° sector:
-- the same for every page, leg and direction along that road (D-450).
CREATE FUNCTION public.public_crossing_trim_m(key bytea, zone text, sector integer)
RETURNS double precision
LANGUAGE sql IMMUTABLE SET search_path = public, pg_temp AS $$
  SELECT 100 + floor(public.public_keyed_unit(key, concat_ws(':', 'trim', zone, sector), 0) * 201)
$$;

-- The trim for an end on a zone's edge: that of the zone whose edge it lies on (the nearest),
-- in the sector of its bearing from that zone's centre.
CREATE FUNCTION public.public_crossing_trim(
  p geometry, zone_keys text[], centres geometry[], circles geometry[], key bytea
) RETURNS double precision
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
  SELECT public.public_crossing_trim_m(key, z.zk,
           floor(degrees(ST_Azimuth(z.c::geography, p::geography)) / 10)::integer % 36)
    FROM unnest(zone_keys, centres, circles) AS z(zk, c, ring)
   ORDER BY ST_Distance(p, ST_Boundary(z.ring)), z.zk
   LIMIT 1
$$;

-- Trims every end of `g` (a clipped multi-line) that lies on a zone's edge; a piece shorter
-- than its trims is dropped.
CREATE FUNCTION public.public_trim_crossings(
  g geometry, zones geometry, zone_keys text[], centres geometry[], circles geometry[], key bytea
) RETURNS geometry
LANGUAGE plpgsql STABLE SET search_path = public, pg_temp AS $$
DECLARE
  ln geometry;
  len double precision;
  cut_start double precision;
  cut_end double precision;
  kept geometry[] := '{}';
BEGIN
  IF g IS NULL OR zones IS NULL THEN
    RETURN g;
  END IF;
  IF key IS NULL THEN
    RAISE EXCEPTION 'public_publicsettings has no trim key';
  END IF;
  FOR i IN 1..ST_NumGeometries(g) LOOP
    ln := ST_GeometryN(g, i);
    len := ST_Length(ln::geography);
    cut_start := CASE WHEN ST_DWithin(ST_StartPoint(ln), zones, 1e-7)
                      THEN public.public_crossing_trim(ST_StartPoint(ln), zone_keys, centres,
                                                       circles, key)
                      ELSE 0 END;
    cut_end := CASE WHEN ST_DWithin(ST_EndPoint(ln), zones, 1e-7)
                    THEN public.public_crossing_trim(ST_EndPoint(ln), zone_keys, centres,
                                                     circles, key)
                    ELSE 0 END;
    CONTINUE WHEN len IS NULL OR cut_start + cut_end >= len;
    IF cut_start + cut_end > 0 THEN
      ln := ST_LineSubstring(ln::geography, cut_start / len, 1 - cut_end / len)::geometry;
    END IF;
    kept := kept || ST_SetSRID(ln, 4326);
  END LOOP;
  IF cardinality(kept) = 0 THEN
    RETURN NULL;
  END IF;
  RETURN ST_Multi(ST_Collect(kept));
END $$;

-- The allowlist (§6.5). `preview` computes it for a trip that isn't public yet.
CREATE OR REPLACE FUNCTION public.public_trip_content(t bigint, preview boolean) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path = public, pg_temp AS $$
DECLARE
  tr trips_trip;
  radius integer := public.public_radius_m();
  key bytea := public.public_trim_key();
  owner_person bigint;
  consenting bigint[];
  allowed bigint[];
  zone_keys text[];
  centres geometry[];
  circles geometry[];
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
  -- A home without a pin makes no zone: publish nothing until it has one (S-2, fail closed).
  IF NOT preview AND public.public_trip_pinless_homes(t) > 0 THEN
    RETURN NULL;
  END IF;
  SELECT coalesce(array_agg(person_id), '{}') INTO consenting
    FROM trips_tripparticipant WHERE trip_id = t AND public_consent;
  SELECT array_agg(z.zone_key ORDER BY z.zone_key), array_agg(z.zone_centre ORDER BY z.zone_key),
         array_agg(z.zone_circle ORDER BY z.zone_key), ST_Union(z.zone_circle)
    INTO zone_keys, centres, circles, zones
    FROM public.public_trip_zone_set(t, radius) z;
  -- Legs the consent rules allow, with a route or not: their stops may appear (N-4).
  SELECT coalesce(array_agg(l.id), '{}') INTO allowed
    FROM trips_leg l
   WHERE l.trip_id = t AND public.public_leg_allowed(l.id, tr.owner_id, owner_person, consenting);

  FOR lg IN
    SELECT l.id, l.mode, r.geom, r.attribution
      FROM trips_leg l JOIN trips_route r ON r.id = l.current_route_id
     WHERE l.trip_id = t AND l.id = ANY(allowed)
     ORDER BY l.sequence, l.id
  LOOP
    -- Simplify first and clip last, so no published vertex lies inside a zone; then trim the
    -- ends the zones made, by the crossing (D-440, D-450).
    g := ST_SimplifyPreserveTopology(lg.geom, 0.0003);
    IF zones IS NOT NULL THEN
      g := ST_Difference(g, zones);
    END IF;
    g := ST_Multi(ST_CollectionExtract(g, 2));
    CONTINUE WHEN g IS NULL OR ST_IsEmpty(g);
    g := public.public_trim_crossings(g, zones, zone_keys, centres, circles, key);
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

  -- Times only when the owner ticked them (Q-11), and only exact ones, in the stop's zone.
  SELECT coalesce(jsonb_agg(jsonb_strip_nulls(jsonb_build_object(
                   'label', s.label, 'arrive_time', s.arrive_time,
                   'depart_time', s.depart_time)) || jsonb_build_object('date', s.d)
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
             CASE WHEN tr.public_show_times AND st.time_precision = 'exact'
                  THEN to_char(st.arrive_utc AT TIME ZONE coalesce(nullif(st.tz, ''), 'UTC'),
                               'HH24:MI')
             END AS arrive_time,
             CASE WHEN tr.public_show_times AND st.time_precision = 'exact'
                  THEN to_char(st.depart_utc AT TIME ZONE coalesce(nullif(st.tz, ''), 'UTC'),
                               'HH24:MI')
             END AS depart_time,
             public.public_place_label(pl.id) AS label
        FROM trips_stop st JOIN trips_place pl ON pl.id = st.place_id
       WHERE st.trip_id = t AND (st.leg_id IS NULL OR st.leg_id = ANY(allowed))
         AND (zones IS NULL OR NOT ST_Intersects(pl.point, zones))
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

CREATE OR REPLACE FUNCTION public.public_build_trip(t bigint) RETURNS void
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
    -- Keyed like `avatar_id` (N-1): stable across rebuilds, new with a new link, and nothing
    -- about the photo (its id) can be tried against it.
    INSERT INTO public_publicmediafile
      (id, snapshot_id, position, display_path, thumb_path, width, height)
    SELECT substring(encode(hmac(convert_to(concat_ws(':', 'pm', trip_slug, m.id), 'UTF8'),
                                 public.public_trim_key(), 'sha256'), 'hex') FROM 1 FOR 32
                    )::uuid,
           snap, e.ord - 1, m.display_path, m.thumb_path, m.width, m.height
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

-- A build task a minute from now, unless one is already waiting (S-3: a row another
-- transaction held while a build ran).
CREATE FUNCTION public.public_defer_retry() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM procrastinate_jobs
                  WHERE task_name = 'public.build_snapshots' AND status = 'todo'
                    AND scheduled_at > now()) THEN
    PERFORM procrastinate_defer_jobs_v1(ARRAY[ROW(
      'maintenance', 'public.build_snapshots', 0, 'public-snapshots', NULL, '{}'::jsonb,
      now() + interval '1 minute'
    )::procrastinate_job_to_defer_v1]);
  END IF;
END $$;

-- The worker: build up to `n` queued trips. A trip whose build fails is withdrawn (fail closed)
-- and retried by the next sweep. A row still dirty after the last batch was held by another
-- transaction (which queued nothing, the row being dirty already): retry shortly (S-3).
CREATE OR REPLACE FUNCTION app.public_process_queue(n integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  t bigint;
  done integer := 0;
  batch integer := greatest(1, least(coalesce(n, 50), 500));
BEGIN
  FOR t IN
    SELECT trip_id FROM public_publictripstate WHERE dirty
     ORDER BY queued_at NULLS FIRST, trip_id
     LIMIT batch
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
  IF done < batch AND EXISTS (SELECT 1 FROM public_publictripstate WHERE dirty) THEN
    PERFORM public.public_defer_retry();
  END IF;
  RETURN done;
END $$;

-- Queue what is out of date: public trips never built, built with another radius or builder
-- version, or whose build failed; snapshots of trips that are no longer public. And build
-- whenever any row is dirty, whether or not this marked it: its job may be lost (S-3).
CREATE OR REPLACE FUNCTION app.public_queue_stale() RETURNS integer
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
  IF marked > 0 OR EXISTS (SELECT 1 FROM public_publictripstate WHERE dirty) THEN
    PERFORM public.public_defer_build();
  END IF;
  RETURN marked;
END $$;

-- Who reads a trip's sharing settings, status and preview: its core editors, and its owner
-- whatever their role (a Viewer owner may take the page down, N-3).
CREATE FUNCTION public.public_sharing_reader(t bigint) RETURNS boolean
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
  SELECT coalesce(app.can_edit_trip_core(t), false)
      OR coalesce(app.is_family() AND EXISTS (
           SELECT 1 FROM trips_trip WHERE id = t AND owner_id = app.user_id()), false)
$$;

CREATE OR REPLACE FUNCTION app.public_preview(t bigint) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  c jsonb;
BEGIN
  IF NOT public.public_sharing_reader(t) THEN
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
    'stops_total', (SELECT count(*) FROM trips_stop WHERE trip_id = t),
    'unprotected_homes', public.public_trip_pinless_homes(t));
END $$;

CREATE OR REPLACE FUNCTION app.public_status(t bigint) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT CASE WHEN public.public_sharing_reader(t) THEN jsonb_build_object(
    'published_at', (SELECT generated_at FROM public_publictripsnapshot WHERE trip_id = t),
    'pending', coalesce((SELECT dirty FROM public_publictripstate WHERE trip_id = t), false),
    'failed', coalesce((SELECT failed_at IS NOT NULL FROM public_publictripstate
                         WHERE trip_id = t), false),
    'unprotected_homes', public.public_trip_pinless_homes(t)) END
$$;

-- The trip's owner takes its public page down, whatever their role now (N-3): withdrawing
-- one's own page never needs more than owning it. Returns whether it was public.
CREATE FUNCTION app.public_unshare(t bigint) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NOT coalesce(app.is_family() AND EXISTS (
       SELECT 1 FROM trips_trip WHERE id = t AND owner_id = app.user_id()), false) THEN
    RAISE EXCEPTION 'not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  UPDATE trips_trip SET visibility = 'family', public_mode = '', updated_at = now()
   WHERE id = t AND visibility = 'public';
  RETURN FOUND;
END $$;

-- Before a trip row is written (D-420, D-450): only its owner (an Admin or Member) makes it
-- public, changes how, describes the public page or gives it another link (N-6). A new owner
-- starts from nothing: no page, no times, no description, a new link (N-2; the photo picks are
-- cleared after the write). Turning sharing on again, or taking a listed trip off the profile,
-- makes a new link (N-5).
CREATE OR REPLACE FUNCTION app.public_guard_trip() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE
  owner_ok boolean;
  words_or_link boolean;
BEGIN
  IF current_user <> 'travel_owner' THEN
    owner_ok := coalesce(NEW.owner_id = app.user_id() AND app.can_create(), false);
    IF NEW.visibility = 'public'
       AND (TG_OP = 'INSERT' OR OLD.visibility <> 'public'
            OR NEW.public_mode IS DISTINCT FROM OLD.public_mode)
       AND NOT owner_ok THEN
      RAISE EXCEPTION 'only the trip''s owner shares it publicly'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF TG_OP = 'INSERT' THEN
      words_or_link := NEW.public_description <> '';
    ELSE
      words_or_link := (NEW.public_description, NEW.public_slug)
                       IS DISTINCT FROM (OLD.public_description, OLD.public_slug);
    END IF;
    IF words_or_link AND NOT owner_ok THEN
      RAISE EXCEPTION 'only the trip''s owner describes its public page or changes its link'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
  END IF;
  IF TG_OP <> 'UPDATE' THEN
    RETURN NEW;
  END IF;
  IF NEW.owner_id IS DISTINCT FROM OLD.owner_id THEN
    IF NEW.visibility = 'public' THEN
      NEW.visibility := 'family';
    END IF;
    NEW.public_mode := '';
    NEW.public_show_times := false;
    NEW.public_description := '';
    -- public.public_new_slug() inline: this runs as the caller, who can't call the helper.
    NEW.public_slug := translate(rtrim(encode(gen_random_bytes(16), 'base64'), '='), '+/', '-_');
  ELSIF NEW.visibility = 'public'
        AND (OLD.visibility <> 'public'
             OR (OLD.public_mode = 'listed' AND NEW.public_mode = 'unlisted')) THEN
    NEW.public_slug := translate(rtrim(encode(gen_random_bytes(16), 'base64'), '='), '+/', '-_');
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION app.public_trip_changed() RETURNS trigger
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
    -- The giver's photo picks don't pass to the new owner (N-2).
    UPDATE media_media SET public_selected = false WHERE trip_id = NEW.id AND public_selected;
    PERFORM public.public_build_profile(OLD.owner_id);
  END IF;
  RETURN NULL;
END $$;

DROP FUNCTION public.public_trim_ends(geometry, geometry, bytea, bigint, bigint);
DROP FUNCTION public.public_trim_m(bytea, bigint, bigint, integer, text);

REVOKE EXECUTE ON FUNCTION public.public_keyed_unit(bytea, text, integer) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_trip_pinless_homes(bigint) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_trip_zone_set(bigint, integer) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_crossing_trim_m(bytea, text, integer) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_crossing_trim(
  geometry, text[], geometry[], geometry[], bytea) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_trim_crossings(
  geometry, geometry, text[], geometry[], geometry[], bytea) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_defer_retry() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_sharing_reader(bigint) FROM PUBLIC;
"""

BACKWARD_DROPS = r"""
DROP FUNCTION app.public_unshare(bigint);
DROP FUNCTION public.public_defer_retry();
DROP FUNCTION public.public_trim_crossings(
  geometry, geometry, text[], geometry[], geometry[], bytea);
DROP FUNCTION public.public_crossing_trim(geometry, text[], geometry[], geometry[], bytea);
DROP FUNCTION public.public_crossing_trim_m(bytea, text, integer);
"""

BACKWARD_LATE_DROPS = r"""
DROP FUNCTION public.public_sharing_reader(bigint);
DROP FUNCTION public.public_trip_zone_set(bigint, integer);
DROP FUNCTION public.public_trip_pinless_homes(bigint);
DROP FUNCTION public.public_keyed_unit(bytea, text, integer);
"""

# Restored on reverse, from the text of the migration that last defined each (0002 or 0003).
FROM_0002 = (
    "public.public_trip_zones",
    "public.public_build_trip",
    "app.public_process_queue",
    "app.public_queue_stale",
    "app.public_preview",
    "app.public_status",
    "app.public_guard_trip",
    "app.public_trip_changed",
)
FROM_0003 = (
    "public.public_trim_m",
    "public.public_trim_ends",
    "public.public_trip_content",
)


def _definition(source: str, name: str) -> str:
    match = re.search(
        rf"CREATE (?:OR REPLACE )?FUNCTION {re.escape(name)}\(.*?AS \$\$.*?\$\$;",
        source,
        flags=re.DOTALL,
    )
    return re.sub(r"^CREATE (?:OR REPLACE )?FUNCTION", "CREATE OR REPLACE FUNCTION", match[0])


def _restore_0003_builder(apps, schema_editor):  # noqa: ARG001
    """Reverse: the earlier migrations' own text of every function replaced or dropped here,
    builder version 2."""
    mod = "travel.public.migrations"
    old2 = importlib.import_module(f"{mod}.0002_public_sharing").FORWARD
    old3 = importlib.import_module(f"{mod}.0003_public_profiles_maps").FORWARD
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(BACKWARD_DROPS)
        for name in FROM_0002:
            cursor.execute(_definition(old2, name))
        for name in FROM_0003:
            cursor.execute(_definition(old3, name))
        cursor.execute(
            "CREATE OR REPLACE FUNCTION public.public_builder_version() RETURNS integer "
            "LANGUAGE sql IMMUTABLE AS $$ SELECT 2 $$;"
            "REVOKE EXECUTE ON FUNCTION public.public_trim_m(bytea, bigint, bigint, integer, text) "
            "FROM PUBLIC;"
            "REVOKE EXECUTE ON FUNCTION "
            "public.public_trim_ends(geometry, geometry, bytea, bigint, bigint) FROM PUBLIC;"
        )
        cursor.execute(BACKWARD_LATE_DROPS)


class Migration(migrations.Migration):
    dependencies = [
        ("public", "0003_public_profiles_maps"),
    ]

    operations = [
        migrations.RunSQL(FORWARD, migrations.RunSQL.noop),
        migrations.RunPython(migrations.RunPython.noop, _restore_0003_builder),
    ]
