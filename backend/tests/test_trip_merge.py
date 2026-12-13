"""Merging and joining trips: integrity (work-order item 34, T35, D-320).

1. Every foreign key PostgreSQL knows that points at a trip, a leg or a stop is accounted for in
   `travel.trips.merge` (a new table fails here until the merge handles it), and after a merge
   no row anywhere still points at the deleted trip.
2. A merge moves everything in place: leg ids and every route version (never recomputed, rule
   5), stops, people (consent: the narrower), notes, photos (their files still served from the
   survivor's folder, the old folder gone after commit), tags, tracks, review flags, the
   owner's spreadsheet links, detection evidence, uploads, map matches and flight links; the
   survivor takes the narrower visibility and wider dates; one audit row lists the ids.
3. A join turns the joiner's trip into their contributions on someone else's trip: legs keep
   their routes and become the joiner's own legs, with only people already on that trip;
   stops stay behind, people aren't added, the sheet link is cleared.
4. A stale preview is refused (409) and nothing changes.
"""

import datetime as dt
import json

import pytest
from django.contrib.gis.geos import Point
from django.db import connection
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.utils import timezone

from tests.factories import (
    LegFactory,
    ParticipantFactory,
    RouteFactory,
    TripFactory,
    user_with_person,
)
from tests.helpers import as_owner
from tests.permissions.test_trips_api import API, call, login
from travel.accounts.models import AuditLog, Role
from travel.core.devcopy import foreign_keys
from travel.flights.models import FlightLink, FlightRecord
from travel.history.models import ImportBatch
from travel.media import store
from travel.media.models import Media, PhotoUpload
from travel.trips import merge
from travel.trips.models import (
    Leg,
    LegParticipantOverride,
    MapMatch,
    Place,
    RejectedCandidate,
    ReviewFlag,
    Stop,
    Tag,
    TrackContribution,
    Trip,
    TripDetection,
    TripNote,
    TripParticipant,
    TripSheetLink,
    TripSheetRecord,
    TripTag,
)

pytestmark = pytest.mark.django_db

DAY = dt.date(2024, 5, 1)


@pytest.fixture(autouse=True)
def bulk(settings, tmp_path):
    settings.BULK_DIR = tmp_path
    return tmp_path


def _at(day: int, hour: int) -> dt.datetime:
    return dt.datetime(2024, 5, day, hour, tzinfo=dt.UTC)


def _photo(trip, author, name: str, **extra) -> Media:
    display, thumb = store.write_photo(trip.pk, name, f"{name}-d".encode(), f"{name}-t".encode())
    return Media.objects.create(
        trip=trip, author=author, display_path=display, thumb_path=thumb, **extra
    )


def _route_rows(leg_ids) -> list[tuple]:
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, leg_id, version, kind, ST_AsBinary(geom), length_m, created_by_id "
            "FROM trips_route WHERE leg_id = ANY(%s) ORDER BY id",
            [list(leg_ids)],
        )
        return cursor.fetchall()


