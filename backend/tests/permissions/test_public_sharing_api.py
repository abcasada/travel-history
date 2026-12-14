"""Public sharing (work-order item 38, D-420; permissions.md §6.3, §6.5, §6.6) for every actor
of the synthetic family (tests/permissions/conftest.py), through the API and as `travel_app`
(rule 3), and what the two database roles may touch:

1. `PUT /trips/{id}/sharing` (with item 39's `show_times`), `GET …/sharing/preview`,
   `PUT …/sharing/photos` and `GET/PUT /public-profile` (with item 39's bio, avatar and
   indexing opt-in) per actor.
2. In SQL: only the trip's owner makes it public or changes its mode (`app.public_guard_trip`);
   `app.public_preview`/`app.public_status` refuse anyone but core editors;
   `app.set_public_photos` the owner only; a participant row inserted with consent needs the
   participant's managing user; only the trip's owner picks a photo; only the owner turns
   times on (`app.public_guard_trip_times`); a profile's avatar is its own user's photo
   (`app.public_guard_profile_avatar`).
3. `travel_app` can read or write no `public_*` table (only the builder's SQL does);
   `travel_public` reads the three snapshot tables and nothing else.
"""

import pytest
from django.db import DatabaseError, connection, transaction

from tests.helpers import as_owner
from tests.permissions.test_matrix import updates
from tests.permissions.test_trips_api import API, as_actor, call
from travel.core.rls import set_context
from travel.media.models import Media
from travel.public import builder
from travel.trips.models import Trip, TripParticipant

pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])

ACTORS = ("admin", "alice", "bob", "carol", "victor", "ivan", "anon")


def pin_homes():
    """The family's homes are addresses only; sharing needs every home pinned (S-2, D-450)."""
    from django.contrib.gis.geos import Point

    from travel.history.models import HomePeriod

    with as_owner():
        HomePeriod.objects.filter(point__isnull=True).update(point=Point(-97.3, 37.7, srid=4326))


def sharing_path(f, suffix=""):
    return f"{API}/trips/{f.trips['family'].pk}/sharing{suffix}"


def _trip_state(pk):
    with as_owner():
        return Trip.objects.filter(pk=pk).values_list("visibility", "public_mode").get()


# --- 1. API per actor ----------------------------------------------------------------------------

# Columns: admin, alice, bob, carol, victor (viewer), ivan (inactive), anonymous. Alice's family
# trip: the Admin and bob, victor see it (403), carol too (family), ivan and anon are signed out.
API_CASES = {
    "share": ("PUT", "", {"mode": "unlisted"}, (403, 200, 403, 403, 403, 401, 401)),
    "preview": ("GET", "/preview", None, (200, 200, 403, 403, 403, 401, 401)),
    "photos": ("PUT", "/photos", "bob_photo", (403, 200, 403, 403, 403, 401, 401)),
    "times": ("PUT", "", {"show_times": True}, (403, 200, 403, 403, 403, 401, 401)),
}


@pytest.mark.parametrize("case", sorted(API_CASES))
@pytest.mark.parametrize("actor", ACTORS)
def test_sharing_endpoints_per_actor(client, scenario, settings, case, actor):
    settings.TRAVEL_PUBLIC_SHARING = True
    f = scenario
    method, suffix, body, expected = API_CASES[case]
    pin_homes()
    if body == "bob_photo":
        body = {"media_ids": [f.bob_photo.pk]}
    response = call(as_actor(client, f, actor), method, sharing_path(f, suffix), body)
    assert response.status_code == expected[ACTORS.index(actor)], response.content[:300]
    if case == "share":
        shared = _trip_state(f.trips["family"].pk) == ("public", "unlisted")
        assert shared is (response.status_code == 200)
    if case == "times":
        with as_owner():
            shown = Trip.objects.get(pk=f.trips["family"].pk).public_show_times
        assert shown is (response.status_code == 200)
        if shown:
            assert response.json()["show_times"] is True


def test_a_trip_the_caller_cant_see_answers_404(client, scenario, settings):
    settings.TRAVEL_PUBLIC_SHARING = True
    f = scenario
    as_actor(client, f, "carol")
    path = f"{API}/trips/{f.trips['private'].pk}/sharing"
    assert call(client, "PUT", path, {"mode": "unlisted"}).status_code == 404
    assert call(client, "GET", f"{path}/preview").status_code == 404


