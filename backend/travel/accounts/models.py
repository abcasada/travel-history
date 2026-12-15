from typing import ClassVar

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models.functions import Lower

from travel.core.choices import DeviceClass


class Role(models.TextChoices):
    ADMIN = "admin", "Admin"
    MEMBER = "member", "Member"
    VIEWER = "viewer", "Viewer"


class UserManager(BaseUserManager["User"]):
    def create_user(self, email: str, display_name: str = "", **extra) -> "User":
        user = self.model(email=self.normalize_email(email), display_name=display_name, **extra)
        user.set_unusable_password()  # logins are OIDC only
        user.save(using=self._db)
        return user


class User(AbstractBaseUser):
    """A login. Identity comes from the OIDC provider, keyed by (issuer, subject); the email is
    informational and never used to link accounts. A user links to at most one Person."""

    email = models.EmailField(unique=True)
    display_name = models.CharField(max_length=150, blank=True)
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.MEMBER)
    oidc_issuer = models.CharField(max_length=255, blank=True)
    oidc_sub = models.CharField(max_length=255, blank=True)
    person = models.OneToOneField(
        "accounts.Person", null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="user"
    )
    is_active = models.BooleanField(default=True)
    privacy_notice_ack_at = models.DateTimeField(null=True, blank=True)
    onboarding_done_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["oidc_issuer", "oidc_sub"],
                condition=~models.Q(oidc_sub=""),
                name="user_unique_oidc_identity",
            )
        ]

    def __str__(self) -> str:
        return self.display_name or self.email

    @property
    def is_admin(self) -> bool:
        return self.role == Role.ADMIN


class UserDirectory(models.Model):
    """What family members may know about each other's accounts (D-72, D-76): a read-only view
    over `accounts_user` with a fixed column list. Read other users through this, never through
    `User`: row-level security hides other users' `accounts_user` rows (only the account itself
    and the Admin see them), so joins or lookups on `User` silently return nothing for them."""

    id = models.BigIntegerField(primary_key=True)
    display_name = models.CharField(max_length=150)
    person_id = models.BigIntegerField(null=True)
    is_active = models.BooleanField()

    class Meta:
        managed = False
        db_table = "accounts_userdirectory"

    def __str__(self) -> str:
        return self.display_name


class Person(models.Model):
    """Anyone who travels, with or without a login. The managing user of a person is its linked
    user if there is one, otherwise `created_by`."""

    class Visibility(models.TextChoices):
        FAMILY = "family", "Family"
        PRIVATE = "private", "Private"

    display_name = models.CharField(max_length=150)
    # What the family calls them ("Mamaw"), shown beside the full name and matched by pickers
    # and the trip-sheet import. In-app only: never copied into a public snapshot (§6.5).
    nickname = models.CharField(max_length=80, blank=True, default="", db_default="")
    birth_year = models.PositiveSmallIntegerField(null=True, blank=True)
    created_by = models.ForeignKey(
        User, on_delete=models.DO_NOTHING, related_name="persons_created"
    )
    visibility = models.CharField(
        max_length=16, choices=Visibility.choices, default=Visibility.FAMILY
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.display_name


class UserPreference(models.Model):
    """Per-user settings, optionally per device class (e.g. split-pane width on desktop)."""

    user = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="preferences")
    key = models.CharField(max_length=64)
    device_class = models.CharField(
        max_length=16, choices=DeviceClass.choices, default=DeviceClass.ANY
    )
    value = models.JSONField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "key", "device_class"], name="userpref_unique_key"
            )
        ]

    def __str__(self) -> str:
        return f"{self.key}[{self.device_class}]"