@pytest.fixture
def world():
    """Alice's two trips of one journey (S made first, O later), with something of every kind
    on O; Bob and Carol are on O, Bob and Alice on S."""
    with as_owner():
        w = type("World", (), {})()
        w.alice = user_with_person(display_name="Alice")
        w.bob = user_with_person(display_name="Bob")
        w.carol = user_with_person(display_name="Carol")
        w.dan = user_with_person(display_name="Dan")
        w.admin = user_with_person(role=Role.ADMIN, display_name="Admin")
        s = TripFactory(
            owner=w.alice, title="Synthetic coast", visibility="family", notes="Survivor notes",
            start_date=DAY, end_date=DAY + dt.timedelta(days=3),
        )  # fmt: skip
        o = TripFactory(
            owner=w.alice, title="Synthetic coast again", visibility="participants",
            notes="Other notes", start_date=DAY + dt.timedelta(days=1),
            end_date=DAY + dt.timedelta(days=5), source="sheet_import",
        )  # fmt: skip
        w.s, w.o = s, o
        ParticipantFactory(trip=s, person=w.alice.person, public_consent=True)
        ParticipantFactory(trip=s, person=w.bob.person, public_consent=True)
        ParticipantFactory(trip=o, person=w.bob.person, public_consent=False)
        ParticipantFactory(trip=o, person=w.carol.person, public_consent=True)

        w.s_leg = LegFactory(trip=s, sequence=1, start_utc=_at(1, 9), end_utc=_at(1, 12))
        RouteFactory(leg=w.s_leg, version=1)
        place = Place.objects.create(owner=w.alice, name="Synthetic Harbor", point=Point(-97, 38))
        w.o_stop = Stop.objects.create(trip=o, place=place, kind="lodging", author=w.alice)
        w.o_leg = LegFactory(
            trip=o, sequence=1, start_utc=_at(2, 9), end_utc=_at(2, 12), origin_stop=w.o_stop
        )
        w.o_leg2 = LegFactory(trip=o, sequence=2, start_utc=_at(1, 6), end_utc=_at(1, 8))
        w.bob_leg = LegFactory(
            trip=o, sequence=3, author=w.bob, is_contribution=True, participant_scope="author",
            start_utc=_at(3, 9), end_utc=_at(3, 10),
        )  # fmt: skip
        for version in (1, 2):
            route = RouteFactory(leg=w.o_leg, version=version)
        Leg.objects.filter(pk=w.o_leg.pk).update(current_route=route)
        RouteFactory(leg=w.bob_leg, version=1, created_by=w.bob)
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO trips_routesimplified (route_id, zoom, geom) "
                "SELECT id, 8, geom FROM trips_route WHERE leg_id = %s",
                [w.o_leg.pk],
            )
        LegParticipantOverride.objects.create(
            leg=w.o_leg, person=w.dan.person, include=True, set_by=w.alice
        )
        w.match = MapMatch.objects.create(
            leg=w.o_leg, owner=w.alice, trigger="manual", status="failed", reason="no_match"
        )
        record = FlightRecord.objects.create(
            owner=w.alice, row_key="m" * 64, content_hash="n" * 64, row_number=2,
            status=FlightRecord.Status.UNMATCHED, from_code="QQQ", to_code="QQR",
        )  # fmt: skip
        w.flight_link = FlightLink.objects.create(
            owner=w.alice, record=record, leg=w.o_leg, how="created"
        )
        w.s_photo = _photo(s, w.alice, "s-photo")
        w.bob_photo = _photo(o, w.bob, "bob-photo", leg=w.o_leg, stop=w.o_stop)
        Trip.objects.filter(pk=o.pk).update(cover_media=w.bob_photo)
        w.bob_note = TripNote.objects.create(trip=o, author=w.bob, body="Bob's note")
        w.bob_track = TrackContribution.objects.create(
            trip=o, author=w.bob, time_range=DateTimeTZRange(_at(2, 1), _at(2, 3))
        )
        alice_tag = Tag.objects.create(owner=w.alice, name="coast")
        bob_tag = Tag.objects.create(owner=w.bob, name="bob-coast")
        TripTag.objects.create(trip=s, tag=alice_tag, author=w.alice)
        w.dup_tag = TripTag.objects.create(trip=o, tag=alice_tag, author=w.alice)
        w.bob_triptag = TripTag.objects.create(trip=o, tag=bob_tag, author=w.bob)
        w.flag = ReviewFlag.objects.create(trip=o, reason="source_changed")
        Trip.objects.filter(pk=o.pk).update(needs_review=True)
        batch = ImportBatch.objects.create(owner=w.alice, kind="trip_sheet", status="done")
        w.record = TripSheetRecord.objects.create(
            owner=w.alice, import_batch=batch, tab_name="Coast", position=2, key="coast",
            content={}, content_hash="c" * 64, trip=o,
        )  # fmt: skip
        w.link = TripSheetLink.objects.create(
            owner=w.alice, key="coast", trip=o, last_record=w.record
        )
        TripDetection.objects.create(
            trip=o, owner=w.alice, kind="overnight", fingerprint="f" * 64,
            time_range=DateTimeTZRange(_at(2, 0), _at(5, 0)), content_hash="h", source_hash="x",
            algorithm="trips-v2",
        )  # fmt: skip
        w.upload = PhotoUpload.objects.create(owner=w.bob, trip=o, total_size=100, chunk_size=100)
        for t in (s, o):
            t.refresh_from_db()
    return w


