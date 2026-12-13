"""Trips, legs, frozen routes, participation and contributions (PLAN.md §5.3)."""

import secrets

from django.conf import settings
from django.contrib.gis.db import models as gis
from django.contrib.postgres.fields import ArrayField, DateTimeRangeField
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

from travel.core.choices import DatePrecision, TravelMode, Visibility

User = settings.AUTH_USER_MODEL


def new_public_slug() -> str:
    return secrets.token_urlsafe(16)[:22]


class Purpose(models.Model):
    """User-editable list of trip purposes; seeded per user (Work, Vacation, …)."""

    owner = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="purposes")
    name = models.CharField(max_length=64)
    default_visibility = models.CharField(
        max_length=16, choices=Visibility.choices, default=Visibility.PARTICIPANTS
    )
    sort = models.PositiveSmallIntegerField(default=0)
    archived = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint("owner", Lower("name"), name="purpose_unique_name_ci")
        ]
        ordering = ["sort", "name"]

    def __str__(self) -> str:
        return self.name


class Trip(models.Model):
    class Status(models.TextChoices):
        CANDIDATE = "candidate", "Candidate"
        CONFIRMED = "confirmed", "Confirmed"

    class PublicMode(models.TextChoices):
        UNLISTED = "unlisted", "Unlisted link"
        LISTED = "listed", "Listed on profile"

    class Source(models.TextChoices):
        MANUAL = "manual", "Manual"
        DETECTED = "detected", "Detected"
        FLIGHT_IMPORT = "flight_import", "Flight import"
        MERGED = "merged", "Merged"
        SHEET_IMPORT = "sheet_import", "Spreadsheet import"

    owner = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="trips")
    title = models.CharField(max_length=200)
    purpose = models.ForeignKey(
        Purpose, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="trips"
    )
    start_date = models.DateField()
    end_date = models.DateField()
    date_precision = models.CharField(
        max_length=16, choices=DatePrecision.choices, default=DatePrecision.DAY
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.CONFIRMED)
    visibility = models.CharField(
        max_length=16, choices=Visibility.choices, default=Visibility.PARTICIPANTS
    )
    public_mode = models.CharField(max_length=16, choices=PublicMode.choices, blank=True)
    public_slug = models.CharField(max_length=22, unique=True, default=new_public_slug)
    public_description = models.TextField(blank=True)
    public_show_times = models.BooleanField(default=False)
    privacy_zone_enabled = models.BooleanField(default=True)
    privacy_zone_radius_m = models.PositiveIntegerField(default=1000)
    cover_media = models.ForeignKey(
        "media.Media", null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    notes = models.TextField(blank=True)
    photo_limit_per_contributor = models.PositiveSmallIntegerField(default=10)
    locked = models.BooleanField(default=False)
    needs_review = models.BooleanField(default=False)
    source = models.CharField(max_length=16, choices=Source.choices, default=Source.MANUAL)
    detection_fingerprint = models.CharField(max_length=64, blank=True)
    edited_in_app_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__gte=models.F("start_date")), name="trip_dates_ordered"
            ),
            models.CheckConstraint(
                condition=(Q(visibility=Visibility.PUBLIC) & ~Q(public_mode=""))
                | (~Q(visibility=Visibility.PUBLIC) & Q(public_mode="")),
                name="trip_public_mode_iff_public",
            ),
        ]
        indexes = [
            models.Index(fields=["owner", "start_date"], name="trip_owner_start_idx"),
            models.Index(fields=["start_date", "end_date"], name="trip_dates_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.title} ({self.start_date})"


class CabinClass(models.TextChoices):
    ECONOMY = "economy", "Economy"
    PREMIUM_ECONOMY = "premium_economy", "Premium economy"
    BUSINESS = "business", "Business"
    FIRST = "first", "First"
    OTHER = "other", "Other"


class Leg(models.Model):
    class ParticipantScope(models.TextChoices):
        TRIP = "trip", "Trip participants"
        AUTHOR = "author", "Only the author"

    trip = models.ForeignKey(Trip, on_delete=models.DB_CASCADE, related_name="legs")
    sequence = models.PositiveIntegerField()
    mode = models.CharField(max_length=16, choices=TravelMode.choices)
    start_utc = models.DateTimeField(null=True, blank=True)
    start_tz = models.CharField(max_length=64, blank=True)
    end_utc = models.DateTimeField(null=True, blank=True)
    end_tz = models.CharField(max_length=64, blank=True)
    time_precision = models.CharField(
        max_length=16, choices=DatePrecision.choices, default=DatePrecision.EXACT
    )
    origin_stop = models.ForeignKey(
        "trips.Stop", null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    destination_stop = models.ForeignKey(
        "trips.Stop", null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    origin_label = models.CharField(max_length=200, blank=True)
    destination_label = models.CharField(max_length=200, blank=True)
    vehicle = models.ForeignKey(
        "vehicles.Vehicle",
        null=True,
        blank=True,
        on_delete=models.DB_SET_NULL,
        related_name="legs",
    )
    author = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="legs_authored")
    is_contribution = models.BooleanField(default=False)
    participant_scope = models.CharField(
        max_length=16, choices=ParticipantScope.choices, default=ParticipantScope.TRIP
    )
    current_route = models.ForeignKey(
        "trips.Route", null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    distance_m = models.FloatField(null=True, blank=True)
    # Flight fields
    airline = models.ForeignKey(
        "geo.Airline", null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    flight_number = models.CharField(max_length=16, blank=True)
    origin_airport = models.ForeignKey(
        "geo.Airport", null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    destination_airport = models.ForeignKey(
        "geo.Airport", null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    aircraft_type = models.ForeignKey(
        "geo.AircraftType", null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    aircraft_registration = models.CharField(max_length=16, blank=True)
    seat = models.CharField(max_length=8, blank=True)
    cabin_class = models.CharField(max_length=16, choices=CabinClass.choices, blank=True)
    # Private free text, like Trip.notes: never copied into a public snapshot (§6.5).
    notes = models.TextField(blank=True)
    # Identity of a leg imported from a trip spreadsheet (§28.9): its label, else a key derived
    # from mode, ends and local date. Empty for legs made in the app.
    sheet_key = models.CharField(max_length=300, blank=True)
    # Provenance: references to raw data (never copies of points)
    source_segments = ArrayField(models.BigIntegerField(), default=list, blank=True)
    import_batch = models.ForeignKey(
        "history.ImportBatch",
        null=True,
        blank=True,
        on_delete=models.DB_SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "sequence"],
                name="leg_unique_sequence",
                deferrable=models.Deferrable.DEFERRED,
            ),
            models.CheckConstraint(
                condition=Q(end_utc__isnull=True)
                | Q(start_utc__isnull=True)
                | Q(end_utc__gte=models.F("start_utc")),
                name="leg_times_ordered",
            ),
        ]
        ordering = ["trip", "sequence"]

    def __str__(self) -> str:
        return f"{self.trip_id}#{self.sequence} {self.mode}"


class Route(models.Model):
    """One frozen geometry version for a leg. Immutable: a trigger rejects every UPDATE; edits
    insert a new version and move `leg.current_route`. Never recomputed (CLAUDE.md rule 5)."""

    class Kind(models.TextChoices):
        GPS = "gps", "GPS"
        MAP_MATCHED = "map_matched", "Map-matched"
        ROUTED = "routed", "Routed"
        HAND_EDITED = "hand_edited", "Hand-edited"
        GREAT_CIRCLE = "great_circle", "Great circle"

    leg = models.ForeignKey(Leg, on_delete=models.DB_CASCADE, related_name="routes")
    version = models.PositiveIntegerField()
    geom = gis.MultiLineStringField(srid=4326)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    waypoints = models.JSONField(default=list, blank=True)
    engine = models.CharField(max_length=32, blank=True)
    engine_version = models.CharField(max_length=32, blank=True)
    engine_data_date = models.DateField(null=True, blank=True)
    # The provider's required credit (routing.md §13.1: ORS is CC-BY-SA), shown wherever the
    # version is drawn; stored so it survives provider changes.
    attribution = models.CharField(max_length=200, blank=True, default="")
    # Where a hand-edited version's points came from (routing.md §13.4, D-93): one entry per
    # source with its engine and point count, and whether the server checked it (its own
    # cached proposal or a saved version) or the client drew it.
    sources = models.JSONField(default=list, blank=True)
    produced_at = models.DateTimeField()
    created_by = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="+")
    source_time_range = DateTimeRangeField(null=True, blank=True)
    length_m = models.FloatField()
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["leg", "version"], name="route_unique_version")
        ]

    def __str__(self) -> str:
        return f"route leg={self.leg_id} v{self.version} ({self.kind})"


class RouteSimplified(models.Model):
    """Per-zoom simplified copy of a route version, built once when the version is created."""

    route = models.ForeignKey(Route, on_delete=models.DB_CASCADE, related_name="simplified")
    zoom = models.PositiveSmallIntegerField()
    geom = gis.MultiLineStringField(srid=4326)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["route", "zoom"], name="routesimplified_unique_zoom")
        ]

    def __str__(self) -> str:
        return f"route {self.route_id} z{self.zoom}"


class TripParticipant(models.Model):
    trip = models.ForeignKey(Trip, on_delete=models.DB_CASCADE, related_name="participants")
    person = models.ForeignKey(
        "accounts.Person", on_delete=models.DO_NOTHING, related_name="participations"
    )
    added_by = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="+")
    public_consent = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["trip", "person"], name="participant_unique")
        ]

    def __str__(self) -> str:
        return f"{self.person_id} on {self.trip_id}"