def test_owner_turns_sharing_on_changes_it_and_turns_it_off(client, scenario, settings):
    settings.TRAVEL_PUBLIC_SHARING = True
    f = scenario
    pin_homes()
    trip = f.trips["family"]
    as_actor(client, f, "alice")
    body = call(client, "PUT", sharing_path(f), {"mode": "unlisted", "description": "Hi"}).json()
    with as_owner():
        trip.refresh_from_db()
    assert body["mode"] == "unlisted" and body["path"] == f"/t/{trip.public_slug}"
    assert body["description"] == "Hi" and body["can_change"] is True
    assert body["published_at"] is not None and body["pending"] is False  # built at once
    old = trip.public_slug
    body = call(client, "PUT", sharing_path(f), {"new_link": True}).json()
    with as_owner():
        trip.refresh_from_db()
    assert trip.public_slug != old and body["path"] == f"/t/{trip.public_slug}"
    with as_owner(), connection.cursor() as cursor:
        cursor.execute("SELECT slug FROM public_publictripsnapshot WHERE trip_id = %s", [trip.pk])
        assert cursor.fetchone()[0] == trip.public_slug  # the old link no longer works
    body = call(client, "PUT", sharing_path(f), {"mode": "off"}).json()
    assert body["mode"] == "off" and body["path"] is None and body["published_at"] is None
    assert _trip_state(trip.pk) == ("family", "")


def test_the_detail_shows_sharing_to_core_editors_only(client, scenario):
    f = scenario
    for actor, shown in (("alice", True), ("admin", True), ("bob", False), ("carol", False)):
        body = call(as_actor(client, f, actor), "GET", f"{API}/trips/{f.trips['family'].pk}")
        sharing = body.json()["sharing"]
        assert (sharing is not None) is shown, actor
        if actor == "admin":
            assert sharing["can_change"] is False


def test_sharing_off_on_the_server_refuses_turning_it_on(client, scenario, settings):
    settings.TRAVEL_PUBLIC_SHARING = False
    f = scenario
    as_actor(client, f, "alice")
    response = call(client, "PUT", sharing_path(f), {"mode": "listed"})
    assert response.status_code == 409
    assert _trip_state(f.trips["family"].pk) == ("family", "")
    # Turning a public trip's sharing off still works.
    path = f"{API}/trips/{f.trips['public'].pk}/sharing"
    assert call(client, "PUT", path, {"mode": "off"}).status_code == 200


def test_a_candidate_cant_be_shared_or_previewed(client, scenario, settings):
    settings.TRAVEL_PUBLIC_SHARING = True
    f = scenario
    with as_owner():
        Trip.objects.filter(pk=f.trips["family"].pk).update(status="candidate")
    as_actor(client, f, "alice")
    assert call(client, "PUT", sharing_path(f), {"mode": "unlisted"}).status_code == 403
    assert call(client, "GET", sharing_path(f, "/preview")).status_code == 409


def test_the_preview_is_what_the_builder_would_publish(client, scenario):
    f = scenario
    body = call(as_actor(client, f, "alice"), "GET", sharing_path(f, "/preview")).json()
    assert body["mode"] is None  # not shared yet
    assert body["participants"] == []  # nobody on it agreed
    assert body["notes"] == [] and body["media"] == []
    assert body["legs_total"] == 2 and body["notes_total"] == 2 and body["photos_total"] == 1
    assert body["radius_m"] == 1000


def test_picking_photos_needs_a_photo_of_that_trip(client, scenario):
    f = scenario
    as_actor(client, f, "alice")
    other = {"media_ids": [f.alice_private_photo.pk]}
    assert call(client, "PUT", sharing_path(f, "/photos"), other).status_code == 422
    picked = call(client, "PUT", sharing_path(f, "/photos"), {"media_ids": [f.bob_photo.pk]})
    assert picked.json() == {"selected": 1}
    with as_owner():
        assert Media.objects.get(pk=f.bob_photo.pk).public_selected is True
    assert call(client, "PUT", sharing_path(f, "/photos"), {"media_ids": []}).json() == {
        "selected": 0
    }


PROFILE = {"enabled": True, "slug": "synthetic-person", "display_name": "Synthetic"}


