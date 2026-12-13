"""The public request-access form (auth.md §7.3, work-order item 36): a server-rendered page,
since the SPA lives behind the login wall.

Every post answers the same thanks page, after at least `REQUEST_ACCESS_MIN_SECONDS`, whatever
happened to it: stored, an address already waiting or over its daily limit (nothing stored),
or the honeypot field filled in (nothing stored, nothing checked). It never says whether an
address is known. The answers that differ depend only on the visitor's own input or network:
a field to fix, the robot check failing, or too many posts from one address (429).

`/invite/<token>` (item 37, travel.accounts.invites) is the same form, filled in from a personal
invite; its post redeems the invite. An invite that isn't open (unknown, used, expired or
revoked: one page for all) offers the ordinary form instead. The token is in the path, so the
access log redacts it (`inv_…`, travel.core.logredact) and the page sends no Referer
(`SECURE_REFERRER_POLICY`, same-origin).
"""

from __future__ import annotations

import time

from django import forms
from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.csp import csp_override
from django.views.decorators.http import require_http_methods

from travel.core import ratelimit

from . import access, invites, turnstile

TURNSTILE_ORIGIN = "https://challenges.cloudflare.com"
# The widget's script and frame come from Cloudflare; nothing else changes (Turnstile's CSP
# guide). Only this page loads them.
TURNSTILE_CSP = {
    **settings.SECURE_CSP,
    "script-src": [*settings.SECURE_CSP["script-src"], TURNSTILE_ORIGIN],
    "frame-src": [TURNSTILE_ORIGIN],
}
HONEYPOT_FIELD = "website"


class RequestAccessForm(forms.Form):
    name = forms.CharField(max_length=150, strip=True)
    email = forms.EmailField(max_length=254)
    relationship = forms.CharField(
        max_length=150, strip=True, help_text="How you know the family, e.g. cousin, friend."
    )
    note = forms.CharField(max_length=2000, required=False, strip=True, widget=forms.Textarea)


def _page_rate() -> ratelimit.Rate:
    return ratelimit.Rate(limit=settings.LANDING_RATE_PER_IP, period=60)


def _post_rate() -> ratelimit.Rate:
    return ratelimit.Rate(limit=settings.REQUEST_ACCESS_POSTS_PER_IP, period=3600)


def _email_rate() -> ratelimit.Rate:
    return ratelimit.Rate(limit=settings.REQUEST_ACCESS_PER_EMAIL, period=86_400)


def _form_page(
    request: HttpRequest,
    form: RequestAccessForm,
    *,
    error: str = "",
    status=200,
    invite: invites.Prefill | None = None,
):
    return render(
        request,
        "request_access.html",
        {
            "form": form,
            "error": error,
            "site_key": settings.TURNSTILE_SITE_KEY,
            "honeypot": HONEYPOT_FIELD,
            "invite": invite,
            # The form posts back to where it came from: /request-access or the invite's link.
            "action": request.path,
        },
        status=status,
    )


def _invite_gone(request: HttpRequest) -> HttpResponse:
    return render(request, "invite_gone.html", status=404)


def _invite_form(prefill: invites.Prefill, data=None) -> RequestAccessForm:
    form = RequestAccessForm(
        data,
        initial={
            "name": prefill.name,
            "email": prefill.email,
            "relationship": prefill.relationship,
        },
    )
    if prefill.email:
        # The invite's address is the request's address (invites.py): shown, not editable.
        form.fields["email"].disabled = True
        form.fields["email"].help_text = "The address this invite is for."
    return form


def _thanks(request: HttpRequest, started: float) -> HttpResponse:
    """The one answer to every accepted post, no sooner than `REQUEST_ACCESS_MIN_SECONDS` after
    the post arrived. Only this answer is held: the others depend on nothing but the visitor's
    own input or network, and holding a refusal would let a flood tie up workers."""
    response = render(request, "request_access_thanks.html")
    remaining = settings.REQUEST_ACCESS_MIN_SECONDS - (time.monotonic() - started)
    if remaining > 0:
        time.sleep(remaining)
    return response


def _page_allowed(request: HttpRequest) -> HttpResponse | None:
    decision = ratelimit.hit("request-access-page", ratelimit.client_ip(request), _page_rate())
    return None if decision.allowed else ratelimit.too_many_requests(decision)


def _post_refused(request: HttpRequest, client_ip: str) -> HttpResponse | None:
    decision = ratelimit.hit("request-access-post", client_ip, _post_rate())
    if decision.allowed:
        return None
    response = render(request, "request_access_limited.html", status=429)
    response["Retry-After"] = str(decision.retry_after)
    return response


def _robot_check_failed(request, form, invite=None) -> HttpResponse:
    return _form_page(
        request,
        form,
        error="We couldn't confirm you're a person. Please try again.",
        status=400,
        invite=invite,
    )


@csp_override(TURNSTILE_CSP)
@require_http_methods(["GET", "POST"])
def request_access_view(request: HttpRequest) -> HttpResponse:
    started = time.monotonic()
    if not settings.TRAVEL_REQUEST_ACCESS:
        raise Http404
    if request.method == "GET":
        return _page_allowed(request) or _form_page(request, RequestAccessForm())

    client_ip = ratelimit.client_ip(request)
    if refused := _post_refused(request, client_ip):
        return refused
    form = RequestAccessForm(request.POST)
    if request.POST.get(HONEYPOT_FIELD):
        return _thanks(request, started)  # a bot: same answer, nothing stored or checked
    if not form.is_valid():
        return _form_page(request, form, status=400)
    if not turnstile.verify(request.POST.get(turnstile.RESPONSE_FIELD)):
        return _robot_check_failed(request, form)
    data = form.cleaned_data
    email = access.normalize_email(data["email"])
    if ratelimit.hit("request-access-email", email, _email_rate()).allowed:
        access.submit(_submission(data, email), client_ip=client_ip)
    return _thanks(request, started)


def _submission(data: dict, email: str) -> access.Submission:
    return access.Submission(
        name=data["name"], email=email, relationship=data["relationship"], note=data["note"]
    )


@csp_override(TURNSTILE_CSP)
@require_http_methods(["GET", "POST"])
def invite_view(request: HttpRequest, token: str) -> HttpResponse:
    """The request form filled in from a personal invite (auth.md §7.3). Same limits and robot
    check as the form; the invite replaces the per-address daily limit (it is single use)."""
    started = time.monotonic()
    if not settings.TRAVEL_REQUEST_ACCESS:
        raise Http404
    if request.method == "GET":
        if refused := _page_allowed(request):
            return refused
        prefill = invites.lookup(token)
        if prefill is None:
            return _invite_gone(request)
        return _form_page(request, _invite_form(prefill), invite=prefill)

    client_ip = ratelimit.client_ip(request)
    if refused := _post_refused(request, client_ip):
        return refused
    if request.POST.get(HONEYPOT_FIELD):
        return _thanks(request, started)
    prefill = invites.lookup(token)
    if prefill is None:
        return _invite_gone(request)
    form = _invite_form(prefill, request.POST)
    if not form.is_valid():
        return _form_page(request, form, status=400, invite=prefill)
    if not turnstile.verify(request.POST.get(turnstile.RESPONSE_FIELD)):
        return _robot_check_failed(request, form, invite=prefill)
    data = form.cleaned_data
    email = access.normalize_email(data["email"])
    if access.submit_invited(_submission(data, email), token, client_ip=client_ip) is None:
        return _invite_gone(request)  # used or revoked since the page was opened
    return _thanks(request, started)