class LegParticipantOverride(models.Model):
    """Per-leg add (`include=True`) or remove (`include=False`) relative to the leg's base set."""

    leg = models.ForeignKey(Leg, on_delete=models.DB_CASCADE, related_name="participant_overrides")
    person = models.ForeignKey("accounts.Person", on_delete=models.DO_NOTHING, related_name="+")
    include = models.BooleanField()
    set_by = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["leg", "person"], name="legoverride_unique")]

    def __str__(self) -> str:
        return f"{'+' if self.include else '-'}{self.person_id} on leg {self.leg_id}"


class Place(models.Model):
    """Owner-scoped reusable location, named via local reverse geocoding."""

    class Source(models.TextChoices):
        MANUAL = "manual", "Manual"
        TIMELINE = "timeline", "Timeline"
        GEOCODED = "geocoded", "Geocoded"

    owner = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="places")
    name = models.CharField(max_length=200, blank=True)
    point = gis.PointField(srid=4326)
    address = models.CharField(max_length=300, blank=True)
    google_place_id = models.CharField(max_length=255, blank=True, db_index=True)
    geonames_id = models.BigIntegerField(null=True, blank=True)
    country_code = models.CharField(max_length=2, blank=True)
    admin1_code = models.CharField(max_length=16, blank=True)
    county_geoid = models.CharField(max_length=5, blank=True)
    # From offline reverse geocoding (item 14a-2, D-170), for territory stats (item 28):
    # `region_code` is ISO 3166-2 from the boundaries ("US-KS"), unlike `admin1_code`, which
    # holds the gazetteer's or airport's own admin-1 code ("KS", "01"); `near_geonames_id` is
    # the town the point is near, unlike `geonames_id`, which says the place *is* that town.
    region_code = models.CharField(max_length=16, blank=True)
    near_geonames_id = models.BigIntegerField(null=True, blank=True)
    geocoded_at = models.DateTimeField(null=True, blank=True)
    source = models.CharField(max_length=16, choices=Source.choices, default=Source.MANUAL)
    # Made by trip detection for a detected stop (D-250): such a place, once no stop uses it
    # (its candidate was rejected or rebuilt), is deleted. `source` can't say this: an unnamed
    # place the user adds is `geocoded` too.
    made_by_detection = models.BooleanField(default=False, db_default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.name or f"place {self.pk}"


class Stop(models.Model):
    class Kind(models.TextChoices):
        LODGING = "lodging", "Lodging"
        DESTINATION = "destination", "Destination"
        VISIT = "visit", "Visit"
        WAYPOINT = "waypoint", "Waypoint"

    trip = models.ForeignKey(Trip, on_delete=models.DB_CASCADE, related_name="stops")
    leg = models.ForeignKey(
        Leg, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="stops"
    )
    place = models.ForeignKey(Place, on_delete=models.DO_NOTHING, related_name="stops")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    arrive_utc = models.DateTimeField(null=True, blank=True)
    depart_utc = models.DateTimeField(null=True, blank=True)
    tz = models.CharField(max_length=64, blank=True)
    # A date-only arrival or departure is stored as local midnight with precision `day`, so it
    # isn't shown as midnight (§28.6).
    time_precision = models.CharField(
        max_length=16, choices=DatePrecision.choices, default=DatePrecision.EXACT
    )
    # Private free text, like Trip.notes: never copied into a public snapshot (§6.5).
    notes = models.TextField(blank=True)
    author = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="+")
    # Identity of a stop imported from a trip spreadsheet (§28.9); empty for stops made in the app.
    sheet_key = models.CharField(max_length=300, blank=True)
    import_batch = models.ForeignKey(
        "history.ImportBatch",
        null=True,
        blank=True,
        on_delete=models.DB_SET_NULL,
        related_name="+",
    )
    source_segment = models.ForeignKey(
        "history.TimelineSegment",
        null=True,
        blank=True,
        on_delete=models.DB_SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.kind} stop on {self.trip_id}"