@pytest.mark.parametrize(
    ("actor", "status"),
    [("admin", 200), ("alice", 200), ("bob", 200), ("victor", 200), ("ivan", 401), ("anon", 401)],
)
def test_own_public_profile_per_actor(client, scenario, settings, actor, status):
    settings.TRAVEL_PUBLIC_SHARING = True
    as_actor(client, scenario, actor)
    response = call(client, "PUT", f"{API}/public-profile", PROFILE)
    assert response.status_code == status
    if status == 200:
        assert response.json()["path"] == "/u/synthetic-person"
        assert call(client, "GET", f"{API}/public-profile").json()["enabled"] is True


def test_profile_addresses_are_checked_and_unique(client, scenario, settings):
    settings.TRAVEL_PUBLIC_SHARING = True
    f = scenario
    as_actor(client, f, "alice")
    for slug in ("ab", "Has Space", "-dash", "admin"):
        response = call(client, "PUT", f"{API}/public-profile", {**PROFILE, "slug": slug})
        assert response.status_code == 422, slug
    assert call(client, "PUT", f"{API}/public-profile", PROFILE).status_code == 200
    as_actor(client, f, "bob")
    assert call(client, "PUT", f"{API}/public-profile", PROFILE).status_code == 409


def _own_photo(user, trip, thumb="x/own-thumb.webp"):
    with as_owner():
        return Media.objects.create(
            trip=trip, author=user, display_path="x/own.webp", thumb_path=thumb
        )


@pytest.mark.parametrize(
    ("actor", "status"),
    [("admin", 200), ("alice", 200), ("bob", 200), ("victor", 200), ("ivan", 401), ("anon", 401)],
)
def test_profile_bio_avatar_and_indexing_per_actor(client, scenario, settings, actor, status):
    """Every active account edits its own profile's bio, picture and indexing, Viewers too
    (§6.3 "Public profile": own); the picture must be one of their own photos."""
    settings.TRAVEL_PUBLIC_SHARING = True
    f = scenario
    user = getattr(f, actor, None)
    own = _own_photo(user, f.trips["family"]) if user is not None else None
    as_actor(client, f, actor)
    body = {
        **PROFILE,
        "bio": "A few words",
        "avatar_media_id": own.pk if own else None,
        "allow_indexing": True,
    }
    response = call(client, "PUT", f"{API}/public-profile", body)
    assert response.status_code == status, response.content[:300]
    if status != 200:
        return
    out = response.json()
    assert out["bio"] == "A few words" and out["avatar_media_id"] == own.pk
    assert out["allow_indexing"] is True and out["indexing_allowed_at"] is not None
    # Someone else's photo (bob's on the family trip) is never one's picture.
    others = f.alice_private_photo if actor == "bob" else f.bob_photo
    refused = call(client, "PUT", f"{API}/public-profile", {**body, "avatar_media_id": others.pk})
    assert refused.status_code == 422
    off = call(client, "PUT", f"{API}/public-profile", {**body, "allow_indexing": False}).json()
    assert off["allow_indexing"] is False and off["indexing_allowed_at"] is None


def test_an_unprocessed_or_unseen_photo_is_no_picture(client, scenario, settings):
    settings.TRAVEL_PUBLIC_SHARING = True
    f = scenario
    as_actor(client, f, "alice")
    unprocessed = _own_photo(f.alice, f.trips["family"], thumb="")
    for media_id in (unprocessed.pk, 987654321):
        body = {**PROFILE, "avatar_media_id": media_id}
        assert call(client, "PUT", f"{API}/public-profile", body).status_code == 422
    too_long = {**PROFILE, "bio": "x" * 1001}
    assert call(client, "PUT", f"{API}/public-profile", too_long).status_code == 422


def test_indexing_allowed_at_records_when_it_was_turned_on(client, scenario, settings):
    settings.TRAVEL_PUBLIC_SHARING = True
    as_actor(client, scenario, "alice")
    first = call(client, "PUT", f"{API}/public-profile", {**PROFILE, "allow_indexing": True})
    again = call(client, "PUT", f"{API}/public-profile", {**PROFILE, "allow_indexing": True})
    assert first.json()["indexing_allowed_at"] == again.json()["indexing_allowed_at"]


# --- 2. The same rules in SQL, as travel_app -----------------------------------------------------


