"""Public snapshot tables (permissions.md §6.5, work-order item 38, D-420).

The snapshot builder (SQL, `public` migration 0002) is the only code that writes them, and it
copies only allowlisted fields. The three snapshot tables are the only tables the
`travel_public` role can read; the runtime role `travel_app` can neither read nor write any
`public_*` table (core/db_privileges.py). No foreign keys to private tables: a snapshot stands
alone, and deleting it never touches the trip.

`PublicTripState` and `PublicSettings` are the builder's own bookkeeping (which trips wait for a
rebuild, what radius each was built with, the privacy-zone radius in force). Nobody but the owner
role reads them; the API asks the builder's functions instead.
"""

import uuid

from django.contrib.gis.db import models as gis
from django.db import models
from django.db.models import Func, Value

from travel.core.choices import DatePrecision

# The complete set of columns a public trip page may ever see. A test compares each table's
# columns against these lists, so adding a field is a deliberate, reviewed change.
PUBLIC_TRIP_FIELDS = (
    "id",
    "trip_id",  # the builder's key; never rendered
    "slug",
    "mode",
    "title",
    "description",
    "start_date",
    "end_date",
    "date_precision",
    "geometry",
    "legs",
    "stops",
    "participants",
    "notes",
    "attribution",
    "generated_at",
)
PUBLIC_MEDIA_FIELDS = (
    "id",
    "snapshot_id",
    "position",
    "display_path",  # server paths of the stripped re-encodes; never rendered
    "thumb_path",
    "width",
    "height",
)
PUBLIC_PROFILE_FIELDS = (
    "id",
    "user_id",  # the builder's key; never rendered
    "slug",
    "display_name",
    "bio",
    "avatar_id",  # the avatar's address, /pm/<avatar_id>/avatar
    "avatar_path",  # server path of the stripped thumbnail re-encode; never rendered
    "indexable",
    "trips",
    "generated_at",
)


class PublicTripSnapshot(models.Model):
    trip_id = models.BigIntegerField(unique=True)
    slug = models.CharField(max_length=22, unique=True)
    mode = models.CharField(max_length=16)  # unlisted | listed
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    start_date = models.DateField()
    end_date = models.DateField()
    date_precision = models.CharField(max_length=16, choices=DatePrecision.choices)
    # Every published leg's line, simplified and clipped by the privacy zones, in leg order.
    geometry = gis.MultiLineStringField(srid=4326, null=True, blank=True)
    # [{mode, first, count}]: which of `geometry`'s lines belong to each leg (line styling only).
    legs = models.JSONField(default=list)
    stops = models.JSONField(default=list)  # [{label (town level), date}] outside the zones
    participants = models.JSONField(default=list)  # consenting participants' display names
    notes = models.JSONField(default=list)  # [{author or null, body}] consented notes
    attribution = models.JSONField(default=list)  # route providers' required credits
    generated_at = models.DateTimeField()

    def __str__(self) -> str:
        return self.title


class PublicMediaFile(models.Model):
    """One published photo: the stripped display and thumbnail re-encodes (D-220), served at
    `/pm/<id>/display|thumb`. The id is derived from the trip's slug, so it changes with it."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    snapshot = models.ForeignKey(
        PublicTripSnapshot, on_delete=models.DB_CASCADE, related_name="files"
    )
    position = models.PositiveIntegerField()
    display_path = models.CharField(max_length=500)
    thumb_path = models.CharField(max_length=500)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)

    def __str__(self) -> str:
        return f"photo {self.id}"


class PublicProfileSnapshot(models.Model):
    user_id = models.BigIntegerField(unique=True)
    slug = models.SlugField(max_length=64, unique=True)
    display_name = models.CharField(max_length=150)
    bio = models.TextField(blank=True)
    avatar_id = models.UUIDField(null=True, blank=True, unique=True)
    avatar_path = models.CharField(max_length=500, blank=True)
    # The owner let search engines index the profile and its listed trips (robots follow it).
    indexable = models.BooleanField(default=False)
    # Listed trips: [{slug, title, start_date, end_date, date_precision}], newest first.
    trips = models.JSONField(default=list)
    generated_at = models.DateTimeField()

    def __str__(self) -> str:
        return self.slug


class PublicTripState(models.Model):
    """The builder's queue and record per trip that is (or was just) public."""

    trip_id = models.BigIntegerField(primary_key=True)
    dirty = models.BooleanField(default=True)
    queued_at = models.DateTimeField(null=True, blank=True)
    built_at = models.DateTimeField(null=True, blank=True)
    radius_m = models.PositiveIntegerField(null=True, blank=True)
    builder_version = models.PositiveIntegerField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"public state of trip {self.trip_id}"


class PublicSettings(models.Model):
    """One row: the privacy-zone radius in force (Q-11). Written only after `migrate`, from
    TRAVEL_PRIVACY_ZONE_RADIUS_M, by the owner role (travel.public.apps)."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    radius_m = models.PositiveIntegerField(default=1000)
    # Secret seed of the random trim at a zone's edge and of the avatar's address (item 39):
    # made by the database, never leaves it.
    trim_key = models.BinaryField(
        db_default=Func(Value(32), function="gen_random_bytes"), editable=False
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name="publicsettings_one_row"),
            models.CheckConstraint(
                condition=models.Q(radius_m__gte=200), name="publicsettings_radius_floor"
            ),
        ]

    def __str__(self) -> str:
        return f"privacy zones {self.radius_m} m"
