"""Applying a trip sheet's version to a flagged trip (item 43g, D-280) for every actor of the
synthetic family, at the API and as travel_app: only the trip's owner, whose sheet it is, looks
at or applies it. The Admin may edit alice's family trip but can't read her sheet (raw history,
own only), so the flag is hidden from them (404) like every other actor; Viewers 403."""

import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from tests.helpers import as_owner
from travel.core.rls import set_context
from travel.trips.models import ReviewFlag, Trip, TripSheetLink, TripSheetRecord

pytestmark = pytest.mark.django_db

ACTORS = ("admin", "alice", "bob", "carol", "victor", "ivan", "anon")
API = "/api/v1"


@pytest.fixture
def sheet_flag(scenario):
    """A newer sheet of alice's family trip that retitles it, held by a flag (rule 7)."""
    f = scenario
    with as_owner():
        fam = f.trips["family"]
        record = TripSheetRecord.objects.create(
            owner=f.alice,
            import_batch=f.alice_sheet_batch,
            tab_name="Synthetic v2",
            position=3,
            key="synthetic",
            content={
                "trip": {"title": "Retitled by the sheet", "default_title": "Synthetic"},
                "stops": [],
                "legs": [],
                "unknown_people": [],
            },
            content_hash="d" * 64,
            outcome="review",
            trip=fam,
            committed_at=timezone.now(),
        )
        flag = ReviewFlag.objects.create(
            trip=fam,
            reason="source_changed",
            details={
                "source": "trip_sheet",
                "import_batch_id": f.alice_sheet_batch.pk,
                "record_id": record.pk,
                "content_hash": record.content_hash,
                "diff": {},
            },
        )
        Trip.objects.filter(pk=fam.pk).update(needs_review=True, edited_in_app_at=timezone.now())
        fam.refresh_from_db()
    return fam, record, flag


@pytest.mark.parametrize("actor", ACTORS)
def test_apply_sheet_version(client, scenario, sheet_flag, actor):
    fam, record, flag = sheet_flag
    old_title = fam.title
    if actor != "anon":
        with as_owner():
            client.force_login(getattr(scenario, actor))
    looked = client.get(f"{API}/review/flags/{flag.pk}/sheet")
    body = {"seen": fam.updated_at.isoformat(), "trip_fields": ["title"]}
    applied = client.post(
        f"{API}/review/flags/{flag.pk}/apply-sheet", body, content_type="application/json"
    )
    with as_owner():
        fam.refresh_from_db()
        flag.refresh_from_db()
        link = TripSheetLink.objects.get(pk=scenario.alice_sheet_link.pk)
    if actor == "alice":
        assert looked.status_code == 200, looked.content
        assert looked.json()["diff"]["trip"] == [
            {"field": "title", "old": old_title, "new": "Retitled by the sheet"}
        ]
        assert applied.status_code == 200, applied.content
        assert fam.title == "Retitled by the sheet" and flag.resolved_at is not None
        assert link.applied_hash == record.content_hash
        return
    if actor in ("ivan", "anon"):
        assert looked.status_code == applied.status_code == 401
    elif actor == "victor":
        assert looked.status_code == applied.status_code == 403
    else:
        # The Admin may edit the trip, bob and carol see it; the sheet is alice's alone.
        assert looked.status_code == applied.status_code == 404
    assert fam.title != "Retitled by the sheet" and flag.resolved_at is None
    assert link.applied_hash == "c" * 64


@pytest.mark.parametrize("actor", ("admin", "bob"))
def test_sql_level_others_cannot_read_or_move_the_sheet(scenario, sheet_flag, actor):
    """As travel_app with the actor's context: alice's parsed tab and link are invisible and
    unchangeable, and an audit row can't be written in her name."""
    _, record, _ = sheet_flag
    set_context(getattr(scenario, actor).pk)
    assert not TripSheetRecord.objects.filter(pk=record.pk).exists()
    assert (
        TripSheetLink.objects.filter(pk=scenario.alice_sheet_link.pk).update(applied_hash="e" * 64)
        == 0
    )
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO accounts_auditlog (actor_id, action, object_type, object_id, at, details)"
            " VALUES (%s, 'trip_sheet_apply', 'trips.trip', '1', now(), '{}'::jsonb)",
            [scenario.alice.pk],
        )
