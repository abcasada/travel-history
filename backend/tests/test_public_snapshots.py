"""The public snapshot builder and renderer (permissions.md §6.5, §6.6; work-order item 38,
D-420): sentinel leak tests, privacy-zone clipping, consent, and when snapshots are rebuilt or
withdrawn. Everything here is SYNTHETIC: generic public coordinates and made-up names."""

import datetime as dt
import json
import math
import uuid

import pytest
from django.contrib.gis.geos import LineString, MultiLineString, Point
from django.db import IntegrityError, connection, transaction
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange

from tests import photo_data
from tests.factories import (
    LegFactory,
    LocationPointFactory,
    ParticipantFactory,
    PersonFactory,
    RouteFactory,
    TripFactory,
    user_with_person,
)
from tests.helpers import as_owner
from travel.accounts.models import DeviceToken, PublicProfile
from travel.core.rls import set_context
from travel.geo.models import GeoNamesPlace
from travel.history.models import HomePeriod, PlaceHint
from travel.media import processing, store
from travel.media.models import Media
from travel.public import builder
from travel.trips import reassign
from travel.trips.models import (
    LegParticipantOverride,
    Place,
    Purpose,
    Stop,
    Tag,
    TrackContribution,
    Trip,
    TripNote,
    TripParticipant,
    TripTag,
)
from travel.vehicles.models import Vehicle, VehicleOwnership

pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])

# Generic public points (Kansas city centres) on one parallel, so distances are easy to read.
LAT = 37.6922
HOME = Point(-97.3375, LAT, srid=4326)  # Wichita
MIDWAY = Point(-96.8, LAT, srid=4326)
AWAY = Point(-96.2, LAT, srid=4326)
FAR = Point(-95.6, LAT, srid=4326)
RADIUS = 1000
# A zone is centred up to a third of the radius off the home and is that much wider, so the home
# keeps at least the radius on every side; an end is then trimmed 100 to 300 m more (D-450).
NEAREST_END = RADIUS + 100 - 10
FURTHEST_END = RADIUS + 2 * RADIUS / 3 + 300 + 10

# Where the raw history point sits: a coordinate that must never surface.
RAW_LON, RAW_LAT = -98.765432, 38.123456


def metres_between(a, b) -> float:
    """Great-circle distance in metres (spherical, good to well under 1 % here)."""
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6_371_008.8 * math.asin(math.sqrt(h))


def line(*points):
    return MultiLineString(LineString(*points, srid=4326), srid=4326)


def leg_with_route(trip, author, sequence, geom, **leg_fields):
    leg = LegFactory(trip=trip, author=author, sequence=sequence, **leg_fields)
    route = RouteFactory(leg=leg, created_by=author, geom=geom)
    leg.current_route = route
    leg.save(update_fields=["current_route"])
    return leg


def snapshot(trip_id) -> dict | None:
    """The trip's snapshot row as the owner role sees it (travel_app can't read it)."""
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT row_to_json(s)::text, ST_AsGeoJSON(s.geometry) "
            "FROM public_publictripsnapshot s WHERE trip_id = %s",
            [trip_id],
        )
        row = cursor.fetchone()
    if row is None:
        return None
    data = json.loads(row[0])
    data["geojson"] = json.loads(row[1]) if row[1] else None
    return data


def all_public_rows() -> str:
    """Every row of every snapshot table, as text."""
    with as_owner(), connection.cursor() as cursor:
        parts = []
        for table in (
            "public_publictripsnapshot",
            "public_publicmediafile",
            "public_publicprofilesnapshot",
        ):
            cursor.execute(f"SELECT coalesce(json_agg(t)::text, '') FROM {table} t")  # noqa: S608
            parts.append(cursor.fetchone()[0])
    return "\n".join(parts)


def state(trip_id):
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT dirty, radius_m, failed_at IS NOT NULL FROM public_publictripstate "
            "WHERE trip_id = %s",
            [trip_id],
        )
        return cursor.fetchone()


def queued_jobs() -> int:
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM procrastinate_jobs WHERE task_name = 'public.build_snapshots' "
            "AND status = 'todo'"
        )
        return cursor.fetchone()[0]


def lines_of(snap) -> list:
    return snap["geojson"]["coordinates"] if snap and snap["geojson"] else []


def first_point(snap):
    return lines_of(snap)[0][0]


def public_trip(owner, **fields):
    return TripFactory(owner=owner, visibility="public", public_mode="unlisted", **fields)


@pytest.fixture
def pages_on(settings):
    settings.TRAVEL_PUBLIC_SHARING = True
    settings.TRAVEL_PUBLIC_SCOPE = "all"
    return settings


# --- 1. Sentinel leak test (§6.5) ------------------------------------------------------------

# Every private field holds one of these; none may reach a snapshot row or a public response.
SENTINELS = {
    "trip_notes": "SNTL-TRIP-NOTES",
    "leg_notes": "SNTL-LEG-NOTES",
    "stop_notes": "SNTL-STOP-NOTES",
    "place_name": "SNTL-PLACE-NAME",
    "place_address": "SNTL-PLACE-ADDRESS",
    "home_address": "SNTL-HOME-ADDRESS",
    "home_label": "SNTL-HOME-LABEL",
    "purpose": "SNTL-PURPOSE",
    "tag": "SNTL-TAG",
    "vehicle": "SNTL-HIDDEN-VEHICLE",
    "flight_number": "SNTL9",
    "seat": "SNTL7Z",
    "registration": "SNTL-REG",
    "origin_label": "SNTL-ORIGIN-LABEL",
    "destination_label": "SNTL-DESTINATION-LABEL",
    "owner_private_note": "SNTL-OWNER-UNSHARED-NOTE",
    "bob_name": "SNTL-BOB-NOT-CONSENTING",
    "bob_note": "SNTL-BOB-NOTE",
    "kid_name": "SNTL-KID-NOT-CONSENTING",
    "kid_person_notes": "SNTL-PERSON-NOTES",
    "caption": "SNTL-CAPTION",
    "alice_email": "sntl-alice-email",
    "bob_email": "sntl-bob-email",
    "oidc_sub": "SNTL-OIDC-SUB",
    "device_token": "SNTL-DEVICE-NAME",
    "unpicked_photo": "SNTL-UNPICKED",
    "bob_photo": "SNTL-BOB-PHOTO",
    "raw_lon": f"{RAW_LON:.4f}",
    "raw_lat": f"{RAW_LAT:.4f}",
    "home_lon": f"{HOME.x:.4f}",
    "other_trip": "SNTL-OTHER-TRIP",
    "avatar_caption": "SNTL-AVATAR-CAPTION",
    # Nicknames are in-app only (item 47, D-500), even for someone whose name is shown.
    "carol_nickname": "SNTL-CAROL-NICKNAME",
    "alice_nickname": "SNTL-ALICE-NICKNAME",
    "kid_nickname": "SNTL-KID-NICKNAME",
}
# What the page must show (so the test isn't vacuous).
SHOWN = ("Carol Consents", "PUBLIC-OK-NOTE", "Shared description", "Sentinel Town")