class Tag(models.Model):
    owner = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="tags")
    name = models.CharField(max_length=64)
    color = models.CharField(max_length=7, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint("owner", Lower("name"), name="tag_unique_name_ci")]

    def __str__(self) -> str:
        return self.name


class TripTag(models.Model):
    """A tag applied to a trip by its author (the owner's tags are the trip's main tags)."""

    trip = models.ForeignKey(Trip, on_delete=models.DB_CASCADE, related_name="trip_tags")
    tag = models.ForeignKey(Tag, on_delete=models.DB_CASCADE, related_name="trip_tags")
    author = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["trip", "tag"], name="triptag_unique")]

    def __str__(self) -> str:
        return f"{self.tag_id} on {self.trip_id}"


class TripNote(models.Model):
    trip = models.ForeignKey(Trip, on_delete=models.DB_CASCADE, related_name="trip_notes")
    author = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="+")
    body = models.TextField()
    public_consent = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"note {self.pk} on {self.trip_id}"


class TrackContribution(models.Model):
    """A participant attaching their own GPS track (a time range of their raw points)."""

    trip = models.ForeignKey(Trip, on_delete=models.DB_CASCADE, related_name="track_contributions")
    author = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="+")
    time_range = DateTimeRangeField()
    route = models.ForeignKey(
        Route, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    public_consent = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"track by {self.author_id} on {self.trip_id}"


class ReviewFlag(models.Model):
    class Reason(models.TextChoices):
        SOURCE_CHANGED = "source_changed", "Underlying data changed"
        OVERLAP = "overlap", "Overlaps another trip"
        FLIGHT_UNMATCHED = "flight_unmatched", "Flight not matched"
        OTHER = "other", "Other"

    trip = models.ForeignKey(Trip, on_delete=models.DB_CASCADE, related_name="review_flags")
    reason = models.CharField(max_length=32, choices=Reason.choices)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )

    def __str__(self) -> str:
        return f"{self.reason} on {self.trip_id}"


