"""Map-matched route versions (work-order item 24, routing.md §13.3, D-270): the worker's
version insertion (the old version untouched), the fail-soft paths, the confirm hook, the
nightly backfill, and that statistics follow the new current version. A fake trace_route
stands in for Valhalla; points are synthetic, on a straight eastward line in Kansas."""

import datetime as dt
import json

import pytest
from django.contrib.gis.geos import LineString, MultiLineString
from django.db import connection
from django.utils import timezone

from tests.factories import LegFactory, LocationPointFactory, TripFactory, user_with_person
from tests.helpers import as_owner
from tests.test_map_matching import FakeTrace
from travel.core import jobs
from travel.core.rls import rls_context
from travel.routing import providers
from travel.stats import territories
from travel.stats.distances import person_legs
from travel.trips import candidates, map_matching, transfers
from travel.trips.models import Leg, MapMatch, Route, Trip

pytestmark = pytest.mark.django_db

START = timezone.now().replace(microsecond=0) - dt.timedelta(days=3)
LON0, LAT = -98.0, 38.5
STEP = 0.0004  # ~35 m


@pytest.fixture(autouse=True)
def provenance(monkeypatch):
    monkeypatch.setattr(
        providers,
        "valhalla_provenance",
        lambda: providers.Provenance("valhalla", "3.9.1", dt.date(2026, 11, 1)),
    )


@pytest.fixture
def owner():
    with as_owner():
        return user_with_person(display_name="Synthetic driver")


def drive(
    owner,
    *,
    n=60,
    status=Trip.Status.CONFIRMED,
    lon0=LON0,
    mode="drive",
    points=True,
    line_by=None,
):
    """A trip with one leg on detection's GPS line (version 1), and the owner's points.
    `line_by`: who made the GPS line (default the owner)."""
    with as_owner():
        trip = TripFactory(owner=owner, status=status, source=Trip.Source.DETECTED)
        leg = LegFactory(
            trip=trip,
            author=owner,
            mode=mode,
            start_utc=START,
            end_utc=START + dt.timedelta(seconds=10 * (n - 1)),
        )
        coords = [(lon0 + i * STEP, LAT) for i in range(n)]
        geom = MultiLineString(LineString(coords, srid=4326), srid=4326)
        gps = Route.objects.create(
            leg=leg,
            version=1,
            geom=geom,
            kind=Route.Kind.GPS,
            engine="history",
            produced_at=timezone.now(),
            created_by=line_by or owner,
            length_m=STEP * 87_000 * (n - 1),
        )
        Leg.objects.filter(pk=leg.pk).update(current_route=gps, distance_m=gps.length_m)
        if points:
            for i, (lon, lat) in enumerate(coords):
                LocationPointFactory(
                    owner=owner,
                    ts=START + dt.timedelta(seconds=10 * i),
                    geom=f"SRID=4326;POINT({lon} {lat})",
                    accuracy_m=12.0,
                )
        leg.refresh_from_db()
        return trip, leg, gps


def fake_trace(**kw):
    """FakeTrace keyed on time offsets from START instead of the unit tests' T0."""
    fake = FakeTrace(**kw)
    base = int(START.timestamp())

    def trace(shape, **opts):
        return fake([(x, y, 1_700_000_000 + (t - base)) for x, y, t in shape], **opts)

    trace.calls = fake.calls
    return trace


def queue(owner, leg, trigger=MapMatch.Trigger.MANUAL):
    with rls_context(owner.pk):
        return map_matching.request(
            owner, Leg.objects.select_related("trip").get(pk=leg.pk), trigger
        )


def attempt_of(owner, pk):
    with rls_context(owner.pk):
        return MapMatch.objects.get(pk=pk)


def queued_jobs():
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT args, lock FROM procrastinate_jobs WHERE task_name = 'trips.map_match_leg' "
            "ORDER BY id"
        )
        return [(json.loads(a) if isinstance(a, str) else a, lock) for a, lock in cursor.fetchall()]