@pytest.fixture
def leaky_trip(tmp_path, settings):
    """Alice's public trip with a sentinel in every private field, plus content that may be
    shown: carol agreed, bob and the kid didn't."""
    settings.BULK_DIR = tmp_path
    s = SENTINELS
    with as_owner():
        alice = user_with_person(display_name="Alice", email=f"{s['alice_email']}@example.test")
        alice.oidc_sub = s["oidc_sub"]
        alice.save(update_fields=["oidc_sub"])
        bob = user_with_person(display_name=s["bob_name"], email=f"{s['bob_email']}@example.test")
        carol = user_with_person(display_name="Carol Consents")
        for account, nickname in ((alice, s["alice_nickname"]), (carol, s["carol_nickname"])):
            account.person.nickname = nickname
            account.person.save(update_fields=["nickname"])
        kid = PersonFactory(
            created_by=alice,
            display_name=s["kid_name"],
            nickname=s["kid_nickname"],
            notes=s["kid_person_notes"],
        )
        purpose = Purpose.objects.create(owner=alice, name=s["purpose"])
        trip = public_trip(
            alice,
            title="Synthetic public trip",
            notes=s["trip_notes"],
            purpose=purpose,
            public_description="Shared description",
        )
        other = TripFactory(owner=alice, visibility="private", title=s["other_trip"])
        ParticipantFactory(trip=trip, person=bob.person, added_by=alice)
        ParticipantFactory(trip=trip, person=kid, added_by=alice)
        ParticipantFactory(trip=trip, person=carol.person, added_by=alice, public_consent=True)
        tag = Tag.objects.create(owner=alice, name=s["tag"])
        TripTag.objects.create(trip=trip, tag=tag, author=alice)
        vehicle = Vehicle.objects.create(nickname=s["vehicle"], created_by=alice, hidden=True)
        VehicleOwnership.objects.create(
            vehicle=vehicle, owner_person=alice.person, created_by=alice
        )
        leg_with_route(
            trip,
            alice,
            1,
            line(HOME, AWAY),
            notes=s["leg_notes"],
            vehicle=vehicle,
            origin_label=s["origin_label"],
            destination_label=s["destination_label"],
        )
        leg_with_route(
            trip,
            alice,
            2,
            line(AWAY, FAR),
            mode="flight",
            flight_number=s["flight_number"],
            seat=s["seat"],
            aircraft_registration=s["registration"],
        )
        # Bob's own leg: he didn't agree, so it stays out.
        leg_with_route(
            trip,
            bob,
            3,
            line(FAR, Point(-95.0, 38.5, srid=4326)),
            is_contribution=True,
            participant_scope="author",
        )
        HomePeriod.objects.create(
            person=alice.person,
            managed_by=alice,
            point=HOME,
            address=s["home_address"],
            label=s["home_label"],
        )
        town = GeoNamesPlace.objects.create(
            geonameid=990001,
            name="Sentinel Town",
            point=AWAY,
            admin1_name="Kansas",
            country_name="United States",
        )
        Stop.objects.create(
            trip=trip,
            kind="lodging",
            author=alice,
            notes=s["stop_notes"],
            arrive_utc=dt.datetime(2024, 5, 3, 2, 30, tzinfo=dt.UTC),
            tz="America/Chicago",
            place=Place.objects.create(
                owner=alice,
                name=s["place_name"],
                address=s["place_address"],
                point=AWAY,
                near_geonames_id=town.pk,
            ),
        )
        TripNote.objects.create(trip=trip, author=alice, body="PUBLIC-OK-NOTE", public_consent=True)
        TripNote.objects.create(trip=trip, author=alice, body=s["owner_private_note"])
        # Bob agreed to his note, but not to being shown on the trip: it stays out.
        TripNote.objects.create(trip=trip, author=bob, body=s["bob_note"], public_consent=True)
        TrackContribution.objects.create(
            trip=trip,
            author=bob,
            public_consent=True,
            time_range=DateTimeTZRange(
                dt.datetime(2024, 5, 1, 14, tzinfo=dt.UTC),
                dt.datetime(2024, 5, 1, 18, tzinfo=dt.UTC),
            ),
        )
        LocationPointFactory(owner=alice, geom=Point(RAW_LON, RAW_LAT, srid=4326))
        DeviceToken.objects.create(
            user=alice,
            name=s["device_token"],
            kind="owntracks",
            token_prefix="trk_x",
            token_hash="9" * 64,
        )
        # Photos: a real re-encode of a JPEG full of metadata (picked and agreed), one not
        # picked, one by bob (picked and agreed, but bob isn't shown).
        source = tmp_path / "upload.jpg"
        source.write_bytes(photo_data.jpeg())
        done = processing.process(source, 64_000_000)
        display, thumb = store.write_photo(trip.pk, uuid.uuid4().hex, done.display, done.thumb)
        picked = Media.objects.create(
            trip=trip,
            author=alice,
            display_path=display,
            thumb_path=thumb,
            width=done.width,
            height=done.height,
            caption=s["caption"],
            public_selected=True,
            public_consent=True,
        )
        Media.objects.create(
            trip=trip,
            author=alice,
            display_path=f"{trip.pk}/{s['unpicked_photo']}-display.webp",
            thumb_path=f"{trip.pk}/{s['unpicked_photo']}-thumb.webp",
            public_consent=True,
        )
        Media.objects.create(
            trip=trip,
            author=bob,
            display_path=f"{trip.pk}/{s['bob_photo']}-display.webp",
            thumb_path=f"{trip.pk}/{s['bob_photo']}-thumb.webp",
            public_selected=True,
            public_consent=True,
        )
        # The profile picture: another re-encode of a JPEG full of metadata, alice's own photo
        # on her private trip (whose title must not follow it).
        source.write_bytes(photo_data.jpeg())
        done = processing.process(source, 64_000_000)
        display, thumb = store.write_photo(other.pk, uuid.uuid4().hex, done.display, done.thumb)
        avatar = Media.objects.create(
            trip=other, author=alice, display_path=display, thumb_path=thumb,
            caption=s["avatar_caption"],
        )  # fmt: skip
        PublicProfile.objects.create(
            user=alice,
            slug="synthetic-alice",
            display_name="Synthetic Alice",
            bio="PUBLIC-BIO <b>bold</b>",
            avatar=avatar,
            enabled=True,
        )
        Trip.objects.filter(pk=trip.pk).update(public_mode="listed")
    builder.process_queue()
    with as_owner():
        trip.refresh_from_db()
    return trip, picked, avatar


