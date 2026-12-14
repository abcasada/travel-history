"""Turning verified OIDC claims into a local user (PLAN.md §7.1), and approved access requests
into an identity at the provider (the `IdentityProvisioner` below, auth.md §7.3). Sign-in runs
in the narrow `auth` RLS context: users are matched by (issuer, subject) only - never linked by
email.

Before any account is found or created, the ID token must come from the configured provider,
name the app's group (auth.md §7.2) and, when it lists its authentication methods, show a
second factor (G-5, D-103)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Protocol

from django.conf import settings

from travel.core.rls import set_context
from travel.trips.models import Purpose

from . import oidc
from .models import Role, User

DEFAULT_PURPOSES = (
    ("Work", "private"),
    ("Vacation", "participants"),
    ("Family visit", "participants"),
    ("Outdoors/Camping", "participants"),
    ("Event", "participants"),
    ("Moving", "participants"),
    ("Other", "participants"),
)


class AccessDenied(Exception):
    """The identity is valid but may not use this app (wrong group, deactivated, conflict)."""


def has_required_group(claims: dict) -> bool:
    required = settings.OIDC_REQUIRED_GROUP
    if not required:
        return True
    # Authentik sends a list of group names. Anything else is no membership: a missing claim
    # (the provider's "include claims in id_token" switched off), or a string, which `in` would
    # search as a substring ("travel-users" in "old-travel-users").
    groups = claims.get("groups")
    return isinstance(groups, list) and required in groups


def shows_second_factor(claims: dict) -> bool:
    """G-5: when the ID token lists its authentication methods (`amr`, RFC 8176), one of them
    must be a second factor (`OIDC_SECOND_FACTOR_AMR`). Authentik sends `["pwd", "mfa"]` after
    a password and an authenticator, `["user"]` after a passkey, and `["pwd"]` alone if its flow
    ever stops asking for a second factor, which is the case this refuses. A token without the
    claim passes: Authentik omits it when it recorded no login method, and the check is defence
    in depth behind the flow's own Authenticator Validation stage."""
    accepted = settings.OIDC_SECOND_FACTOR_AMR
    if not accepted or "amr" not in claims:
        return True
    methods = claims["amr"]
    return isinstance(methods, list) and any(method in accepted for method in methods)


def check_claims(claims: dict) -> tuple[str, str]:
    """Raises AccessDenied unless the claims may sign in; returns (issuer, subject)."""
    issuer, subject = claims.get("iss"), claims.get("sub")
    if not (isinstance(issuer, str) and issuer and isinstance(subject, str) and subject):
        raise AccessDenied("the identity provider sent an incomplete identity")
    if settings.OIDC_ISSUER and not oidc.same_issuer(issuer, settings.OIDC_ISSUER):
        raise AccessDenied("the identity comes from an unexpected provider")
    if not has_required_group(claims):
        raise AccessDenied("not in the group for this app")
    if not shows_second_factor(claims):
        raise AccessDenied(
            "this sign-in used no second factor; sign in with a passkey or an authenticator app"
        )
    return issuer, subject


def user_for_claims(claims: dict) -> User:
    """Find or create the user for verified ID-token claims. Must run inside the request
    transaction; leaves the RLS context set to the returned user."""
    issuer, subject = check_claims(claims)
    email = (claims.get("email") or "").strip().lower()
    name = claims.get("name") or claims.get("preferred_username") or email

    set_context(None, ctx="auth")
    user = User.objects.filter(oidc_issuer=issuer, oidc_sub=subject).first()
    if user is None:
        if not email:
            raise AccessDenied("the identity provider sent no email address")
        if User.objects.filter(email__iexact=email).exists():
            raise AccessDenied("an account with this email already exists; ask the Admin")
        user = User(
            email=email,
            display_name=name,
            role=Role.MEMBER,
            oidc_issuer=issuer,
            oidc_sub=subject,
        )
        user.set_unusable_password()  # OIDC only
        user.save()
        created = True
    else:
        if not user.is_active:
            raise AccessDenied("this account is deactivated")
        changed: list[str] = []
        if (
            email
            and user.email != email
            and not User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists()
        ):
            user.email, changed = email, [*changed, "email"]
        if name and user.display_name != name:
            user.display_name, changed = name, [*changed, "display_name"]
        if changed:
            user.save(update_fields=changed)
        created = False

    set_context(user.pk)
    if created:
        seed_defaults(user)
    return user


def seed_defaults(user: User) -> None:
    if user.role == Role.VIEWER:
        return
    for sort, (name, visibility) in enumerate(DEFAULT_PURPOSES):
        Purpose.objects.get_or_create(
            owner=user, name=name, defaults={"default_visibility": visibility, "sort": sort}
        )


# --- Approved access requests -> an identity at the provider (auth.md §7.3, item 36) ---------
#
# Approving a request (or an allowlisted address asking) calls the configured provisioner once.
# The app's own account is never made here: it appears at the person's first sign-in, through
# `user_for_claims` like everyone else's, once the provider lets them in.


@dataclass(frozen=True)
class ProvisionRequest:
    request_id: int
    name: str
    email: str
    group: str  # the provider group that lets them in (OIDC_REQUIRED_GROUP, travel-users)


@dataclass(frozen=True)
class ProvisionResult:
    provisioner: str
    # The provider's id for what was made (an invitation or user), or "" when nothing was.
    reference: str = ""
    # The provider emails the person their setup link itself (Authentik's invitation email).
    provider_sends_invitation: bool = False


class ProvisioningError(Exception):
    """The provider refused or couldn't be reached; the request stays pending."""


class IdentityProvisioner(Protocol):
    name: str

    def provision(self, request: ProvisionRequest) -> ProvisionResult: ...


class StubProvisioner:
    """Development and tests: records the call and makes nothing. The record is an
    `accounts_auditlog` row (`provisioner.stub`, as the approving Admin) holding what the
    Authentik provisioner would send, and `calls` in this process."""

    name = "stub"
    calls: ClassVar[list[ProvisionRequest]] = []

    def provision(self, request: ProvisionRequest) -> ProvisionResult:
        from .models import AuditLog

        self.calls.append(request)
        AuditLog.objects.create(
            actor_id=current_user_id(),
            action="provisioner.stub",
            object_type="access_request",
            object_id=str(request.request_id),
            details={"name": request.name, "email": request.email, "group": request.group},
        )
        return ProvisionResult(self.name, reference=f"stub-{request.request_id}")


class ManualProvisioner:
    """Production until an Authentik API token exists (auth.md §7.2 step 6): the Admin makes
    the invitation in Authentik by hand. The approval page says so, with the name, address and
    group to use."""

    name = "manual"

    def provision(self, request: ProvisionRequest) -> ProvisionResult:  # noqa: ARG002
        return ProvisionResult(self.name)


# An Authentik provisioner (a later item, with Adam's API token) implements the same interface:
# POST /api/v3/stages/invitation/invitations/ (single use, expiring, `fixed_data` name and email,
# the enrollment flow) then .../send_email/, returning the invitation's pk as `reference` and
# `provider_sends_invitation=True`; ProvisioningError on any refusal. auth.md §7.3 lists what it
# needs.
PROVISIONERS: dict[str, type[IdentityProvisioner]] = {
    "stub": StubProvisioner,
    "manual": ManualProvisioner,
}


def get_provisioner() -> IdentityProvisioner:
    return PROVISIONERS[settings.IDENTITY_PROVISIONER]()


def current_user_id() -> int | None:
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SELECT app.user_id()")
        return cursor.fetchone()[0]