def test_a_match_inserts_a_new_version_and_leaves_the_gps_version_untouched(owner):
    _trip, leg, gps = drive(owner)
    with as_owner():
        before = Route.objects.values().get(pk=gps.pk)
    attempt = queue(owner, leg)
    assert queued_jobs() == [({"attempt_id": attempt.pk, "owner_id": owner.pk}, "map-matching")]
    result = map_matching.run(
        attempt.pk, owner.pk, trace=fake_trace(breaks={29}, unmatchable={30, 31})
    )
    assert result["status"] == "matched"
    with as_owner():
        assert Route.objects.values().get(pk=gps.pk) == before  # frozen (rule 5)
        new = Route.objects.get(leg=leg, version=2)
        leg.refresh_from_db()
    assert new.kind == Route.Kind.MAP_MATCHED and new.engine == "valhalla"
    assert leg.current_route_id == new.pk and leg.distance_m == pytest.approx(new.length_m)
    assert new.source_time_range.lower == leg.start_utc
    assert new.source_time_range.upper == leg.end_utc
    assert new.created_by_id == owner.pk and new.attribution.startswith("Route: Valhalla")
    [source] = new.sources
    assert source["source"] == "history" and source["points"] == 60
    [gap] = source["gaps"]
    assert (gap["after_point"], gap["before_point"], gap["reason"]) == (
        29,
        33,
        "no_match",
    )  # 32 skipped by the 1, 2, 4 … steps
    with as_owner():
        assert Route.objects.filter(leg=leg).count() == 2
        assert new.simplified.count() == 4
    done = attempt_of(owner, attempt.pk)
    assert done.status == "matched" and done.route_id == new.pk and done.stats["gaps"] == 1
    assert done.finished_at is not None


def test_an_automatic_match_is_not_an_edit_of_the_trip(owner):
    trip, leg, _ = drive(owner)
    attempt = queue(owner, leg, MapMatch.Trigger.BACKFILL)
    map_matching.run(attempt.pk, owner.pk, trace=fake_trace())
    with as_owner():
        assert Trip.objects.get(pk=trip.pk).edited_in_app_at == trip.edited_in_app_at


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        ("outside", "outside_coverage"),
        ("no_points", "no_points"),
        ("unavailable", "unavailable"),
        ("no_match", "no_match"),
    ],
)
def test_failures_leave_the_gps_version_and_record_why(owner, setup, reason):
    lon0 = -105.0 if setup == "outside" else LON0  # Colorado: outside the Kansas coverage
    _trip, leg, gps = drive(owner, lon0=lon0, points=setup != "no_points")
    attempt = queue(owner, leg)
    trace = fake_trace(
        fail=setup == "unavailable", unmatchable=set(range(60)) if setup == "no_match" else ()
    )
    assert map_matching.run(attempt.pk, owner.pk, trace=trace)["reason"] == reason
    if setup == "outside":
        assert trace.calls == []  # no request at all, to any provider
    with as_owner():
        leg.refresh_from_db()
        assert leg.current_route_id == gps.pk and Route.objects.filter(leg=leg).count() == 1
    done = attempt_of(owner, attempt.pk)
    assert (done.status, done.reason) == ("failed", reason)


def test_a_route_changed_meanwhile_supersedes_the_match(owner):
    _trip, leg, gps = drive(owner)
    attempt = queue(owner, leg)
    with as_owner():
        edited = Route.objects.create(
            leg=leg,
            version=2,
            geom=gps.geom,
            kind=Route.Kind.HAND_EDITED,
            produced_at=timezone.now(),
            created_by=owner,
            length_m=1.0,
        )
        Leg.objects.filter(pk=leg.pk).update(current_route=edited)
    assert map_matching.run(attempt.pk, owner.pk, trace=fake_trace())["reason"] == "superseded"
    with as_owner():
        assert Leg.objects.get(pk=leg.pk).current_route_id == edited.pk


def test_one_queued_match_per_leg(owner):
    _, leg, _ = drive(owner)
    queue(owner, leg)
    with pytest.raises(map_matching.AlreadyQueued):
        queue(owner, leg)


def test_confirming_a_candidate_queues_its_gps_drive_legs(owner):
    trip, leg, _ = drive(owner, status=Trip.Status.CANDIDATE)
    with as_owner():
        walk = LegFactory(trip=trip, author=owner, mode="walk")
        Route.objects.create(
            leg=walk,
            version=1,
            geom=MultiLineString(LineString((LON0, LAT), (LON0 + 0.01, LAT), srid=4326), srid=4326),
            kind=Route.Kind.GPS,
            produced_at=timezone.now(),
            created_by=owner,
            length_m=1.0,
        )
    with rls_context(owner.pk):
        candidates.confirm(Trip.objects.get(pk=trip.pk))
    [(args, _)] = queued_jobs()
    assert attempt_of(owner, args["attempt_id"]).leg_id == leg.pk
    assert attempt_of(owner, args["attempt_id"]).trigger == "confirm"