def _responses(client, trip):
    bodies = []
    for path in (
        f"/t/{trip.public_slug}",
        "/u/synthetic-alice",
        f"/u/synthetic-alice/{trip.public_slug}",
        f"/t/{trip.public_slug}/map",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        bodies.append((path, response.content.decode()))
    with as_owner(), connection.cursor() as cursor:
        cursor.execute("SELECT id FROM public_publicmediafile")
        files = [row[0] for row in cursor.fetchall()]
    assert len(files) == 1
    for size in ("thumb", "display"):
        response = client.get(f"/pm/{files[0]}/{size}")
        assert response.status_code == 200
        bodies.append((size, b"".join(response.streaming_content).decode("latin-1")))
    with as_owner(), connection.cursor() as cursor:
        cursor.execute("SELECT avatar_id FROM public_publicprofilesnapshot")
        avatar_id = cursor.fetchone()[0]
    response = client.get(f"/pm/{avatar_id}/avatar")
    assert response.status_code == 200 and response["Content-Type"] == "image/webp"
    bodies.append(("avatar", b"".join(response.streaming_content).decode("latin-1")))
    return bodies


def test_no_sentinel_reaches_a_snapshot_or_a_public_page(client, pages_on, leaky_trip):
    trip, picked, avatar = leaky_trip
    rows = all_public_rows()
    pages = _responses(client, trip)
    for name, sentinel in SENTINELS.items():
        assert sentinel.lower() not in rows.lower(), f"{name} in a snapshot row"
        for path, body in pages:
            assert sentinel.lower() not in body.lower(), f"{name} in {path}"
    for path, body in pages:
        for marker in photo_data.MARKERS:
            assert marker not in body, f"{marker} (photo metadata) in {path}"
        assert picked.display_path not in body, path
        assert picked.thumb_path not in body, path
        assert avatar.thumb_path not in body and avatar.display_path not in body, path
        # Times are off (the default, Q-11): the stop's local and UTC times appear nowhere.
        if path not in ("thumb", "display", "avatar"):
            assert "21:30" not in body and "02:30" not in body, path
    trip_page = pages[0][1]
    for shown in SHOWN:
        assert shown in trip_page
    assert "2024-05-02" in trip_page  # the stop's local date, not its UTC one
    profile_page = pages[1][1]
    assert "PUBLIC-BIO &lt;b&gt;bold&lt;/b&gt;" in profile_page  # the bio, escaped
    assert "/avatar" in profile_page
    assert "arrive_time" not in rows and "depart_time" not in rows


def test_times_appear_only_when_the_owner_ticks_them(client, pages_on, leaky_trip):
    trip, _picked, _avatar = leaky_trip
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(public_show_times=True)
    builder.process_queue()
    stops = snapshot(trip.pk)["stops"]
    assert stops == [{"label": "Sentinel Town, Kansas, United States", "date": "2024-05-02",
                      "arrive_time": "21:30"}]  # fmt: skip
    assert "2024-05-02 21:30" in client.get(f"/t/{trip.public_slug}").content.decode()
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(public_show_times=False)
    builder.process_queue()
    assert "arrive_time" not in snapshot(trip.pk)["stops"][0]


def test_the_avatar_follows_its_photo(pages_on, leaky_trip):
    """The picture is withdrawn when its photo goes or stops being the user's own."""
    _trip, _picked, avatar = leaky_trip

    def avatar_row():
        with as_owner(), connection.cursor() as cursor:
            cursor.execute("SELECT avatar_id, avatar_path FROM public_publicprofilesnapshot")
            return cursor.fetchone()

    assert avatar_row()[1] == avatar.thumb_path
    with as_owner():
        carol = user_with_person(display_name="Carol")
        Media.objects.filter(pk=avatar.pk).update(author=carol)
    assert avatar_row() == (None, "")
    with as_owner():
        Media.objects.filter(pk=avatar.pk).update(author=avatar.author)
    assert avatar_row()[1] == avatar.thumb_path
    with as_owner():
        Media.objects.filter(pk=avatar.pk).delete()
    assert avatar_row() == (None, "")


def test_snapshot_columns_are_exactly_the_allowlist():
    from travel.public.models import (
        PUBLIC_MEDIA_FIELDS,
        PUBLIC_PROFILE_FIELDS,
        PUBLIC_TRIP_FIELDS,
    )

    expected = {
        "public_publictripsnapshot": set(PUBLIC_TRIP_FIELDS),
        "public_publicmediafile": set(PUBLIC_MEDIA_FIELDS),
        "public_publicprofilesnapshot": set(PUBLIC_PROFILE_FIELDS),
    }
    with as_owner(), connection.cursor() as cursor:
        for table, columns in expected.items():
            cursor.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
                [table],
            )
            assert {row[0] for row in cursor.fetchall()} == columns, table