class DeviceToken(models.Model):
    """Write-only credential for a location tracker (PLAN.md §9.1). Only the SHA-256 of the
    token is stored; the token itself is shown once, at creation (travel/tracking/tokens.py).
    Tokens are revoked, never deleted (points keep a reference), and a revocation is final:
    accounts migration 0004 freezes everything but the name and the usage counters."""

    class Kind(models.TextChoices):
        OWNTRACKS = "owntracks", "OwnTracks"
        OVERLAND = "overland", "Overland"
        GPSLOGGER = "gpslogger", "GPSLogger"
        COLOTA = "colota", "Colota"
        GENERIC = "generic", "Generic"

    user = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="device_tokens")
    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    token_prefix = models.CharField(max_length=12)
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    points_received = models.BigIntegerField(default=0)

    class Meta:
        constraints = [
            # A hex SHA-256 digest, never a token: a bug can't store the secret by accident.
            models.CheckConstraint(
                condition=models.Q(token_hash__regex=r"^[0-9a-f]{64}$"),  # noqa: S106
                name="devicetoken_hash_is_sha256",
            )
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.token_prefix}…)"


def default_upload_scopes() -> list[str]:
    """New tokens: photo uploads and the trip picker (D-390)."""
    return ["photos", "trips_read"]


class UploadToken(models.Model):
    """Write-only credential for the companion app's uploads (work-order item 32b, D-290): a
    phone that sends photos to trips without a browser session. Item 7's pattern: only the
    SHA-256 is stored, the token (`upl_…`) is shown once, one per device, revoked (never
    deleted), and a revocation is final (accounts migration 0006 freezes the rest).

    A request with the token can start, send, complete, read and abort its own uploads and
    nothing else: the API accepts it on those endpoints only, and in its row-level-security
    context (`app.upload_token_id`) every other table is closed (media migration 0005)."""

    class Scope(models.TextChoices):
        PHOTOS = "photos", "Photo uploads"
        # The companion's trip picker: id, title and dates of the trips the account may add
        # photos to (item 44b, D-390; trips migration 0016's `trips_companiontrip` view).
        TRIPS_READ = "trips_read", "Trip list for the picker"
        # Timeline and GPX uploads from the phone (item 44c, D-430): the account's whole location
        # history, so only when asked for at pairing (history migration 0017).
        IMPORTS = "imports", "Location history uploads"

    user = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="upload_tokens")
    name = models.CharField(max_length=100)
    # What the token may do, fixed when it is made (a widening is a new pairing, D-390). Every
    # token can upload photos; new ones also read the trip list; `imports` only when the
    # account holder ticks it at pairing (D-430).
    scopes = ArrayField(
        models.CharField(max_length=16, choices=Scope.choices), default=default_upload_scopes
    )
    token_prefix = models.CharField(max_length=12)
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(token_hash__regex=r"^[0-9a-f]{64}$"),  # noqa: S106
                name="uploadtoken_hash_is_sha256",
            ),
            models.CheckConstraint(
                condition=models.Q(scopes__contains=["photos"])
                & models.Q(scopes__contained_by=["photos", "trips_read", "imports"]),
                name="uploadtoken_scopes_known",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.token_prefix}…)"

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes


class AccessRequest(models.Model):
    """A request to join, from the public form (auth.md §7.3). Written anonymously in the
    `public_form` context (pending only, nothing decided); read and decided by the Admin. Once
    decided it stays decided (accounts migration 0007)."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    class Source(models.TextChoices):
        NONE = "", "Not decided"
        ADMIN = "admin", "The Admin"
        ALLOWLIST = "allowlist", "Allowlisted address"
        INVITE = "invite", "Personal invite"

    name = models.CharField(max_length=150)
    email = models.EmailField()
    relationship = models.CharField(max_length=150)
    note = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    ip_hash = models.CharField(max_length=64, blank=True)
    turnstile_ok = models.BooleanField(default=False)
    invite = models.ForeignKey(
        "accounts.Invite", null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    decided_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    idp_user_id = models.CharField(max_length=255, blank=True)
    # How it was decided, and which provisioner made the identity (travel.accounts.provisioning).
    decision_source = models.CharField(
        max_length=16, choices=Source.choices, default=Source.NONE, blank=True
    )
    provisioner = models.CharField(max_length=16, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            # An invite is used once: by the one request that redeemed it (accounts 0008).
            models.UniqueConstraint(
                fields=["invite"],
                condition=models.Q(invite__isnull=False),
                name="accessrequest_one_per_invite",
            )
        ]

    def __str__(self) -> str:
        return f"request {self.pk} ({self.status})"


class AllowlistEntry(models.Model):
    email = models.EmailField()
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.MEMBER)
    created_by = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="+")
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(Lower("email"), name="allowlist_unique_email_ci")]

    def __str__(self) -> str:
        return self.email


class Invite(models.Model):
    """Personal invite link / QR code that pre-fills the request form (auth.md §7.3, item 37).
    Only the SHA-256 of the token is stored; the link is shown once, when the Admin makes it.
    Single use: the anonymous form marks it used and stores the request naming it in one
    transaction (accounts migration 0008), and that request is approved as the inviting Admin.
    Revoking an unused invite deletes it (audited); a used one stays, for the record."""

    token_hash = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=150, blank=True)
    email = models.EmailField(blank=True)
    relationship = models.CharField(max_length=150, blank=True)
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.MEMBER)
    created_by = models.ForeignKey(User, on_delete=models.DO_NOTHING, related_name="+")
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    used_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(token_hash__regex=r"^[0-9a-f]{64}$"),  # noqa: S106
                name="invite_hash_is_sha256",
            )
        ]

    def __str__(self) -> str:
        return f"invite for {self.name or self.email or '?'}"


class PushSubscription(models.Model):
    """One browser's Web Push subscription (auth.md §7.5, item 37): the push service's endpoint
    and the browser's keys for encrypting to it. Own rows only (core migration 0002); an
    endpoint belongs to one account at a time (a second account subscribing in the same browser
    takes it over, accounts migration 0008)."""

    user = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="push_subscriptions")
    endpoint = models.TextField(unique=True)
    p256dh = models.CharField(max_length=255)
    auth = models.CharField(max_length=255)
    user_agent = models.CharField(max_length=255, blank=True)
    failures = models.PositiveIntegerField(default=0)
    last_success_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(endpoint__startswith="https://"),
                name="pushsubscription_endpoint_https",
            )
        ]

    def __str__(self) -> str:
        return f"push for {self.user_id}"


class PublicProfile(models.Model):
    """A user's public profile page. Off until its owner enables it."""

    user = models.OneToOneField(User, on_delete=models.DB_CASCADE, related_name="public_profile")
    slug = models.SlugField(max_length=64, unique=True)
    enabled = models.BooleanField(default=False)
    display_name = models.CharField(max_length=150, blank=True)
    bio = models.TextField(blank=True)
    # One of the user's own photos (its stripped thumbnail re-encode, D-220); the builder
    # publishes it only while the photo is still theirs (item 39).
    avatar = models.ForeignKey(
        "media.Media", null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    # Search engines may index the profile and its listed trips: off unless the owner opts in,
    # and when they did is kept (item 39).
    allow_indexing = models.BooleanField(default=False)
    indexing_allowed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.slug


class IntegrationSetting(models.Model):
    """Per-user external integration (Immich later). Credentials are Fernet-encrypted and never
    returned to clients."""

    class Provider(models.TextChoices):
        IMMICH = "immich", "Immich"

    user = models.ForeignKey(User, on_delete=models.DB_CASCADE, related_name="integrations")
    provider = models.CharField(max_length=16, choices=Provider.choices)
    base_url = models.URLField()
    credential_encrypted = models.TextField(blank=True)
    enabled = models.BooleanField(default=False)
    status = models.CharField(max_length=64, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "provider"], name="integration_unique")
        ]

    def __str__(self) -> str:
        return f"{self.provider} for {self.user_id}"


class AuditLog(models.Model):
    actor = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    action = models.CharField(max_length=64)
    object_type = models.CharField(max_length=64, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    at = models.DateTimeField(auto_now_add=True)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        indexes = [models.Index(fields=["at"], name="auditlog_at_idx")]

    def __str__(self) -> str:
        return f"{self.at:%Y-%m-%d} {self.action}"