def test_the_backfill_is_bounded_and_skips_failed_legs_until_coverage_changes(owner, settings):
    for i in range(3):
        drive(owner, points=i == 0)  # one set of points: the others fail with no_points
    drive(owner, status=Trip.Status.CANDIDATE, points=False)  # not confirmed: left alone
    with rls_context(owner.pk):
        assert map_matching.backfill(owner.pk, limit=2) == 2
        assert map_matching.backfill(owner.pk, limit=2) == 1  # the two queued ones are skipped
    for args, _ in queued_jobs():
        map_matching.run(args["attempt_id"], owner.pk, trace=fake_trace(unmatchable=set(range(60))))
    with rls_context(owner.pk):
        assert map_matching.backfill(owner.pk) == 0  # failed (no match, no points): not retried
    settings.VALHALLA_COVERAGE = "north-america"
    with rls_context(owner.pk):
        assert map_matching.backfill(owner.pk) == 3


def test_the_backfill_job_is_registered_at_a_free_minute():
    job = jobs.REGISTRY["map_matching"]
    assert job.scheduled and job.body == "travel.trips.map_matching.backfill"
    others = {j.cron for j in jobs.REGISTRY.values() if j.name != "map_matching"}
    assert job.cron not in others


def test_stats_follow_the_new_current_version(owner):
    trip, leg, _gps = drive(owner)
    with as_owner():
        trip.participants.create(person=owner.person, added_by=owner)
    with rls_context(owner.pk):
        before_print = territories.fingerprint(
            territories.load([trip.pk])[trip.pk], {}, territories.build_marker()
        )
    attempt = queue(owner, leg)
    # A detour north and back makes the matched line measurably longer than the GPS line.
    map_matching.run(attempt.pk, owner.pk, trace=fake_trace())
    with rls_context(owner.pk):
        after_print = territories.fingerprint(
            territories.load([trip.pk])[trip.pk], {}, territories.build_marker()
        )
        [facts] = person_legs(owner, owner.person)
        new = Route.objects.get(leg=leg, version=2)
    assert before_print != after_print  # the territory refresh sees the trip as stale
    assert facts.distance_m == pytest.approx(new.length_m)


# --- A trip whose GPS line came from someone else's history (delta review D-1) --------------


def transferred_drive(giver, recipient):
    """`giver`'s confirmed trip with a GPS drive leg made from the giver's history, transferred
    to `recipient` (who has points of their own in the leg's time)."""
    trip, leg, gps = drive(giver)
    with as_owner():
        for i in range(60):
            LocationPointFactory(
                owner=recipient,
                ts=START + dt.timedelta(seconds=10 * i),
                geom=f"SRID=4326;POINT({LON0 + i * STEP} {LAT + 0.01})",
                accuracy_m=12.0,
            )
    with rls_context(giver.pk):
        _batch, [offer] = transfers.offer(
            giver, transfers.OfferRequest(to_user=recipient.pk, trips=[trip.pk], vehicles=[])
        )
    with rls_context(recipient.pk):
        transfers.accept(recipient, [offer.pk])
    with as_owner():
        assert Trip.objects.get(pk=trip.pk).owner_id == recipient.pk
        leg.refresh_from_db()
    assert leg.current_route_id == gps.pk and gps.created_by_id == giver.pk
    return trip, leg, gps


def test_the_recipients_backfill_leaves_a_received_gps_line_alone(owner):
    with as_owner():
        recipient = user_with_person(display_name="Synthetic recipient")
    _trip, leg, _gps = transferred_drive(owner, recipient)
    with as_owner():
        connection.cursor().execute(
            "DELETE FROM procrastinate_jobs WHERE task_name = 'trips.map_match_leg'"
        )
    with rls_context(recipient.pk):
        assert map_matching.backfill(recipient.pk) == 0
    assert queued_jobs() == []
    # "Match to roads" stays the recipient's explicit way to use their own history.
    attempt = queue(recipient, leg)
    assert attempt.trigger == MapMatch.Trigger.MANUAL


def test_confirming_queues_only_legs_whose_gps_line_is_the_owners(owner):
    with as_owner():
        other = user_with_person(display_name="Synthetic other")
    trip, _leg, _gps = drive(owner, status=Trip.Status.CANDIDATE, line_by=other)
    with rls_context(owner.pk):
        assert map_matching.queue_after_confirm(Trip.objects.get(pk=trip.pk)) == 0
    assert queued_jobs() == []