# --- 2. Privacy zones (D-25, Q-11) -----------------------------------------------------------


@pytest.fixture
def from_home():
    """Alice drives from her home to AWAY on a public trip."""
    with as_owner():
        alice = user_with_person(display_name="Alice")
        trip = public_trip(alice)
        leg_with_route(trip, alice, 1, line(HOME, MIDWAY, AWAY))
        HomePeriod.objects.create(person=alice.person, managed_by=alice, point=HOME)
    builder.process_queue()
    return alice, trip


def test_a_route_from_home_is_cut_at_the_radius(from_home):
    _alice, trip = from_home
    snap = snapshot(trip.pk)
    start = first_point(snap)
    # At least the radius (the zone is moved and widened, D-450), then a further 100 to 300 m
    # trimmed off the end at the zone's edge (D-440).
    assert NEAREST_END <= metres_between(start, (HOME.x, HOME.y)) <= FURTHEST_END
    for part in lines_of(snap):
        for point in part:
            assert metres_between(point, (HOME.x, HOME.y)) >= NEAREST_END
    assert state(trip.pk) == (False, 1000, False)


def test_changing_the_radius_setting_rebuilds(from_home):
    _alice, trip = from_home
    with as_owner():
        assert builder.sync_settings(2500) == 1  # migrate does this with the new setting
    assert queued_jobs() >= 1
    builder.process_queue()
    start = first_point(snapshot(trip.pk))
    assert 2590 <= metres_between(start, (HOME.x, HOME.y)) <= 2500 * 5 / 3 + 310
    assert state(trip.pk) == (False, 2500, False)
    with as_owner():
        assert builder.sync_settings(2500) == 0  # unchanged: nothing to rebuild


def test_the_radius_has_a_floor():
    with as_owner(), pytest.raises(IntegrityError, match="publicsettings_radius_floor"):
        with transaction.atomic():
            builder.sync_settings(150)


def test_a_pass_by_any_participants_home_is_cut_out():
    """A home of someone else on the trip (bob, who didn't even agree to be shown), passed in
    the middle of the trip: that stretch is removed (D-25), and so is a stop inside it."""
    with as_owner():
        alice = user_with_person(display_name="Alice")
        bob = user_with_person(display_name="Bob")
        trip = public_trip(alice)
        ParticipantFactory(trip=trip, person=alice.person, added_by=alice)
        ParticipantFactory(trip=trip, person=bob.person, added_by=alice)
        leg_with_route(trip, alice, 1, line(HOME, MIDWAY, FAR))
        HomePeriod.objects.create(person=bob.person, managed_by=bob, point=MIDWAY)
        town = GeoNamesPlace.objects.create(geonameid=990002, name="Midway Town", point=MIDWAY)
        Stop.objects.create(
            trip=trip,
            kind="visit",
            author=alice,
            place=Place.objects.create(owner=alice, point=MIDWAY, near_geonames_id=town.pk),
        )
    builder.process_queue()
    snap = snapshot(trip.pk)
    assert len(lines_of(snap)) == 2  # split around bob's home
    for part in lines_of(snap):
        for point in part:
            # cut out, and both new ends trimmed back too (D-440)
            assert metres_between(point, (MIDWAY.x, MIDWAY.y)) >= NEAREST_END
    assert snap["stops"] == []


def test_a_google_home_hint_and_a_suggested_home_count_a_rejected_one_doesnt():
    with as_owner():
        alice = user_with_person(display_name="Alice")
        trip = public_trip(alice)
        leg_with_route(trip, alice, 1, line(HOME, MIDWAY, AWAY, FAR))
        PlaceHint.objects.create(owner=alice, label="HOME", place_id="h", point=MIDWAY)
        HomePeriod.objects.create(
            person=alice.person, managed_by=alice, point=AWAY, status="suggested"
        )
        HomePeriod.objects.create(
            person=alice.person, managed_by=alice, point=HOME, status="rejected"
        )
    builder.process_queue()
    snap = snapshot(trip.pk)
    assert metres_between(first_point(snap), (HOME.x, HOME.y)) < 10  # rejected: not a zone
    for part in lines_of(snap):
        for point in part:
            assert metres_between(point, (MIDWAY.x, MIDWAY.y)) >= 990
            assert metres_between(point, (AWAY.x, AWAY.y)) >= 990


def test_adding_a_home_rebuilds_the_trip(from_home):
    alice, trip = from_home
    with as_owner():
        HomePeriod.objects.create(person=alice.person, managed_by=alice, point=AWAY)
    assert state(trip.pk)[0] is True
    builder.process_queue()
    last = lines_of(snapshot(trip.pk))[-1][-1]
    assert NEAREST_END <= metres_between(last, (AWAY.x, AWAY.y)) <= FURTHEST_END


def _set_trim_key(key: bytes) -> None:
    with as_owner(), connection.cursor() as cursor:
        cursor.execute("UPDATE public_publicsettings SET trim_key = %s WHERE id = 1", [key])


def test_trimmed_ends_are_stable_and_keyed(from_home):
    """The extra trim is the same on every rebuild (comparing versions of a page teaches
    nothing) and comes from the secret key, not from anything public (D-440)."""
    _alice, trip = from_home
    start = first_point(snapshot(trip.pk))
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(title="Renamed")
    builder.process_queue()
    assert first_point(snapshot(trip.pk)) == start
    distances = []
    for key in (b"\x01" * 32, b"\x02" * 32, b"\x03" * 32):
        _set_trim_key(key)
        builder.rebuild(trip.pk)
        distances.append(round(metres_between(first_point(snapshot(trip.pk)), (HOME.x, HOME.y))))
    assert all(NEAREST_END <= d <= FURTHEST_END for d in distances)
    assert len(set(distances)) > 1  # another key, another trim