class RejectedCandidate(models.Model):
    """Rejected detections never resurface (matched by fingerprint)."""

    owner = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="+")
    fingerprint = models.CharField(max_length=64)
    time_range = DateTimeRangeField()
    rejected_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "fingerprint"], name="rejected_unique")
        ]

    def __str__(self) -> str:
        return self.fingerprint


class TripDetection(models.Model):
    """What trip detection saw when it made a trip (trip-detection.md §11.10, D-200): the
    excursion's time range and §11's fingerprint, hashes of what the candidate was built from
    (`content_hash`: its legs and stops; `source_hash`: the raw history inside the range) and the
    evidence shown in the review queue (counts and distances, never coordinates).

    Own-only row-level security, like the raw history it comes from: it stays the owner's
    after the trip is confirmed and shared. Kept after confirmation so a later run can tell
    that the trip's source changed (a review flag, rule 7) without ever changing the trip."""

    class Kind(models.TextChoices):
        OVERNIGHT = "overnight", "Overnight trip"
        DAY = "day", "Day trip"

    trip = models.OneToOneField(Trip, on_delete=models.DB_CASCADE, related_name="detection")
    owner = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="+")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    fingerprint = models.CharField(max_length=64)
    time_range = DateTimeRangeField()
    content_hash = models.CharField(max_length=64)
    source_hash = models.CharField(max_length=64)
    # The source hash a review flag was last raised for, so one change flags the trip once.
    flagged_source_hash = models.CharField(max_length=64, blank=True)
    algorithm = models.CharField(max_length=32)
    evidence = models.JSONField(default=dict, blank=True)
    run = models.ForeignKey(
        "history.DetectionRun",
        null=True,
        blank=True,
        on_delete=models.DB_SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["owner", "fingerprint"], name="tripdetection_owner_fp_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.kind} detection of trip {self.trip_id}"


class TransferOffer(models.Model):
    """An offer to hand a trip or a vehicle to another account (work-order item 35, D-360).
    Made only by `app.offer_transfers` and accepted only by `app.accept_transfer_offers`
    (SECURITY DEFINER, trips migration 0015); the offerer withdraws and the recipient declines
    with a plain update that a guard trigger keeps to those changes. Never deleted: the rows
    are the history of who gave what to whom. `summary` is what the offerer chose to show the
    recipient (a trip's title and dates, a vehicle's name), since the recipient may not be able
    to see the trip itself until they accept it. A pending offer past `expires_at` counts as
    expired everywhere (it is marked so lazily)."""

    class Kind(models.TextChoices):
        TRIP = "trip", "Trip"
        VEHICLE = "vehicle", "Vehicle"
        HOME_PERIOD = "home_period", "Home period"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"
        WITHDRAWN = "withdrawn", "Withdrawn"
        EXPIRED = "expired", "Expired"

    from_user = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="+")
    to_user = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="+")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    object_id = models.BigIntegerField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    batch = models.UUIDField()
    summary = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["kind", "object_id"],
                condition=Q(status="pending"),
                name="transferoffer_one_pending",
            )
        ]
        indexes = [
            models.Index(fields=["to_user", "status"], name="transferoffer_to_idx"),
            models.Index(fields=["from_user", "status"], name="transferoffer_from_idx"),
            models.Index(fields=["batch"], name="transferoffer_batch_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.object_id} → {self.to_user_id} ({self.status})"


class TripSheetRecord(models.Model):
    """One trip tab of an uploaded trip spreadsheet (§28.8), as the worker parsed it: the
    normalised content (trip fields, stops, legs with resolved ids and UTC times), its hash and
    its issues. Raw history of its owner (own-only RLS). The parsed columns never change (a
    trigger refuses it); only the commit's outcome is filled in later."""

    class Outcome(models.TextChoices):
        PENDING = "", "Not committed"
        CREATED = "created", "New trip"
        UPDATED = "updated", "Updated"
        IDENTICAL = "identical", "Identical"
        REVIEW = "review", "Sent to review (edited in the app)"
        SKIPPED = "skipped", "Skipped"

    owner = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="+")
    import_batch = models.ForeignKey(
        "history.ImportBatch", on_delete=models.DO_NOTHING, related_name="trip_sheet_records"
    )
    tab_name = models.CharField(max_length=255)
    position = models.PositiveSmallIntegerField()
    key = models.CharField(max_length=100)
    content = models.JSONField(default=dict)
    content_hash = models.CharField(max_length=64)
    issues = models.JSONField(default=list)
    blocked = models.BooleanField(default=False)
    outcome = models.CharField(max_length=16, choices=Outcome.choices, blank=True)
    trip = models.ForeignKey(
        Trip, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    committed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["import_batch", "position"], name="tripsheetrecord_unique_tab"
            )
        ]
        ordering = ["import_batch", "position"]

    def __str__(self) -> str:
        return f"sheet tab {self.tab_name!r} of batch {self.import_batch_id}"


