"""The companion app's upload tokens (work-order item 32b, D-290; matrix §6.3 "Upload tokens").

    GET  /api/v1/upload-tokens               own tokens (never the token itself)
    POST /api/v1/upload-tokens               new token: shown once, with a pairing link and QR;
                                             `imports: true` adds Timeline uploads (D-430)
    POST /api/v1/upload-tokens/{id}/revoke   final; the companion gets 401 from then on, and its
                                             uploads still on their way stop

Members and the Admin manage their own tokens; Viewers can list theirs (left from when they
were Members; they upload nothing) but not create or revoke; nobody sees anyone else's,
including the Admin. Row-level security enforces the same (accounts migration 0006). An upload
token can't call these: they take a browser session (or the companion's OIDC sign-in).
"""

import datetime as dt
from typing import Annotated
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpRequest
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from ninja import Router, Schema, Status
from ninja.errors import HttpError
from pydantic import StringConstraints

from travel.core import policy
from travel.history import uploads as history_uploads
from travel.media import uploads
from travel.tracking.setup import qr_data_uri

from . import upload_tokens
from .models import UploadToken, default_upload_scopes

router = Router(tags=["upload-tokens"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
# The companion app's link for pairing (its package name, as for its OIDC redirect, §19.1).
PAIR_LINK = "com.adamcasada.travel:/pair"


class UploadTokenOut(Schema):
    id: int
    name: str
    # photos; trips_read (the companion's trip picker, D-390); imports (Timeline uploads, D-430)
    scopes: list[str]
    token_prefix: str
    created_at: dt.datetime
    last_used_at: dt.datetime | None
    revoked_at: dt.datetime | None


class UploadTokenIn(Schema):
    name: Name
    # Also Timeline and GPX uploads (scope `imports`, D-430): the account's whole location
    # history, so never by default.
    imports: bool = False


class UploadTokenCreatedOut(Schema):
    device: UploadTokenOut
    token: str  # the only time it is ever shown
    server: str  # the address the companion talks to
    pair_link: str  # server and token, for the companion to open or scan
    pair_qr: str  # SVG data URI of `pair_link`


def server_url(request: HttpRequest) -> str:
    return request.build_absolute_uri("/").rstrip("/")


@router.get("/upload-tokens", response=list[UploadTokenOut], operation_id="listUploadTokens")
def list_upload_tokens(request):
    if not policy.can_list_upload_tokens(request.user):
        raise HttpError(403, "no access")
    return UploadToken.objects.filter(user_id=request.user.pk).order_by("-created_at", "-id")


@router.post(
    "/upload-tokens", response={201: UploadTokenCreatedOut}, operation_id="createUploadToken"
)
@sensitive_variables()
def create_upload_token(request, payload: UploadTokenIn):
    user = request.user
    if not policy.can_create_upload_token(user):
        raise HttpError(403, "your role cannot add photos")
    live = UploadToken.objects.filter(user_id=user.pk, revoked_at__isnull=True).count()
    if live >= settings.UPLOAD_TOKEN_MAX_PER_USER:
        raise HttpError(409, "too many active upload tokens; revoke one you no longer use")
    new = upload_tokens.generate()
    scopes = default_upload_scopes()
    if payload.imports:
        if not policy.can_import(user):
            raise HttpError(403, "your role cannot import data")
        scopes.append(UploadToken.Scope.IMPORTS)
    device = UploadToken.objects.create(
        user=user,
        name=payload.name,
        scopes=scopes,
        token_prefix=new.display_prefix,
        token_hash=new.token_hash,
    )
    server = server_url(request)
    link = f"{PAIR_LINK}?{urlencode({'server': server, 'token': new.secret})}"
    return Status(
        201,
        {
            "device": device,
            "token": new.secret,
            "server": server,
            "pair_link": link,
            "pair_qr": qr_data_uri(link),
        },
    )


@router.post(
    "/upload-tokens/{token_id}/revoke",
    response=UploadTokenOut,
    operation_id="revokeUploadToken",
)
def revoke_upload_token(request, token_id: int):
    device = UploadToken.objects.filter(pk=token_id, user_id=request.user.pk).first()
    if device is None:
        raise HttpError(404, "not found")
    if not policy.can_revoke_upload_token(request.user, device):
        raise HttpError(403, "your role cannot revoke tokens")
    if device.revoked_at is None:
        device.revoked_at = timezone.now()
        device.save(update_fields=["revoked_at"])
    uploads.stop_token_uploads(device)
    history_uploads.stop_token_imports(device)
    return device