# --- 1. The catalog ------------------------------------------------------------------------------


def _references(parent: str) -> set[str]:
    with as_owner():
        return {f"{fk.table}.{fk.column}" for fk in foreign_keys() if fk.parent == parent}


def test_every_reference_to_a_trip_leg_or_stop_is_accounted_for():
    assert _references("trips_trip") == set(merge.TRIP_REFERENCES)
    assert _references("trips_leg") == set(merge.LEG_REFERENCES)
    assert _references("trips_stop") == set(merge.STOP_REFERENCES)


def test_trip_ids_held_without_a_foreign_key_are_known():
    """Integer columns that hold a trip id without a foreign key (a model field named so, or a
    generic object id) are listed with what a merge does to them."""
    from django.apps import apps

    found = set()
    for model in apps.get_models():
        for field in model._meta.concrete_fields:
            if field.is_relation:
                continue
            if field.column == "trip_id" or field.column == "object_id":
                found.add(f"{model._meta.db_table}.{field.column}")
    assert found == set(merge.UNLINKED_TRIP_IDS)


# --- 2. Merge ------------------------------------------------------------------------------------


def _preview(client, survivor, other):
    response = call(
        client, "GET", f"{API}/trips/merge/preview?survivor_id={survivor.pk}&other_id={other.pk}"
    )
    assert response.status_code == 200, response.content
    return response.json()


def _merge(client, survivor, other, seen):
    return call(
        client,
        "POST",
        f"{API}/trips/merge",
        {"survivor_id": survivor.pk, "other_id": other.pk, "seen": seen},
    )


def test_the_preview_says_what_will_move(client, world):
    w = world
    login(client, w.alice)
    body = _preview(client, w.s, w.o)
    assert (body["kind"], body["allowed"], body["refusal"], body["can_swap"]) == (
        "merge", True, None, True,
    )  # fmt: skip
    assert [leg["id"] for leg in body["legs"]] == [w.o_leg.pk, w.o_leg2.pk, w.bob_leg.pk]
    assert [leg["route_versions"] for leg in body["legs"]] == [2, 0, 1]
    assert [leg["becomes"] for leg in body["legs"]] == ["core", "core", "contribution"]
    assert body["result"] == {
        "title": "Synthetic coast",
        "start_date": "2024-05-01",
        "end_date": "2024-05-06",
        "visibility": "participants",
    }
    assert (body["stops_moved"], body["notes"], body["photos"], body["tracks"]) == (1, 1, 1, 1)
    assert body["trip_notes"] == "appended"
    assert [t["name"] for t in body["tags"]] == ["bob-coast"]
    assert body["tags_already_there"] == 1
    assert [p["display_name"] for p in body["people_added"]] == ["Carol"]
    assert (body["review_flags"], body["sheet_links"]) == (1, 1)
    assert body["frozen_authors"] == []
    # Family -> participants: the survivor is now seen only by its people (Alice, Bob, Carol,
    # Dan through his leg); the admin no longer sees the survivor's content.
    gains = {u["display_name"] for u in body["audience"]["other_gains"]}
    loses = {u["display_name"] for u in body["audience"]["survivor_loses"]}
    assert gains == set() and loses == {"Admin"}