def test_a_piece_shorter_than_its_trims_is_dropped():
    """A stretch between two homes 150 m longer than both radii: trimming at least 100 m off
    each end leaves nothing, so nothing of it is published."""
    near = Point(HOME.x + 2150 / (111_320 * math.cos(math.radians(LAT))), LAT, srid=4326)
    with as_owner():
        alice = user_with_person(display_name="Alice")
        trip = public_trip(alice)
        leg_with_route(trip, alice, 1, line(HOME, near))
        HomePeriod.objects.create(person=alice.person, managed_by=alice, point=HOME)
        HomePeriod.objects.create(person=alice.person, managed_by=alice, point=near)
    builder.process_queue()
    snap = snapshot(trip.pk)
    assert snap is not None and snap["geojson"] is None and snap["legs"] == []


def test_ends_away_from_any_zone_are_not_trimmed():
    with as_owner():
        alice = user_with_person(display_name="Alice")
        trip = public_trip(alice)
        leg_with_route(trip, alice, 1, line(AWAY, FAR))
    builder.process_queue()
    part = lines_of(snapshot(trip.pk))[0]
    assert metres_between(part[0], (AWAY.x, AWAY.y)) < 1
    assert metres_between(part[-1], (FAR.x, FAR.y)) < 1


# --- 3. Consent (§6.6) -----------------------------------------------------------------------


@pytest.fixture
def shared():
    """Alice's public trip with alice (not agreeing to her name), bob (Member) and the kid (no
    account, managed by alice) on it. Bob contributed a leg, a note and a photo, each with its
    own flag set."""
    with as_owner():
        alice = user_with_person(display_name="Alice")
        bob = user_with_person(display_name="Bob")
        kid = PersonFactory(created_by=alice, display_name="Kid")
        trip = public_trip(alice)
        ParticipantFactory(trip=trip, person=alice.person, added_by=alice)
        bob_row = ParticipantFactory(trip=trip, person=bob.person, added_by=alice)
        kid_row = ParticipantFactory(trip=trip, person=kid, added_by=alice)
        leg_with_route(trip, alice, 1, line(AWAY, FAR))
        bob_leg = leg_with_route(
            trip, bob, 2, line(FAR, Point(-95.0, LAT, srid=4326)),
            is_contribution=True, participant_scope="author",
        )  # fmt: skip
        TripNote.objects.create(trip=trip, author=bob, body="Bob's words", public_consent=True)
        Media.objects.create(
            trip=trip, author=bob, display_path="x/b.webp", thumb_path="x/b-t.webp",
            public_selected=True, public_consent=True,
        )  # fmt: skip
    builder.process_queue()
    return alice, bob, kid, trip, bob_row, kid_row, bob_leg


def _media_rows(trip_id) -> int:
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM public_publicmediafile f JOIN public_publictripsnapshot s "
            "ON s.id = f.snapshot_id WHERE s.trip_id = %s",
            [trip_id],
        )
        return cursor.fetchone()[0]


def test_without_consent_a_participants_name_legs_notes_and_photos_stay_out(shared):
    *_, trip, _bob_row, _kid_row, _bob_leg = shared
    snap = snapshot(trip.pk)
    assert snap["participants"] == []
    assert [leg["mode"] for leg in snap["legs"]] == ["drive"]
    assert snap["notes"] == []
    assert _media_rows(trip.pk) == 0


def test_with_consent_they_appear_and_withdrawing_it_takes_them_out(shared):
    _alice, _bob, _kid, trip, bob_row, kid_row, _bob_leg = shared
    with as_owner():
        TripParticipant.objects.filter(pk=bob_row.pk).update(public_consent=True)
        # The kid has no account: alice, who manages the kid, decides (D-21, Q-7).
        TripParticipant.objects.filter(pk=kid_row.pk).update(public_consent=True)
    builder.process_queue()
    snap = snapshot(trip.pk)
    assert snap["participants"] == ["Bob", "Kid"]
    assert len(snap["legs"]) == 2
    assert snap["notes"] == [{"author": "Bob", "body": "Bob's words"}]
    assert _media_rows(trip.pk) == 1
    with as_owner():
        TripParticipant.objects.filter(pk=bob_row.pk).update(public_consent=False)
    assert state(trip.pk)[0] is True  # queued by the change itself
    builder.process_queue()
    snap = snapshot(trip.pk)
    assert snap["participants"] == ["Kid"]
    assert len(snap["legs"]) == 1 and snap["notes"] == [] and _media_rows(trip.pk) == 0


def test_each_note_and_photo_needs_its_own_flag_and_photos_the_owners_pick(shared):
    _alice, _bob, _kid, trip, bob_row, *_ = shared
    with as_owner():
        TripParticipant.objects.filter(pk=bob_row.pk).update(public_consent=True)
        TripNote.objects.filter(trip=trip).update(public_consent=False)
        Media.objects.filter(trip=trip).update(public_selected=False)
    builder.process_queue()
    snap = snapshot(trip.pk)
    assert snap["notes"] == [] and _media_rows(trip.pk) == 0
    with as_owner():
        Media.objects.filter(trip=trip).update(public_selected=True, public_consent=False)
    builder.process_queue()
    assert _media_rows(trip.pk) == 0


def test_the_owners_note_needs_only_its_flag_and_their_name_their_consent():
    with as_owner():
        alice = user_with_person(display_name="Alice")
        trip = public_trip(alice)
        TripNote.objects.create(trip=trip, author=alice, body="Owner words", public_consent=True)
    builder.process_queue()
    assert snapshot(trip.pk)["notes"] == [{"author": None, "body": "Owner words"}]
    with as_owner():
        ParticipantFactory(trip=trip, person=alice.person, added_by=alice, public_consent=True)
    builder.process_queue()
    snap = snapshot(trip.pk)
    assert snap["notes"] == [{"author": "Alice", "body": "Owner words"}]
    assert snap["participants"] == ["Alice"]