class TripSheetLink(models.Model):
    """Which trip a spreadsheet key stands for (§28.9). A row of its own rather than a column
    on the trip, so a trip deleted in the app is remembered (`trip` becomes null) and a later
    import skips it instead of bringing it back (rule 7). Own-only RLS; a key only ever matches
    the owner's own trips."""

    owner = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="+")
    key = models.CharField(max_length=100)
    trip = models.ForeignKey(
        Trip, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    last_record = models.ForeignKey(
        TripSheetRecord, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    applied_hash = models.CharField(max_length=64, blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "key"], name="tripsheetlink_unique_key")
        ]

    def __str__(self) -> str:
        return f"sheet key {self.key!r} -> trip {self.trip_id}"


class TripDuplicateDismissal(models.Model):
    """'Not the same trip': a pair of overlapping trips the duplicate check (D-320) stops
    offering to this user. Per user, since each person decides about their own offers; the
    pair is stored with the smaller trip id first. Goes with either trip."""

    owner = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="+")
    trip_a = models.ForeignKey(Trip, on_delete=models.DB_CASCADE, related_name="+")
    trip_b = models.ForeignKey(Trip, on_delete=models.DB_CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "trip_a", "trip_b"], name="tripduplicatedismissal_unique"
            ),
            models.CheckConstraint(
                condition=Q(trip_a__lt=models.F("trip_b")), name="tripduplicatedismissal_ordered"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.trip_a_id} and {self.trip_b_id} aren't the same trip for {self.owner_id}"


