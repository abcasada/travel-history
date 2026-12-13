"""The Admin's side of request access (auth.md §7.3, work-order item 36; matrix §6.3 "Access
requests, allowlist, invites, roles"):

    GET    /api/v1/admin/session                     whether the last sign-in is fresh enough
    GET    /api/v1/admin/access-requests?status=     newest first
    GET    /api/v1/admin/access-requests/{id}
    POST   /api/v1/admin/access-requests/{id}/approve    fresh sign-in; provisions, emails them
    POST   /api/v1/admin/access-requests/{id}/reject     fresh sign-in
    GET    /api/v1/admin/allowlist
    POST   /api/v1/admin/allowlist                   fresh sign-in (it approves in advance)
    DELETE /api/v1/admin/allowlist/{id}
    GET    /api/v1/admin/users                       every account (for linking new ones)
    PUT    /api/v1/admin/users/{id}/person           fresh sign-in; link to an existing person
    GET    /api/v1/admin/invites                     personal invite links (item 37)
    POST   /api/v1/admin/invites                     fresh sign-in (it approves in advance);
                                                     the link and its QR code, shown once
    DELETE /api/v1/admin/invites/{id}                revoke an unused invite

The Admin only (`policy.can_manage_access`); everyone else 403, and row-level security shows
them none of these rows anyway. A browser session only: the "fresh sign-in" is the session's
`auth_at` (`/auth/reauth`, `prompt=login`, the provider's `auth_time` at most
`REAUTH_MAX_AGE` old), which a bearer token doesn't have. Nothing acts on GET.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Annotated

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.views.decorators.debug import sensitive_variables
from ninja import Field, Router, Schema, Status
from ninja.errors import HttpError
from pydantic import AfterValidator, StringConstraints

from travel.core import policy
from travel.core.api_auth import BrowserSession
from travel.tracking.setup import qr_data_uri

from . import access, invites
from .models import AccessRequest, AllowlistEntry, Invite, Person, User, UserDirectory
from .provisioning import ProvisioningError

router = Router(tags=["admin"], auth=BrowserSession())

# The SPA shows "sign in again" on this exact sentence (frontend/src/admin/reauth.ts).
REAUTH_DETAIL = "confirm it's you: sign in again first"


def _require_admin(request) -> None:
    if not policy.can_manage_access(request.user):
        raise HttpError(403, "only the Admin")


def fresh_until(request) -> dt.datetime | None:
    auth_at = request.session.get("auth_at")
    if not isinstance(auth_at, int):
        return None
    until = dt.datetime.fromtimestamp(auth_at + settings.REAUTH_MAX_AGE, tz=dt.UTC)
    return until if until > dt.datetime.now(dt.UTC) else None


def _require_fresh_sign_in(request) -> None:
    from .views import has_recent_auth

    if not has_recent_auth(request):
        raise HttpError(403, REAUTH_DETAIL)


class AdminSessionOut(Schema):
    fresh_until: dt.datetime | None = Field(
        description="until when approvals work without signing in again; null: sign in first"
    )
    reauth_max_age: int
    request_access: bool = Field(
        description="the public form and invite links are on (TRAVEL_REQUEST_ACCESS)"
    )


class AccessRequestOut(Schema):
    id: int
    name: str
    email: str
    relationship: str
    note: str
    status: str
    created_at: dt.datetime
    decided_at: dt.datetime | None
    decided_by: str | None = Field(description="the deciding Admin's name")
    decision_source: str = Field(description="admin or allowlist; empty while pending")
    provisioner: str = Field(description="stub, manual; empty while pending")
    idp_reference: str = Field(description="the provider's id for what was made, if anything")
    has_account: bool = Field(description="an account with this email exists already")
    same_email_requests: int = Field(description="other requests from the same address")


class AllowlistEntryOut(Schema):
    id: int
    email: str
    note: str
    created_at: dt.datetime
    created_by: str | None


def _email(value: str) -> str:
    try:
        validate_email(value)
    except ValidationError as error:
        raise ValueError("not an email address") from error
    return value


Email = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=254), AfterValidator(_email)
]
# Schema names come from class names; the model's Status would clash with others.
AccessRequestStatus = StrEnum(
    "AccessRequestStatus", [(v.upper(), v) for v in AccessRequest.Status.values]
)


class AllowlistEntryIn(Schema):
    email: Email
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] = ""


class AdminAccountOut(Schema):
    id: int
    display_name: str
    email: str
    role: str
    is_active: bool
    created_at: dt.datetime
    person_id: int | None
    person_name: str | None


class AccountPersonIn(Schema):
    person_id: int


def _names(user_ids) -> dict[int, str]:
    return dict(
        UserDirectory.objects.filter(pk__in=[u for u in user_ids if u]).values_list(
            "pk", "display_name"
        )
    )


def _requests_out(requests: list[AccessRequest]) -> list[dict]:
    emails = {r.email for r in requests}
    with_account = {
        e.lower() for e in User.objects.filter(email__in=emails).values_list("email", flat=True)
    }
    counts: dict[str, int] = {}
    for email in AccessRequest.objects.filter(email__in=emails).values_list("email", flat=True):
        counts[email] = counts.get(email, 0) + 1
    names = _names({r.decided_by_id for r in requests})
    return [
        {
            "id": r.pk,
            "name": r.name,
            "email": r.email,
            "relationship": r.relationship,
            "note": r.note,
            "status": r.status,
            "created_at": r.created_at,
            "decided_at": r.decided_at,
            "decided_by": names.get(r.decided_by_id),
            "decision_source": r.decision_source,
            "provisioner": r.provisioner,
            "idp_reference": r.idp_user_id,
            "has_account": r.email.lower() in with_account,
            "same_email_requests": counts.get(r.email, 1) - 1,
        }
        for r in requests
    ]


def _get_request(request_id: int) -> AccessRequest:
    found = AccessRequest.objects.filter(pk=request_id).first()
    if found is None:
        raise HttpError(404, "not found")
    return found


@router.get("/admin/session", response=AdminSessionOut, operation_id="getAdminSession")
def admin_session(request):
    _require_admin(request)
    return {
        "fresh_until": fresh_until(request),
        "reauth_max_age": settings.REAUTH_MAX_AGE,
        "request_access": settings.TRAVEL_REQUEST_ACCESS,
    }


@router.get(
    "/admin/access-requests", response=list[AccessRequestOut], operation_id="listAccessRequests"
)
def list_access_requests(request, status: AccessRequestStatus | None = None):
    _require_admin(request)
    rows = AccessRequest.objects.order_by("-created_at", "-id")
    if status:
        rows = rows.filter(status=status)
    return _requests_out(list(rows[:500]))


@router.get(
    "/admin/access-requests/{request_id}",
    response=AccessRequestOut,
    operation_id="getAccessRequest",
)
def get_access_request(request, request_id: int):
    _require_admin(request)
    return _requests_out([_get_request(request_id)])[0]


@router.post(
    "/admin/access-requests/{request_id}/approve",
    response=AccessRequestOut,
    operation_id="approveAccessRequest",
)
def approve_access_request(request, request_id: int):
    _require_admin(request)
    _require_fresh_sign_in(request)
    found = _get_request(request_id)
    try:
        access.approve(found, request.user.pk, source=AccessRequest.Source.ADMIN)
    except access.NotPending as error:
        raise HttpError(409, "this request was decided already") from error
    except ProvisioningError as error:
        raise HttpError(502, "the sign-in provider refused; nothing was changed") from error
    return _requests_out([found])[0]


@router.post(
    "/admin/access-requests/{request_id}/reject",
    response=AccessRequestOut,
    operation_id="rejectAccessRequest",
)
def reject_access_request(request, request_id: int):
    _require_admin(request)
    _require_fresh_sign_in(request)
    found = _get_request(request_id)
    try:
        access.reject(found, request.user.pk)
    except access.NotPending as error:
        raise HttpError(409, "this request was decided already") from error
    return _requests_out([found])[0]


def _allowlist_out(entries: list[AllowlistEntry]) -> list[dict]:
    names = _names({e.created_by_id for e in entries})
    return [
        {
            "id": e.pk,
            "email": e.email,
            "note": e.note,
            "created_at": e.created_at,
            "created_by": names.get(e.created_by_id),
        }
        for e in entries
    ]


@router.get("/admin/allowlist", response=list[AllowlistEntryOut], operation_id="listAllowlist")
def list_allowlist(request):
    _require_admin(request)
    return _allowlist_out(list(AllowlistEntry.objects.order_by("email")))


@router.post(
    "/admin/allowlist", response={201: AllowlistEntryOut}, operation_id="addAllowlistEntry"
)
def add_allowlist_entry(request, payload: AllowlistEntryIn):
    _require_admin(request)
    _require_fresh_sign_in(request)
    try:
        entry = access.add_to_allowlist(request.user.pk, payload.email, payload.note)
    except access.Conflict as error:
        raise HttpError(409, str(error)) from error
    return Status(201, _allowlist_out([entry])[0])


@router.delete(
    "/admin/allowlist/{entry_id}", response={204: None}, operation_id="removeAllowlistEntry"
)
def remove_allowlist_entry(request, entry_id: int):
    _require_admin(request)
    entry = AllowlistEntry.objects.filter(pk=entry_id).first()
    if entry is None:
        raise HttpError(404, "not found")
    access.remove_from_allowlist(request.user.pk, entry)
    return Status(204, None)


def _accounts_out(accounts: list[User]) -> list[dict]:
    people = dict(
        Person.objects.filter(pk__in=[a.person_id for a in accounts if a.person_id]).values_list(
            "pk", "display_name"
        )
    )
    return [
        {
            "id": a.pk,
            "display_name": a.display_name,
            "email": a.email,
            "role": a.role,
            "is_active": a.is_active,
            "created_at": a.created_at,
            "person_id": a.person_id,
            "person_name": people.get(a.person_id),
        }
        for a in accounts
    ]


@router.get("/admin/users", response=list[AdminAccountOut], operation_id="listAdminAccounts")
def list_accounts(request):
    _require_admin(request)
    return _accounts_out(list(User.objects.order_by("-created_at", "-id")))


@router.put(
    "/admin/users/{user_id}/person", response=AdminAccountOut, operation_id="linkAccountPerson"
)
def link_account_person(request, user_id: int, payload: AccountPersonIn):
    _require_admin(request)
    _require_fresh_sign_in(request)
    account = User.objects.filter(pk=user_id).first()
    person = Person.objects.filter(pk=payload.person_id).first()
    if account is None:
        raise HttpError(404, "not found")
    if person is None or not policy.can_link_account_to_person(request.user, account, person):
        raise HttpError(422, "unknown person")
    try:
        account = access.link_account(request.user.pk, account, person)
    except access.Conflict as error:
        raise HttpError(409, str(error)) from error
    return _accounts_out([account])[0]


# --- Personal invites (item 37) ------------------------------------------------------------


class InviteOut(Schema):
    id: int
    name: str
    email: str
    relationship: str
    status: str = Field(description="open, used or expired")
    created_at: dt.datetime
    created_by: str | None
    expires_at: dt.datetime
    used_at: dt.datetime | None
    request_id: int | None = Field(description="the request it was used for")


class InviteIn(Schema):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    email: Email | None = None
    relationship: Annotated[str, StringConstraints(strip_whitespace=True, max_length=150)] = ""
    days: int = Field(default=14, ge=1, description="how long the link works (at most 60 days)")


class InviteCreatedOut(Schema):
    invite: InviteOut
    url: str = Field(description="the link; shown only now, it can't be shown again")
    qr: str = Field(description="SVG data URI of the link")


def _invites_out(rows: list[Invite]) -> list[dict]:
    names = _names({i.created_by_id for i in rows})
    used_for = dict(
        AccessRequest.objects.filter(invite_id__in=[i.pk for i in rows]).values_list(
            "invite_id", "pk"
        )
    )
    return [
        {
            "id": i.pk,
            "name": i.name,
            "email": i.email,
            "relationship": i.relationship,
            "status": invites.status(i),
            "created_at": i.created_at,
            "created_by": names.get(i.created_by_id),
            "expires_at": i.expires_at,
            "used_at": i.used_at,
            "request_id": used_for.get(i.pk),
        }
        for i in rows
    ]


def _invite_url(request, path: str) -> str:
    """`TRAVEL_PUBLIC_BASE_URL` (the link goes to someone outside); the address this page was
    opened at only when that is unset."""
    base = settings.TRAVEL_PUBLIC_BASE_URL or request.build_absolute_uri("/").rstrip("/")
    return f"{base}{path}"


@router.get("/admin/invites", response=list[InviteOut], operation_id="listInvites")
def list_invites(request):
    _require_admin(request)
    return _invites_out(list(Invite.objects.order_by("-created_at", "-id")[:500]))


@router.post("/admin/invites", response={201: InviteCreatedOut}, operation_id="createInvite")
def create_invite(request, payload: InviteIn):
    _require_admin(request)
    _require_fresh_sign_in(request)
    if payload.days > settings.INVITE_MAX_DAYS:
        raise HttpError(422, f"an invite works for at most {settings.INVITE_MAX_DAYS} days")
    return Status(201, _new_invite(request, payload))


@sensitive_variables()  # the link carries the token (error reports leave it out)
def _new_invite(request, payload: InviteIn) -> dict:
    new = invites.create(
        request.user.pk,
        name=payload.name,
        email=payload.email or "",
        relationship=payload.relationship,
        days=payload.days,
    )
    url = _invite_url(request, new.path)
    return {"invite": _invites_out([new.invite])[0], "url": url, "qr": qr_data_uri(url)}


@router.delete("/admin/invites/{invite_id}", response={204: None}, operation_id="revokeInvite")
def revoke_invite(request, invite_id: int):
    _require_admin(request)
    invite = Invite.objects.filter(pk=invite_id).first()
    if invite is None:
        raise HttpError(404, "not found")
    try:
        invites.revoke(request.user.pk, invite)
    except invites.Used as error:
        raise HttpError(409, "this invite was used; it stays on the list") from error
    return Status(204, None)
