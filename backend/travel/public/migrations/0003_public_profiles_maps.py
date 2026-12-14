"""Public sharing, polish (work-order item 39, T37; permissions.md §6.5, §6.6; D-440).

1. Profiles: the profile snapshot gains the avatar (`avatar_id`, the address it is served at,
   derived with a secret; `avatar_path`, the stripped thumbnail re-encode of the owner's own
   photo, D-220, never rendered) and `indexable` (the owner let search engines index the profile
   and its listed trips; accounts 0011 keeps when). A guard lets a profile take only a photo its
   own user wrote; a photo that changes rebuilds the profile it is the avatar of.
2. Trimmed ends: a line the privacy zones cut ends on a zone's edge, so with the radius known a
   home lies exactly that far from the end (D-420's known limit). Each end that touches a zone
   is now trimmed back a further 100 to 300 m along the line, an amount drawn from an HMAC of
   the trip, leg, piece and end with a secret key in `public_publicsettings` (`trim_key`, made
   by the database): stable across rebuilds, so comparing versions of a page teaches nothing,
   and not computable from anything public. A piece shorter than its trims is dropped.
3. Times: with the trip's `public_show_times` (owner opt-in, off by default, Q-11) each stop
   outside the zones also shows its local arrival and departure time, when they are exact.
   Leg times are never published (a leg's mode is only line styling, D-36). Only the trip's
   owner (an Admin or Member) turns them on, also in SQL; anyone may turn them off.
4. `public.public_builder_version()` is 2: the sweep and `migrate` rebuild every snapshot.
"""

import importlib
import re

from django.db import migrations, models

FORWARD = r"""
CREATE OR REPLACE FUNCTION public.public_builder_version() RETURNS integer
LANGUAGE sql IMMUTABLE AS $$ SELECT 2 $$;

CREATE FUNCTION public.public_trim_key() RETURNS bytea
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
  SELECT trim_key FROM public_publicsettings WHERE id = 1
$$;

-- How far (100 to 300 m) to trim one end of one piece of a published line: a keyed hash, so
-- the same on every rebuild and unknowable without the key.
CREATE FUNCTION public.public_trim_m(
  key bytea, t bigint, leg bigint, piece integer, side text
) RETURNS double precision
LANGUAGE sql IMMUTABLE SET search_path = public, pg_temp AS $$
  SELECT 100 + (('x' || encode(substring(
           hmac(convert_to(concat_ws(':', 'trim', t, leg, piece, side), 'UTF8'), key, 'sha256')
           FROM 1 FOR 4), 'hex'))::bit(32)::bigint % 201)::double precision
$$;

-- Trims every end of `g` (a clipped multi-line) that lies on a zone's edge (D-440).
CREATE FUNCTION public.public_trim_ends(
  g geometry, zones geometry, key bytea, t bigint, leg bigint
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
                      THEN public.public_trim_m(key, t, leg, i, 'start') ELSE 0 END;
    cut_end := CASE WHEN ST_DWithin(ST_EndPoint(ln), zones, 1e-7)
                    THEN public.public_trim_m(key, t, leg, i, 'end') ELSE 0 END;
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
    -- Simplify first and clip last, so no published vertex lies inside a zone; then trim the
    -- ends the zones made, so none sits on a zone's edge (D-440).
    g := ST_SimplifyPreserveTopology(lg.geom, 0.0003);
    IF zones IS NOT NULL THEN
      g := ST_Difference(g, zones);
    END IF;
    g := ST_Multi(ST_CollectionExtract(g, 2));
    CONTINUE WHEN g IS NULL OR ST_IsEmpty(g);
    g := public.public_trim_ends(g, zones, key, t, lg.id);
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

-- The profile snapshot: name, bio, the avatar (only a photo the user wrote, its stripped
-- thumbnail), whether it may be indexed, and the listed trips.
CREATE OR REPLACE FUNCTION public.public_build_profile(u bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  pr accounts_publicprofile;
  av_path text;
  av_id uuid;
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
  SELECT m.thumb_path INTO av_path FROM media_media m
   WHERE m.id = pr.avatar_id AND m.author_id = u AND m.source = 'local' AND m.thumb_path <> '';
  IF av_path IS NOT NULL THEN
    -- Keyed, so the address tells nothing about the photo; new with a new profile address.
    av_id := substring(encode(hmac(convert_to(concat_ws(':', 'avatar', pr.slug, pr.avatar_id),
                                              'UTF8'),
                                   public.public_trim_key(), 'sha256'), 'hex') FROM 1 FOR 32
                      )::uuid;
  END IF;
  INSERT INTO public_publicprofilesnapshot AS s
    (user_id, slug, display_name, bio, avatar_id, avatar_path, indexable, trips, generated_at)
  VALUES (u, pr.slug, pr.display_name, pr.bio, av_id, coalesce(av_path, ''), pr.allow_indexing,
    (SELECT coalesce(jsonb_agg(jsonb_build_object(
              'slug', sn.slug, 'title', sn.title, 'start_date', sn.start_date,
              'end_date', sn.end_date, 'date_precision', sn.date_precision)
              ORDER BY sn.start_date DESC, sn.id), '[]')
       FROM public_publictripsnapshot sn JOIN trips_trip tr ON tr.id = sn.trip_id
      WHERE tr.owner_id = u AND sn.mode = 'listed'),
    now())
  ON CONFLICT (user_id) DO UPDATE SET slug = EXCLUDED.slug, display_name = EXCLUDED.display_name,
    bio = EXCLUDED.bio, avatar_id = EXCLUDED.avatar_id, avatar_path = EXCLUDED.avatar_path,
    indexable = EXCLUDED.indexable, trips = EXCLUDED.trips, generated_at = EXCLUDED.generated_at;
END $$;

-- A profile's avatar is one of its own user's photos (§6.3 "Public profile"; D-440).
CREATE FUNCTION app.public_guard_profile_avatar() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF current_user = 'travel_owner' OR NEW.avatar_id IS NULL THEN
    RETURN NEW;
  END IF;
  IF TG_OP = 'UPDATE' AND NEW.avatar_id IS NOT DISTINCT FROM OLD.avatar_id
     AND NEW.user_id = OLD.user_id THEN
    RETURN NEW;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM media_media m
                  WHERE m.id = NEW.avatar_id AND m.author_id = NEW.user_id
                    AND m.source = 'local' AND m.thumb_path <> '') THEN
    RAISE EXCEPTION 'a profile picture must be one of your own photos'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER publicprofile_avatar_guard BEFORE INSERT OR UPDATE ON accounts_publicprofile
FOR EACH ROW EXECUTE FUNCTION app.public_guard_profile_avatar();

-- A photo that is someone's avatar changed hands or files: rebuild that profile. (Deleting it
-- clears the avatar through the foreign key, which the profile's own trigger sees.)
CREATE FUNCTION app.public_avatar_media_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF (NEW.author_id, NEW.thumb_path, NEW.source) IS DISTINCT FROM
     (OLD.author_id, OLD.thumb_path, OLD.source) THEN
    PERFORM public.public_build_profile(p.user_id)
       FROM accounts_publicprofile p WHERE p.avatar_id = NEW.id;
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER media_avatar_changed AFTER UPDATE ON media_media
FOR EACH ROW EXECUTE FUNCTION app.public_avatar_media_changed();

-- Times on the public page are the owner's choice, like publishing itself (Q-11; D-440).
CREATE FUNCTION app.public_guard_trip_times() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF current_user = 'travel_owner' THEN
    RETURN NEW;
  END IF;
  IF NEW.public_show_times
     AND (TG_OP = 'INSERT' OR NOT OLD.public_show_times)
     AND NOT (NEW.owner_id = app.user_id() AND app.can_create()) THEN
    RAISE EXCEPTION 'only the trip''s owner shows times on its public page'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER trip_public_times_guard BEFORE INSERT OR UPDATE ON trips_trip
FOR EACH ROW EXECUTE FUNCTION app.public_guard_trip_times();

REVOKE EXECUTE ON FUNCTION public.public_trim_key() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_trim_m(bytea, bigint, bigint, integer, text) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.public_trim_ends(geometry, geometry, bytea, bigint, bigint)
  FROM PUBLIC;
"""