def test_merge_moves_everything_in_place(client, world, django_capture_on_commit_callbacks, bulk):
    w = world
    o_legs = [w.o_leg.pk, w.o_leg2.pk, w.bob_leg.pk]
    routes_before = _route_rows(o_legs)
    old_folder = bulk / "media" / str(w.o.pk)
    assert old_folder.is_dir()
    login(client, w.alice)
    seen = _preview(client, w.s, w.o)["seen"]
    with django_capture_on_commit_callbacks(execute=True):
        response = _merge(client, w.s, w.o, seen)
    assert response.status_code == 200, response.content
    assert response.json()["moved"] == {
        "legs": 3, "stops": 1, "notes": 1, "photos": 1, "tracks": 1, "tags": 1,
        "participants": 1, "review_flags": 1, "photo_uploads": 1,
    }  # fmt: skip

    with as_owner():
        assert not Trip.objects.filter(pk=w.o.pk).exists()
        # Nothing anywhere points at the deleted trip.
        with connection.cursor() as cursor:
            for ref in sorted(merge.TRIP_REFERENCES):
                table, column = ref.split(".")
                cursor.execute(
                    f'SELECT count(*) FROM "{table}" WHERE "{column}" = %s',  # noqa: S608
                    [w.o.pk],
                )
                assert cursor.fetchone()[0] == 0, ref
        s = Trip.objects.get(pk=w.s.pk)
        # Legs keep their ids and every route version; time order across both trips.
        order = Leg.objects.filter(trip=s).order_by("sequence").values_list("pk", flat=True)
        assert list(order) == [w.o_leg2.pk, w.s_leg.pk, w.o_leg.pk, w.bob_leg.pk]
        assert _route_rows(o_legs) == routes_before
        assert Leg.objects.get(pk=w.o_leg.pk).current_route.version == 2
        assert Leg.objects.get(pk=w.bob_leg.pk).is_contribution
        assert LegParticipantOverride.objects.filter(leg=w.o_leg, person=w.dan.person).exists()
        assert MapMatch.objects.get(pk=w.match.pk).leg_id == w.o_leg.pk
        assert FlightLink.objects.get(pk=w.flight_link.pk).leg_id == w.o_leg.pk
        assert Stop.objects.get(pk=w.o_stop.pk).trip_id == s.pk
        # People: Carol joins with her consent; Bob keeps the narrower one.
        consent = dict(
            TripParticipant.objects.filter(trip=s).values_list("person_id", "public_consent")
        )
        assert consent == {w.alice.person_id: True, w.bob.person_id: False, w.carol.person_id: True}
        # Contributions keep their authors.
        assert TripNote.objects.get(pk=w.bob_note.pk).trip_id == s.pk
        assert TripNote.objects.get(pk=w.bob_note.pk).author_id == w.bob.pk
        assert TrackContribution.objects.get(pk=w.bob_track.pk).trip_id == s.pk
        assert TripTag.objects.get(pk=w.bob_triptag.pk).trip_id == s.pk
        assert not TripTag.objects.filter(pk=w.dup_tag.pk).exists()
        photo = Media.objects.get(pk=w.bob_photo.pk)
        assert (photo.trip_id, photo.author_id, photo.leg_id, photo.stop_id) == (
            s.pk, w.bob.pk, w.o_leg.pk, w.o_stop.pk,
        )  # fmt: skip
        assert photo.display_path.startswith(f"{s.pk}/")
        # Flags, sheet links, detection and uploads follow.
        assert ReviewFlag.objects.get(pk=w.flag.pk).trip_id == s.pk
        assert TripSheetLink.objects.get(pk=w.link.pk).trip_id == s.pk
        assert TripSheetRecord.objects.get(pk=w.record.pk).trip_id == s.pk
        assert TripDetection.objects.get(trip=s).fingerprint == "f" * 64
        assert PhotoUpload.objects.get(pk=w.upload.pk).trip_id == s.pk
        # The survivor's own fields.
        assert (s.title, s.start_date, s.end_date) == (
            "Synthetic coast",
            DAY,
            DAY + dt.timedelta(days=5),
        )
        assert (s.visibility, s.cover_media_id, s.needs_review, s.source) == (
            "participants", w.bob_photo.pk, True, "merged",
        )  # fmt: skip
        assert s.notes == "Survivor notes\n\nOther notes"
        assert s.edited_in_app_at is not None
        (entry,) = AuditLog.objects.filter(action="trip_merge")
        assert entry.actor_id == w.alice.pk and entry.object_id == str(s.pk)
        assert sorted(entry.details["legs"]) == sorted(o_legs)
        assert entry.details["photos"] == [w.bob_photo.pk]
        assert entry.details["participants_added"] == [w.carol.person_id]
        assert entry.details["consent_withdrawn"] == [w.bob.person_id]
        assert entry.details["other_trip"]["title"] == "Synthetic coast again"
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT task_name, args FROM procrastinate_jobs "
                "WHERE task_name = 'stats.refresh_territories'"
            )
            ((task, args),) = cursor.fetchall()
            args = json.loads(args) if isinstance(args, str) else args
            assert (task, args) == ("stats.refresh_territories", {"owner_id": w.alice.pk})

    # Photo files: served from the survivor's folder; the other trip's folder is gone.
    assert not old_folder.exists()
    login(client, w.bob)
    served = client.get(f"{API}/media/{w.bob_photo.pk}/display")
    assert served.status_code == 200
    assert b"".join(served.streaming_content) == b"bob-photo-d"