def test_an_owners_leg_only_non_consenting_people_were_on_stays_out(shared):
    alice, bob, _kid, trip, *_ = shared
    with as_owner():
        leg = leg_with_route(trip, alice, 5, line(FAR, AWAY))
        # Only the kid was on it (alice and bob, the other trip-level people, taken off it).
        for person in (alice.person, bob.person):
            LegParticipantOverride.objects.create(
                leg=leg, person=person, include=False, set_by=alice
            )
        # Where the kid went (alone, as far as the page is concerned), and when: out too
        # (N-4, delta review 2026-12-14).
        town = GeoNamesPlace.objects.create(geonameid=990004, name="Kid Town", point=AWAY)
        Stop.objects.create(
            trip=trip, leg=leg, kind="visit", author=alice,
            place=Place.objects.create(owner=alice, point=AWAY, near_geonames_id=town.pk),
            arrive_utc=dt.datetime(2024, 5, 4, 15, tzinfo=dt.UTC), tz="America/Chicago",
        )  # fmt: skip
    builder.process_queue()
    snap = snapshot(trip.pk)
    assert len(snap["legs"]) == 1  # the kid didn't agree
    assert snap["stops"] == []
    with as_owner():
        LegParticipantOverride.objects.filter(leg=leg, person=alice.person).delete()
    builder.process_queue()
    snap = snapshot(trip.pk)
    assert len(snap["legs"]) == 2  # the owner was on it too
    assert [stop["label"] for stop in snap["stops"]] == ["Kid Town"]


# --- 4. Rebuilt, withdrawn ---------------------------------------------------------------------


def test_an_edit_queues_a_rebuild_through_the_job_system(from_home):
    _alice, trip = from_home
    before = queued_jobs()
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(title="Renamed")
    assert state(trip.pk)[0] is True
    assert queued_jobs() == before + 1
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(title="Renamed again")
    assert queued_jobs() == before + 1  # already queued
    from travel.public.tasks import build_snapshots

    assert build_snapshots() == 1
    assert snapshot(trip.pk)["title"] == "Renamed again"


def test_a_non_public_trips_edits_queue_nothing():
    with as_owner():
        alice = user_with_person(display_name="Alice")
        trip = TripFactory(owner=alice, visibility="family")
        before = queued_jobs()
        leg_with_route(trip, alice, 1, line(HOME, AWAY))
    assert queued_jobs() == before
    assert state(trip.pk) is None


def test_sharing_off_and_delete_withdraw_at_once(from_home):
    _alice, trip = from_home
    assert snapshot(trip.pk) is not None
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(visibility="family", public_mode="")
    assert snapshot(trip.pk) is None and state(trip.pk) is None  # same transaction, no job
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(visibility="public", public_mode="unlisted")
    builder.process_queue()
    assert snapshot(trip.pk) is not None
    with as_owner():
        Trip.objects.filter(pk=trip.pk).delete()
    assert snapshot(trip.pk) is None and state(trip.pk) is None


def test_a_transferred_trip_stops_being_public(from_home):
    """D-360 + D-420: the new owner hasn't chosen to publish; the trip goes to the family with
    a new link, and the old link answers nothing."""
    _alice, trip = from_home
    old_slug = trip.public_slug
    with as_owner():
        carol = user_with_person(display_name="Carol")
        Trip.objects.filter(pk=trip.pk).update(owner=carol)
        trip.refresh_from_db()
    assert (trip.visibility, trip.public_mode) == ("family", "")
    assert trip.public_slug != old_slug and len(trip.public_slug) == 22
    assert snapshot(trip.pk) is None


def test_the_admins_direct_owner_change_resets_sharing_like_a_transfer(from_home):
    """Item 47 (D-500): the Admin's "Change owner" (here the server command's path, the same
    SQL core) withdraws the page and clears the giver's times, words, picks and link (N-2)."""
    alice, trip = from_home
    assert snapshot(trip.pk) is not None
    old_slug = trip.public_slug
    with as_owner():
        Media.objects.create(
            trip=trip, author=alice, display_path="x/a.webp", thumb_path="x/a-t.webp",
            public_selected=True, public_consent=True,
        )  # fmt: skip
        Trip.objects.filter(pk=trip.pk).update(
            public_show_times=True, public_description="Giver's words"
        )
        carol = user_with_person(display_name="Carol")
        reassign.reassign_as_operator([trip], carol)
        trip.refresh_from_db()
        picked = Media.objects.filter(trip=trip, public_selected=True).count()
    assert trip.owner_id == carol.pk
    assert (trip.visibility, trip.public_mode) == ("family", "")
    assert trip.public_show_times is False and trip.public_description == ""
    assert trip.public_slug != old_slug and picked == 0
    assert snapshot(trip.pk) is None


def test_a_merge_drops_the_other_trips_snapshot():
    with as_owner():
        alice = user_with_person(display_name="Alice")
        survivor = TripFactory(owner=alice, visibility="family")
        other = public_trip(alice)
        leg_with_route(other, alice, 1, line(AWAY, FAR))
    builder.process_queue()
    assert snapshot(other.pk) is not None
    set_context(alice.pk)
    with connection.cursor() as cursor:
        cursor.execute("SELECT app.merge_trips(%s, %s)", [survivor.pk, other.pk])
    set_context(None)
    assert snapshot(other.pk) is None
    builder.process_queue()
    assert snapshot(survivor.pk) is None  # the survivor isn't public (narrower visibility)


def test_an_inactive_owners_trips_are_withdrawn(from_home):
    alice, trip = from_home
    with as_owner():
        type(alice).objects.filter(pk=alice.pk).update(is_active=False)
    builder.process_queue()
    assert snapshot(trip.pk) is None


def test_a_failed_build_withdraws_the_page_and_the_sweep_retries(from_home):
    alice, trip = from_home
    with as_owner():
        town = GeoNamesPlace.objects.create(geonameid=990003, name="Some Town", point=AWAY)
        place = Place.objects.create(owner=alice, point=AWAY, near_geonames_id=town.pk)
        stop = Stop.objects.create(
            trip=trip, kind="visit", author=alice, place=place, tz="Not/AZone",
            arrive_utc=dt.datetime(2024, 5, 2, 12, tzinfo=dt.UTC),
        )  # fmt: skip
    builder.process_queue()
    assert snapshot(trip.pk) is None
    assert state(trip.pk) == (False, 1000, True)
    with as_owner():
        Stop.objects.filter(pk=stop.pk).update(tz="America/Chicago")
    builder.process_queue()
    assert snapshot(trip.pk) is not None  # the fix itself queued it
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "UPDATE public_publictripstate SET failed_at = now() WHERE trip_id = %s", [trip.pk]
        )
    with as_owner():
        assert builder.queue_stale() == 1  # the hourly sweep retries failed builds
    builder.process_queue()
    assert state(trip.pk) == (False, 1000, False)