@pytest.mark.parametrize(
    ("actor", "allowed"),
    [("admin", False), ("alice", True), ("bob", False), ("carol", False), ("victor", False)],
)
def test_only_the_owner_makes_a_trip_public_in_sql(scenario, actor, allowed):
    f = scenario
    set_context(getattr(f, actor).pk)
    trip = f.trips["family"]
    assert updates(Trip, trip.pk, visibility="public", public_mode="unlisted") is allowed
    # Changing an already public trip's mode is the owner's too.
    assert updates(Trip, f.trips["public"].pk, public_mode="listed") is allowed
    # Anyone who may edit it may stop sharing it (narrowing is a core edit).
    narrows = updates(Trip, f.trips["public"].pk, visibility="family", public_mode="")
    assert narrows is (actor in ("admin", "alice"))


def _sql(sql, params) -> bool:
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(sql, params)
                return cursor.fetchone()[0] is not None
    except DatabaseError:
        return False


@pytest.mark.parametrize(
    ("actor", "preview", "photos"),
    [
        ("admin", True, False),
        ("alice", True, True),
        ("bob", False, False),
        ("carol", False, False),
        ("victor", False, False),
        ("ivan", False, False),
    ],
)
def test_preview_status_and_photo_functions_check_the_caller(scenario, actor, preview, photos):
    f = scenario
    pk = f.trips["family"].pk
    set_context(getattr(f, actor).pk)
    assert _sql("SELECT app.public_preview(%s)", [pk]) is preview
    assert _sql("SELECT app.public_status(%s)", [pk]) is preview
    assert _sql("SELECT app.set_public_photos(%s, %s::bigint[])", [pk, [f.bob_photo.pk]]) is photos


def test_consent_on_insert_is_the_participants_own(scenario):
    """Core editors add people (with consent off); only the managing user sets it, also when
    the row is created (core 0002 guards updates; public 0002 inserts)."""
    f = scenario
    trip = f.trips["private"]

    def add(actor, person) -> bool:
        set_context(actor.pk)
        try:
            with transaction.atomic():
                TripParticipant.objects.create(
                    trip=trip, person=person, added_by=actor, public_consent=True
                )
            return True
        except DatabaseError:
            return False

    assert add(f.alice, f.carol.person) is False  # carol decides for herself
    assert add(f.alice, f.alices_private_person) is True  # alice manages this person


@pytest.mark.parametrize(("actor", "allowed"), [("alice", True), ("bob", False)])
def test_only_the_trips_owner_picks_a_photo(scenario, actor, allowed):
    """Bob may change his own photo (its consent), but picking it for the public page is
    alice's: the trip is hers."""
    f = scenario
    set_context(getattr(f, actor).pk)
    if actor == "alice":
        # Alice can't update bob's row under RLS; she picks through the function.
        picks = "SELECT app.set_public_photos(%s, %s::bigint[])"
        assert _sql(picks, [f.trips["family"].pk, [f.bob_photo.pk]])
    else:
        assert updates(Media, f.bob_photo.pk, public_selected=True) is allowed
        assert updates(Media, f.bob_photo.pk, public_consent=True) is True


@pytest.mark.parametrize(
    ("actor", "allowed"),
    [("admin", False), ("alice", True), ("bob", False), ("carol", False), ("victor", False)],
)
def test_only_the_owner_turns_times_on_in_sql(scenario, actor, allowed):
    """Q-11: dates only unless the trip's owner ticks times; anyone who may edit the trip may
    turn them off again (narrowing)."""
    f = scenario
    set_context(getattr(f, actor).pk)
    trip = f.trips["public"]
    assert updates(Trip, trip.pk, public_show_times=True) is allowed
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(public_show_times=True)
    set_context(getattr(f, actor).pk)
    assert updates(Trip, trip.pk, public_show_times=False) is (actor in ("admin", "alice"))


@pytest.mark.parametrize("actor", ["alice", "bob", "victor"])
def test_a_profile_takes_only_its_own_users_photo_in_sql(scenario, actor):
    from travel.accounts.models import PublicProfile

    f = scenario
    user = getattr(f, actor)
    own = _own_photo(user, f.trips["family"])
    others = _own_photo(f.carol, f.trips["family"])
    set_context(user.pk)
    profile = PublicProfile.objects.create(user=user, slug=f"synthetic-{actor}", display_name="S")
    assert updates(PublicProfile, profile.pk, avatar_id=own.pk) is True
    assert updates(PublicProfile, profile.pk, avatar_id=others.pk) is False
    # Another user's profile row isn't even visible (own-only RLS).
    set_context(f.carol.pk)
    assert updates(PublicProfile, profile.pk, avatar_id=others.pk) is False