def test_a_stale_preview_is_refused(client, world):
    w = world
    login(client, w.alice)
    seen = _preview(client, w.s, w.o)["seen"]
    with as_owner():
        TripNote.objects.create(trip=w.o, author=w.alice, body="Added after the preview")
    response = _merge(client, w.s, w.o, seen)
    assert response.status_code == 409
    with as_owner():
        assert Trip.objects.filter(pk=w.o.pk).exists()
        assert not AuditLog.objects.filter(action="trip_merge").exists()


def test_the_survivor_keeps_its_detection_and_the_others_is_remembered(client, world):
    w = world
    with as_owner():
        TripDetection.objects.create(
            trip=w.s, owner=w.alice, kind="overnight", fingerprint="e" * 64,
            time_range=DateTimeTZRange(_at(1, 0), _at(2, 0)), content_hash="h",
            source_hash="x", algorithm="trips-v2",
        )  # fmt: skip
    login(client, w.alice)
    assert _merge(client, w.s, w.o, _preview(client, w.s, w.o)["seen"]).status_code == 200
    with as_owner():
        assert TripDetection.objects.get(trip=w.s).fingerprint == "e" * 64
        assert RejectedCandidate.objects.filter(owner=w.alice, fingerprint="f" * 64).exists()


def test_a_pending_transfer_refuses_the_merge(client, world):
    import uuid

    from travel.trips.models import TransferOffer

    w = world
    with as_owner():
        TransferOffer.objects.create(
            from_user=w.alice,
            to_user=w.bob,
            kind="trip",
            object_id=w.o.pk,
            batch=uuid.uuid4(),
            expires_at=timezone.now() + dt.timedelta(days=1),
        )
    login(client, w.alice)
    response = _merge(client, w.s, w.o, _preview(client, w.s, w.o)["seen"])
    assert response.status_code == 409
    assert "transfer" in response.json()["detail"]


# --- 3. Join -------------------------------------------------------------------------------------


@pytest.fixture
def joined(world):
    """Bob's own trip of the same journey (made after Alice's S, on which he is a participant),
    with his leg (Carol on it too), a stop, a photo at that stop, a note, his trip's notes and
    a spreadsheet link."""
    w = world
    with as_owner():
        b = TripFactory(
            owner=w.bob, title="Bob's coast", visibility="participants", notes="Bob's trip notes",
            start_date=DAY, end_date=DAY + dt.timedelta(days=2),
        )  # fmt: skip
        ParticipantFactory(trip=b, person=w.bob.person)
        ParticipantFactory(trip=b, person=w.carol.person)
        place = Place.objects.create(owner=w.bob, name="Synthetic Pier", point=Point(-97, 38))
        w.b_stop = Stop.objects.create(trip=b, place=place, kind="visit", author=w.bob)
        w.b_leg = LegFactory(
            trip=b, sequence=1, author=w.bob, start_utc=_at(1, 9), end_utc=_at(1, 12),
            origin_stop=w.b_stop,
        )  # fmt: skip
        RouteFactory(leg=w.b_leg, version=1, created_by=w.bob)
        w.b_photo = _photo(b, w.bob, "b-photo", leg=w.b_leg, stop=w.b_stop)
        w.b_note = TripNote.objects.create(trip=b, author=w.bob, body="Bob's own note")
        batch = ImportBatch.objects.create(owner=w.bob, kind="trip_sheet", status="done")
        record = TripSheetRecord.objects.create(
            owner=w.bob, import_batch=batch, tab_name="Coast", position=2, key="bob-coast",
            content={}, content_hash="d" * 64, trip=b,
        )  # fmt: skip
        w.b_link = TripSheetLink.objects.create(
            owner=w.bob, key="bob-coast", trip=b, last_record=record
        )
        b.refresh_from_db()
        w.b = b
    return w