def test_a_candidate_is_never_published():
    with as_owner():
        alice = user_with_person(display_name="Alice")
        trip = TripFactory(
            owner=alice, visibility="public", public_mode="unlisted", status="candidate"
        )
    builder.rebuild(trip.pk)
    assert snapshot(trip.pk) is None


def test_listed_trips_make_the_profile_unlisted_ones_dont():
    with as_owner():
        alice = user_with_person(display_name="Alice")
        listed = TripFactory(owner=alice, visibility="public", public_mode="listed", title="L")
        TripFactory(owner=alice, visibility="public", public_mode="unlisted", title="U")
        profile = PublicProfile.objects.create(
            user=alice, slug="synthetic-a", display_name="A", enabled=True
        )
    builder.process_queue()
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT trips FROM public_publicprofilesnapshot WHERE user_id = %s", [alice.pk]
        )
        trips = json.loads(cursor.fetchone()[0])
    assert [t["title"] for t in trips] == ["L"]
    assert trips[0]["slug"] == listed.public_slug
    with as_owner():
        PublicProfile.objects.filter(pk=profile.pk).update(enabled=False)
    with as_owner(), connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM public_publicprofilesnapshot")
        assert cursor.fetchone()[0] == 0  # withdrawn in the same transaction


# --- 5. Second delta review, 2026-12-14 (item 42d, D-450) --------------------------------------


def toward(origin: Point, bearing: float, metres: float) -> Point:
    """The point `metres` from `origin` on `bearing` (degrees; flat, fine for a few km)."""
    north = metres * math.cos(math.radians(bearing)) / 111_320
    east = metres * math.sin(math.radians(bearing)) / (111_320 * math.cos(math.radians(LAT)))
    return Point(origin.x + east, origin.y + north, srid=4326)


def _zone(trip_id):
    """The trip's privacy zones as the builder makes them: centroid and the home's distance
    to their edge."""
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT ST_X(c), ST_Y(c), ST_Distance(%s::geography, ST_Boundary(z)::geography) "
            "FROM (SELECT z, ST_Centroid(z) AS c FROM public.public_trip_zones(%s, %s) z) x",
            [HOME.ewkt, trip_id, RADIUS],
        )
        x, y, edge = cursor.fetchone()
    return (x, y), edge


def test_every_crossing_of_one_road_out_of_a_home_is_cut_at_the_same_place():
    """S-1: many trips (and the way out and back of one) leaving one home along three roads.
    Each road's crossing is cut at one place on every page, so many pages give one sample
    (no averaging the trim away), and no published end comes nearer the home than the radius
    plus the shortest trim."""
    roads = [toward(HOME, bearing, 20_000) for bearing in (30, 150, 270)]
    with as_owner():
        alice = user_with_person(display_name="Alice")
        HomePeriod.objects.create(person=alice.person, managed_by=alice, point=HOME)
        trips = []
        for i in range(9):
            trip = public_trip(alice, title=f"Road trip {i}")
            road = roads[i % 3]
            leg_with_route(trip, alice, 1, line(HOME, road))
            if i < 3:  # out and back on the same road
                leg_with_route(trip, alice, 2, line(road, HOME))
            trips.append((trip, i % 3))
    builder.process_queue()
    ends: dict[int, set] = {0: set(), 1: set(), 2: set()}
    for trip, road in trips:
        for part in lines_of(snapshot(trip.pk)):
            near = min(part[0], part[-1], key=lambda p: metres_between(p, (HOME.x, HOME.y)))
            ends[road].add((round(near[0], 6), round(near[1], 6)))
    for road, seen in ends.items():
        assert len(seen) == 1, f"road {road}: {len(seen)} different cuts"
        (end,) = seen
        assert NEAREST_END <= metres_between(end, (HOME.x, HOME.y)) <= FURTHEST_END


def test_the_zone_is_centred_off_the_home_by_a_keyed_amount(from_home):
    """S-1: even exact zone edges locate only a shifted centre, up to a third of the radius off
    the home (another key, another shift), and the home keeps the radius on every side. A second
    record of the same home (the Timeline's HOME hint 20 m away) shares the shift."""
    alice, trip = from_home
    with as_owner():
        PlaceHint.objects.create(
            owner=alice, label="HOME", place_id="h", point=toward(HOME, 90, 20)
        )
    offsets = []
    for key in (b"\x01" * 32, b"\x02" * 32, b"\x03" * 32, b"\x04" * 32):
        _set_trim_key(key)
        centre, edge = _zone(trip.pk)
        offsets.append(metres_between(centre, (HOME.x, HOME.y)))
        assert edge >= RADIUS - 5
    assert all(o <= RADIUS / 3 + 25 for o in offsets)
    assert max(offsets) > 30 and len({round(o) for o in offsets}) > 1


def test_a_home_without_a_map_pin_keeps_the_page_down():
    """S-2: a home entered as an address only makes no privacy zone, so a trip of its person
    isn't published (fail closed) until it has a pin; the owner's preview counts it."""
    with as_owner():
        alice = user_with_person(display_name="Alice")
        bob = user_with_person(display_name="Bob")
        trip = public_trip(alice)
        ParticipantFactory(trip=trip, person=alice.person, added_by=alice)
        ParticipantFactory(trip=trip, person=bob.person, added_by=alice)
        leg_with_route(trip, alice, 1, line(HOME, MIDWAY, AWAY))
        home = HomePeriod.objects.create(
            person=bob.person, managed_by=bob, address="SYNTHETIC 1 Main St"
        )
    builder.process_queue()
    assert snapshot(trip.pk) is None
    set_context(alice.pk)
    assert builder.preview(trip.pk)["unprotected_homes"] == 1
    assert builder.status(trip.pk)["unprotected_homes"] == 1
    set_context(None)
    with as_owner():
        HomePeriod.objects.filter(pk=home.pk).update(point=HOME)
    builder.process_queue()
    assert metres_between(first_point(snapshot(trip.pk)), (HOME.x, HOME.y)) >= NEAREST_END
    set_context(alice.pk)
    assert builder.preview(trip.pk)["unprotected_homes"] == 0
    set_context(None)