# --- 3. What each database role may touch ---------------------------------------------------------


def _public_tables():
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
            "AND tablename LIKE 'public\\_%%'"
        )
        return sorted(row[0] for row in cursor.fetchall())


def test_travel_app_can_neither_read_nor_write_any_public_table(scenario):
    tables = _public_tables()
    assert "public_publictripsnapshot" in tables and "public_publictripstate" in tables
    with as_owner(), connection.cursor() as cursor:
        for table in tables:
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                cursor.execute(
                    "SELECT has_table_privilege('travel_app', %s, %s)", [table, privilege]
                )
                assert cursor.fetchone()[0] is False, (table, privilege)
    set_context(scenario.alice.pk)
    with pytest.raises(DatabaseError, match="permission denied"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO public_publictripsnapshot (trip_id, slug, mode, title, description, "
                "start_date, end_date, date_precision, legs, stops, participants, notes, "
                "attribution, generated_at) VALUES (1, 'x', 'unlisted', 't', '', now(), now(), "
                "'day', '[]', '[]', '[]', '[]', '[]', now())"
            )


def test_builder_helpers_are_not_callable_by_travel_app():
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n "
            "ON n.oid = p.pronamespace WHERE n.nspname = 'public' AND p.proname LIKE 'public\\_%%'"
        )
        helpers = [row[0] for row in cursor.fetchall()]
        assert "public_trip_content(bigint,boolean)" in helpers
        for signature in helpers:
            for role in ("travel_app", "travel_public"):
                cursor.execute(
                    "SELECT has_function_privilege(%s, %s, 'EXECUTE')", [role, signature]
                )
                assert cursor.fetchone()[0] is False, (role, signature)


def test_travel_public_reads_the_snapshot_tables_and_nothing_else():
    readable = {
        "public_publictripsnapshot",
        "public_publicmediafile",
        "public_publicprofilesnapshot",
    }
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast') "
            "AND c.relkind IN ('r', 'v', 'm', 'p', 'f') "
            "AND has_table_privilege('travel_public', c.oid, 'SELECT')"
        )
        selectable = {row[0] for row in cursor.fetchall()}
        assert selectable - {"spatial_ref_sys", "geography_columns", "geometry_columns"} == readable
        for privilege in ("INSERT", "UPDATE", "DELETE"):
            cursor.execute(
                "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind = 'r' "
                "AND has_table_privilege('travel_public', c.oid, %s)",
                [privilege],
            )
            assert cursor.fetchone()[0] == 0, privilege
        cursor.execute("SELECT has_schema_privilege('travel_public', 'app', 'USAGE')")
        assert cursor.fetchone()[0] is False