def _join(client, survivor, other, seen):
    return call(
        client,
        "POST",
        f"{API}/trips/{survivor.pk}/join",
        {"from_trip_id": other.pk, "seen": seen},
    )


def test_joining_makes_the_trip_the_joiners_contributions(
    client, joined, django_capture_on_commit_callbacks, bulk
):
    w = joined
    routes_before = _route_rows([w.b_leg.pk])
    login(client, w.bob)
    body = _preview(client, w.s, w.b)
    assert (body["kind"], body["allowed"]) == ("join", True)
    assert [s["name"] for s in body["stops_left_behind"]] == ["Synthetic Pier"]
    assert [p["display_name"] for p in body["people_not_carried"]] == ["Carol"]
    assert body["leg_people_dropped"][0]["leg_id"] == w.b_leg.pk
    assert body["trip_notes"] == "note"
    assert body["result"]["visibility"] == "family"
    with django_capture_on_commit_callbacks(execute=True):
        response = _join(client, w.s, w.b, body["seen"])
    assert response.status_code == 200, response.content
    with as_owner():
        assert not Trip.objects.filter(pk=w.b.pk).exists()
        leg = Leg.objects.get(pk=w.b_leg.pk)
        assert (leg.trip_id, leg.is_contribution, leg.author_id, leg.participant_scope) == (
            w.s.pk, True, w.bob.pk, "author",
        )  # fmt: skip
        assert (leg.origin_stop_id, leg.origin_label) == (None, "Synthetic Pier")
        assert leg.sequence == 2  # after Alice's leg
        assert _route_rows([w.b_leg.pk]) == routes_before
        # Carol isn't on Alice's trip, so she isn't put on Bob's leg there; Bob is (his leg).
        assert not LegParticipantOverride.objects.filter(leg=leg).exists()
        assert not TripParticipant.objects.filter(trip=w.s, person=w.carol.person).exists()
        assert not Stop.objects.filter(pk=w.b_stop.pk).exists()
        photo = Media.objects.get(pk=w.b_photo.pk)
        assert (photo.trip_id, photo.leg_id, photo.stop_id) == (w.s.pk, w.b_leg.pk, None)
        assert TripNote.objects.get(pk=w.b_note.pk).trip_id == w.s.pk
        trip_note = TripNote.objects.get(trip=w.s, body="Bob's trip notes")
        assert (trip_note.author_id, trip_note.public_consent) == (w.bob.pk, False)
        assert TripSheetLink.objects.get(pk=w.b_link.pk).trip_id is None
        s = Trip.objects.get(pk=w.s.pk)
        assert (s.visibility, s.owner_id, s.start_date) == ("family", w.alice.pk, DAY)
        (entry,) = AuditLog.objects.filter(action="trip_join")
        assert entry.actor_id == w.bob.pk
        assert entry.details["stops_left_behind"] == [w.b_stop.pk]
        assert entry.details["participants_not_carried"] == [w.carol.person_id]
    served = client.get(f"{API}/media/{w.b_photo.pk}/display")
    assert served.status_code == 200
    assert b"".join(served.streaming_content) == b"b-photo-d"


def test_joining_keeps_people_already_on_the_trip(client, joined):
    """Alice is on Bob's leg in his trip and on her own trip: she stays on the joined leg."""
    w = joined
    with as_owner():
        LegParticipantOverride.objects.create(
            leg=w.b_leg, person=w.alice.person, include=True, set_by=w.bob
        )
    login(client, w.bob)
    assert _join(client, w.s, w.b, _preview(client, w.s, w.b)["seen"]).status_code == 200
    with as_owner():
        people = dict(
            LegParticipantOverride.objects.filter(leg=w.b_leg).values_list("person_id", "include")
        )
    assert people == {w.alice.person_id: True}


def test_joining_into_a_public_trip_is_refused(client, joined):
    w = joined
    with as_owner():
        Trip.objects.filter(pk=w.s.pk).update(visibility="public", public_mode="unlisted")
    login(client, w.bob)
    body = _preview(client, w.s, w.b)
    assert body["allowed"] is False and "public" in body["refusal"]
    assert _join(client, w.s, w.b, body["seen"]).status_code == 403