def test_a_marked_trip_left_without_a_job_is_queued_by_the_sweep(from_home):
    """S-3, the lost job: the row is dirty, but its job died (a killed worker). The hourly
    sweep queues a build whenever any row is dirty, not only rows it marked itself."""
    _alice, trip = from_home
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "UPDATE public_publictripstate SET dirty = true, queued_at = now() WHERE trip_id = %s",
            [trip.pk],
        )
        cursor.execute("DELETE FROM procrastinate_jobs WHERE task_name = 'public.build_snapshots'")
        Trip.objects.filter(pk=trip.pk).update(title="Renamed while lost")
    assert queued_jobs() == 0  # already dirty: the edit queued nothing
    with as_owner():
        builder.queue_stale()
    assert queued_jobs() == 1
    builder.process_queue()
    assert snapshot(trip.pk)["title"] == "Renamed while lost"
    assert state(trip.pk)[0] is False


@pytest.mark.django_db(transaction=True, databases=["default", "ratelimit"])
def test_a_mark_racing_a_build_leaves_a_job_behind():
    """S-3, the race: T edits a trip whose row is already dirty (so it queues nothing) and holds
    the row while the queued build runs and skips it. After T commits, the build itself has left
    a retry, and the sweep queues one too."""
    from django.db import connections

    with as_owner():
        alice = user_with_person(display_name="Alice")
        trip = public_trip(alice)
        leg_with_route(trip, alice, 1, line(AWAY, FAR))
    builder.process_queue()
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(title="First edit")  # dirty, job J queued
    other = connections.create_connection("default")
    try:
        other.set_autocommit(False)
        with other.cursor() as cursor:
            cursor.execute("RESET ROLE")
            cursor.execute("UPDATE trips_trip SET title = 'Second edit' WHERE id = %s", [trip.pk])
        # J runs meanwhile: the row is locked, so it is skipped.
        with as_owner(), connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM procrastinate_jobs WHERE task_name = 'public.build_snapshots'"
            )
        assert builder.process_queue() == 0
        other.commit()
    finally:
        other.close()
    assert state(trip.pk)[0] is True
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM procrastinate_jobs WHERE task_name = 'public.build_snapshots' "
            "AND status = 'todo' AND scheduled_at > now()"
        )
        assert cursor.fetchone()[0] == 1  # the skipped row's retry, a minute later
    with as_owner():
        builder.queue_stale()
    assert queued_jobs() >= 2
    builder.process_queue()
    assert snapshot(trip.pk)["title"] == "Second edit"


def test_public_photo_addresses_are_keyed_not_derived_from_the_photo_id(shared):
    """N-1: the address of a public photo is an HMAC with the builder's key, so trying photo
    ids against it teaches nothing."""
    _alice, _bob, _kid, trip, bob_row, *_ = shared
    with as_owner():
        TripParticipant.objects.filter(pk=bob_row.pk).update(public_consent=True)
    builder.process_queue()
    with as_owner():
        (media_id,) = Media.objects.filter(trip=trip).values_list("pk", flat=True)
        slug = Trip.objects.get(pk=trip.pk).public_slug
    with as_owner(), connection.cursor() as cursor:
        cursor.execute("SELECT id FROM public_publicmediafile")
        (file_id,) = [row[0] for row in cursor.fetchall()]
        cursor.execute("SELECT md5(%s)::uuid", [f"{slug}:pm:{media_id}"])
        assert file_id != cursor.fetchone()[0]
    _set_trim_key(b"\x05" * 32)
    builder.rebuild(trip.pk)
    with as_owner(), connection.cursor() as cursor:
        cursor.execute("SELECT id FROM public_publicmediafile")
        assert cursor.fetchone()[0] != file_id  # it follows the key


def test_a_transfer_resets_the_givers_sharing_choices(from_home):
    """N-2: a trip the giver shared with times, a description and picked photos, then turned
    off: the recipient gets none of it, and the giver's old link is gone."""
    alice, trip = from_home
    with as_owner():
        Media.objects.create(
            trip=trip, author=alice, display_path="x/a.webp", thumb_path="x/a-t.webp",
            public_selected=True, public_consent=True,
        )  # fmt: skip
        Trip.objects.filter(pk=trip.pk).update(
            public_show_times=True, public_description="Giver's words"
        )
        Trip.objects.filter(pk=trip.pk).update(visibility="family", public_mode="")
        old_slug = Trip.objects.get(pk=trip.pk).public_slug
        carol = user_with_person(display_name="Carol")
        Trip.objects.filter(pk=trip.pk).update(owner=carol)
        trip.refresh_from_db()
        picked = Media.objects.filter(trip=trip, public_selected=True).count()
    assert trip.public_show_times is False and trip.public_description == ""
    assert trip.public_slug != old_slug and len(trip.public_slug) == 22
    assert picked == 0


def test_turning_sharing_on_again_or_unlisting_gives_a_new_link(from_home):
    """N-5: a link once given out doesn't come back to life, and a trip taken off the profile
    doesn't keep the address the profile listed."""
    _alice, trip = from_home
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(public_mode="listed")
        listed = Trip.objects.get(pk=trip.pk).public_slug
        Trip.objects.filter(pk=trip.pk).update(public_mode="unlisted")
        unlisted = Trip.objects.get(pk=trip.pk).public_slug
        Trip.objects.filter(pk=trip.pk).update(visibility="family", public_mode="")
        assert Trip.objects.get(pk=trip.pk).public_slug == unlisted  # off keeps it (unused)
        Trip.objects.filter(pk=trip.pk).update(visibility="public", public_mode="unlisted")
        again = Trip.objects.get(pk=trip.pk).public_slug
    assert len({listed, unlisted, again}) == 3