def test_as_travel_public_a_private_table_is_refused(scenario):
    with pytest.raises(DatabaseError, match="permission denied"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE travel_public")
            cursor.execute("SELECT title FROM trips_trip")
    builder.rebuild(scenario.trips["public"].pk)  # the role switch didn't outlive the savepoint


# --- 4. Second delta review, 2026-12-14 (item 42d, D-450) ---------------------------------------


def _demote_alice(f):
    from travel.accounts.models import Role

    with as_owner():
        type(f.alice).objects.filter(pk=f.alice.pk).update(role=Role.VIEWER)
    f.alice.role = Role.VIEWER


@pytest.mark.parametrize(
    ("actor", "status"),
    [("admin", 403), ("alice", 200), ("bob", 403), ("carol", 403), ("victor", 403)],
)
def test_an_owner_demoted_to_viewer_still_takes_their_page_down(client, scenario, actor, status):
    """N-3: withdrawing one's own page never depends on role. Alice, now a Viewer, turns her
    public trip off (only that: no other change); nobody else may through this path (the Admin
    narrows it as a core edit, on the edit page)."""
    f = scenario
    _demote_alice(f)
    path = f"{API}/trips/{f.trips['public'].pk}/sharing"
    response = call(as_actor(client, f, actor), "PUT", path, {"mode": "off"})
    assert response.status_code == status, response.content[:300]
    assert (_trip_state(f.trips["public"].pk)[0] == "family") is (status == 200)
    if actor == "alice":
        body = response.json()
        assert body["mode"] == "off" and body["can_change"] is False


def test_a_viewer_owner_sees_the_section_and_can_only_withdraw(client, scenario):
    f = scenario
    _demote_alice(f)
    as_actor(client, f, "alice")
    trip = f.trips["public"]
    sharing = call(client, "GET", f"{API}/trips/{trip.pk}").json()["sharing"]
    assert sharing["mode"] == "unlisted"
    assert sharing["can_change"] is False and sharing["can_withdraw"] is True
    path = f"{API}/trips/{trip.pk}/sharing"
    for body in ({"mode": "listed"}, {"description": "x"}, {"mode": "off", "new_link": True}):
        assert call(client, "PUT", path, body).status_code == 403, body
    assert _trip_state(trip.pk) == ("public", "unlisted")


@pytest.mark.parametrize(
    ("actor", "allowed"),
    [("admin", False), ("alice", True), ("bob", False), ("carol", False), ("victor", False)],
)
def test_only_the_owner_withdraws_through_the_unshare_function(scenario, actor, allowed):
    """N-3 in SQL: `app.public_unshare` takes the page down for the trip's owner whatever their
    role (alice is a Viewer here), and for nobody else."""
    f = scenario
    _demote_alice(f)
    set_context(getattr(f, actor).pk)
    pk = f.trips["public"].pk
    assert _sql("SELECT app.public_unshare(%s) OR NULL", [pk]) is allowed
    set_context(None)
    assert (_trip_state(pk)[0] == "family") is allowed


@pytest.mark.parametrize(
    ("actor", "allowed"),
    [("admin", False), ("alice", True), ("bob", False), ("carol", False), ("victor", False)],
)
def test_only_the_owner_changes_the_public_description_and_link_in_sql(scenario, actor, allowed):
    """N-6: the words on the public page and its address are the owner's (an Admin or Member),
    in SQL as in the API; the Admin's core-edit RLS doesn't reach them."""
    f = scenario
    set_context(getattr(f, actor).pk)
    for vis in ("public", "family"):
        pk = f.trips[vis].pk
        assert updates(Trip, pk, public_description="Someone's words") is allowed, vis
        assert updates(Trip, pk, public_slug="A" * 22) is allowed, vis


def test_turning_sharing_on_again_and_unlisting_give_a_new_link(client, scenario, settings):
    """N-5, through the API: off → on and listed → unlisted each make a new address."""
    settings.TRAVEL_PUBLIC_SHARING = True
    f = scenario
    pin_homes()
    as_actor(client, f, "alice")
    paths = []
    for mode in ("listed", "unlisted", "off", "unlisted"):
        body = call(client, "PUT", sharing_path(f), {"mode": mode}).json()
        paths.append(body["path"])
    listed, unlisted, off, again = paths
    assert off is None
    assert len({listed, unlisted, again}) == 3


def test_a_participants_home_without_a_pin_refuses_sharing(client, scenario, settings):
    """S-2: bob's home is an address only, so it protects nothing: the preview and the sharing
    state count it, and turning sharing on is refused until it has a pin."""
    from travel.history.models import HomePeriod

    settings.TRAVEL_PUBLIC_SHARING = True
    f = scenario
    pin_homes()
    with as_owner():
        TripParticipant.objects.get_or_create(
            trip=f.trips["family"], person=f.bob.person, defaults={"added_by": f.alice}
        )
        home = HomePeriod.objects.create(
            person=f.bob.person, managed_by=f.bob, address="SYNTHETIC 2 Main St"
        )
    as_actor(client, f, "alice")
    assert call(client, "GET", sharing_path(f, "/preview")).json()["unprotected_homes"] == 1
    detail = call(client, "GET", f"{API}/trips/{f.trips['family'].pk}").json()
    assert detail["sharing"]["unprotected_homes"] == 1
    response = call(client, "PUT", sharing_path(f), {"mode": "unlisted"})
    assert response.status_code == 409 and "map pin" in response.content.decode()
    assert _trip_state(f.trips["family"].pk) == ("family", "")
    with as_owner():
        from django.contrib.gis.geos import Point

        HomePeriod.objects.filter(pk=home.pk).update(point=Point(-97.3, 37.7, srid=4326))
    assert call(client, "PUT", sharing_path(f), {"mode": "unlisted"}).status_code == 200
