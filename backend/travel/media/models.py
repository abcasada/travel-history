"""Trip images (PLAN.md §5.7, §16): basic local photos now (stripped re-encodes on the HDD),
Immich links later. Follows the trip's visibility."""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

User = settings.AUTH_USER_MODEL


class Media(models.Model):
    class Source(models.TextChoices):
        LOCAL = "local", "Basic upload"
        IMMICH = "immich", "Immich"

    trip = models.ForeignKey(
        "trips.Trip", null=True, blank=True, on_delete=models.DB_CASCADE, related_name="media"
    )
    leg = models.ForeignKey(
        "trips.Leg", null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    stop = models.ForeignKey(
        "trips.Stop", null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    vehicle = models.ForeignKey(
        "vehicles.Vehicle", null=True, blank=True, on_delete=models.DB_CASCADE, related_name="+"
    )
    author = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="media")
    source = models.CharField(max_length=16, choices=Source.choices, default=Source.LOCAL)
    external_id = models.CharField(max_length=64, blank=True)
    display_path = models.CharField(max_length=500, blank=True)
    thumb_path = models.CharField(max_length=500, blank=True)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    bytes = models.PositiveIntegerField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    captured_at = models.DateTimeField(null=True, blank=True)
    captured_tz = models.CharField(max_length=64, blank=True)
    caption = models.CharField(max_length=500, blank=True)
    public_selected = models.BooleanField(default=False)
    public_consent = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(Q(source="local") & ~Q(display_path=""))
                | (Q(source="immich") & ~Q(external_id="")),
                name="media_has_content",
            )
        ]
        indexes = [models.Index(fields=["trip", "author"], name="media_trip_author_idx")]

    def __str__(self) -> str:
        return f"{self.source} media {self.pk}"


class PhotoUpload(models.Model):
    """A basic photo on its way in (photos.md §16.1, D-220): chunks as in the import uploads
    (D-33), then the worker re-encodes it into a `Media` row and discards the original. The
    uploader's own row (RLS: owner only); `media` points at the photo once it's done."""

    class Origin(models.TextChoices):
        """How the upload was authenticated (D-290)."""

        SESSION = "session", "Browser session"
        UPLOAD_TOKEN = "upload_token", "Companion upload token"
        OIDC_BEARER = "oidc_bearer", "Companion sign-in (OIDC bearer)"

    class Status(models.TextChoices):
        OPEN = "open", "Receiving chunks"
        PROCESSING = "processing", "Processing"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"
        ABORTED = "aborted", "Aborted"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="+")
    trip = models.ForeignKey("trips.Trip", on_delete=models.DB_CASCADE, related_name="+")
    total_size = models.BigIntegerField()
    chunk_size = models.PositiveIntegerField()
    received_bytes = models.BigIntegerField(default=0)
    next_index = models.PositiveIntegerField(default=0)
    last_chunk_sha256 = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)
    error = models.CharField(max_length=200, blank=True)
    media = models.ForeignKey(
        Media, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    origin = models.CharField(max_length=16, choices=Origin.choices, default=Origin.SESSION)
    # The companion's token that started it; tokens are never deleted (revoked instead).
    upload_token = models.ForeignKey(
        "accounts.UploadToken",
        null=True,
        blank=True,
        on_delete=models.DO_NOTHING,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["trip", "owner", "status"], name="photoupload_trip_idx")]
        constraints = [
            models.CheckConstraint(
                condition=(Q(origin="upload_token") & Q(upload_token__isnull=False))
                | (~Q(origin="upload_token") & Q(upload_token__isnull=True)),
                name="photoupload_token_iff_origin",
            )
        ]

    def __str__(self) -> str:
        return f"photo upload {self.pk} ({self.status})"