class MapMatch(models.Model):
    """One attempt to match a drive leg to roads (routing.md §13.3, D-270). The match runs over
    the raw points of the leg's *points owner* (the trip owner for a core leg, the author for a
    contributed one) and only as them, so attempts are theirs alone, like the history behind
    them. A success inserts a new frozen `map_matched` route version (rule 5); a failure leaves
    the route as it was and records why."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        MATCHED = "matched", "Matched"
        FAILED = "failed", "Failed"

    class Reason(models.TextChoices):
        NONE = "", "—"
        NO_POINTS = "no_points", "Too few location points in the leg's time"
        OUTSIDE_COVERAGE = "outside_coverage", "Outside the road data"
        NO_MATCH = "no_match", "No road matched"
        UNAVAILABLE = "unavailable", "Road matching unavailable"
        SUPERSEDED = "superseded", "The route changed meanwhile"
        NOT_ELIGIBLE = "not_eligible", "The leg can no longer be matched"

    class Trigger(models.TextChoices):
        CONFIRM = "confirm", "Trip confirmed"
        MANUAL = "manual", "Match to roads"
        BACKFILL = "backfill", "Nightly backfill"

    leg = models.ForeignKey(Leg, on_delete=models.DB_CASCADE, related_name="+")
    owner = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="+")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    reason = models.CharField(max_length=32, choices=Reason.choices, blank=True, default="")
    trigger = models.CharField(max_length=16, choices=Trigger.choices)
    # The version the match started from, and the one it made.
    source_route = models.ForeignKey(
        Route, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    route = models.ForeignKey(
        Route, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    coverage = models.CharField(max_length=64, blank=True)  # VALHALLA_COVERAGE at the time
    # Counts only (points, thinned, matched, requests, windows, gaps, seconds): no positions.
    stats = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["leg", "-created_at"], name="mapmatch_leg_idx")]
        constraints = [
            # At most one waiting match per leg.
            models.UniqueConstraint(
                fields=["leg"], condition=Q(status="queued"), name="mapmatch_one_queued"
            )
        ]

    def __str__(self) -> str:
        return f"map match leg={self.leg_id} {self.status}"