BACKWARD = r"""
DROP TRIGGER trip_public_times_guard ON trips_trip;
DROP FUNCTION app.public_guard_trip_times();
DROP TRIGGER media_avatar_changed ON media_media;
DROP FUNCTION app.public_avatar_media_changed();
DROP TRIGGER publicprofile_avatar_guard ON accounts_publicprofile;
DROP FUNCTION app.public_guard_profile_avatar();
"""


def _restore_0002_builder(apps, schema_editor):  # noqa: ARG001
    """Reverse: 0002's own text of the two replaced functions, version 1, no trim helpers."""
    old = importlib.import_module("travel.public.migrations.0002_public_sharing").FORWARD
    with schema_editor.connection.cursor() as cursor:
        for name in ("public_trip_content", "public_build_profile"):
            match = re.search(
                rf"CREATE FUNCTION public\.{name}\(.*?\nEND \$\$;", old, flags=re.DOTALL
            )
            cursor.execute(match.group(0).replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION"))
        cursor.execute(
            "CREATE OR REPLACE FUNCTION public.public_builder_version() RETURNS integer "
            "LANGUAGE sql IMMUTABLE AS $$ SELECT 1 $$;"
            "DROP FUNCTION public.public_trim_ends(geometry, geometry, bytea, bigint, bigint);"
            "DROP FUNCTION public.public_trim_m(bytea, bigint, bigint, integer, text);"
            "DROP FUNCTION public.public_trim_key();"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("public", "0002_public_sharing"),
        ("accounts", "0011_public_profile_indexing"),
    ]

    operations = [
        migrations.AddField(
            model_name="publicprofilesnapshot",
            name="avatar_id",
            field=models.UUIDField(blank=True, null=True, unique=True),
        ),
        migrations.AddField(
            model_name="publicprofilesnapshot",
            name="avatar_path",
            field=models.CharField(blank=True, max_length=500),
        ),
        migrations.AddField(
            model_name="publicprofilesnapshot",
            name="indexable",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="publicsettings",
            name="trim_key",
            field=models.BinaryField(
                db_default=models.Func(models.Value(32), function="gen_random_bytes"),
                editable=False,
            ),
        ),
        migrations.RunSQL(FORWARD, BACKWARD),
        migrations.RunPython(migrations.RunPython.noop, _restore_0002_builder),
    ]
