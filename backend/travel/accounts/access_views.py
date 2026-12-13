"""The public request-access form (auth.md §7.3, work-order item 36): a server-rendered page,
since the SPA lives behind the login wall.

Every post answers the same thanks page, after at least `REQUEST_ACCESS_MIN_SECONDS`, whatever
happened to it: stored, an address already waiting or over its daily limit (nothing stored),
or the honeypot field filled in (nothing stored, nothing checked). It never says whether an
address is known. The answers that differ depend only on the visitor's own input or network:
a field to fix, the robot check failing, or too many posts from one address (429).
"""

from __future__ import annotations

import time
from functools import wraps

from django import forms
from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.csp import csp_override
from django.views.decorators.http import require_http_methods

from travel.core import ratelimit

from . import access, turnstile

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


def at_least(seconds_setting: str):
    """Answer no sooner than the setting's number of seconds after the request arrived."""

    def decorator(view):
        @wraps(view)
        def wrapper(request: HttpRequest, *args, **kwargs):
            started = time.monotonic()
            response = view(request, *args, **kwargs)
            if request.method == "POST":
                remaining = getattr(settings, seconds_setting) - (time.monotonic() - started)
                if remaining > 0:
                    time.sleep(remaining)
            return response

        return wrapper

    return decorator


def _form_page(request: HttpRequest, form: RequestAccessForm, *, error: str = "", status=200):
    return render(
        request,
        "request_access.html",
        {
            "form": form,
            "error": error,
            "site_key": settings.TURNSTILE_SITE_KEY,
            "honeypot": HONEYPOT_FIELD,
        },
        status=status,
    )


def _thanks(request: HttpRequest) -> HttpResponse:
    return render(request, "request_access_thanks.html")


@csp_override(TURNSTILE_CSP)
@require_http_methods(["GET", "POST"])
@at_least("REQUEST_ACCESS_MIN_SECONDS")
def request_access_view(request: HttpRequest) -> HttpResponse:
    if not settings.TRAVEL_REQUEST_ACCESS:
        raise Http404
    if request.method == "GET":
        decision = ratelimit.hit("request-access-page", ratelimit.client_ip(request), _page_rate())
        if not decision.allowed:
            return ratelimit.too_many_requests(decision)
        return _form_page(request, RequestAccessForm())

    client_ip = ratelimit.client_ip(request)
    decision = ratelimit.hit("request-access-post", client_ip, _post_rate())
    if not decision.allowed:
        response = render(request, "request_access_limited.html", status=429)
        response["Retry-After"] = str(decision.retry_after)
        return response
    form = RequestAccessForm(request.POST)
    if request.POST.get(HONEYPOT_FIELD):
        return _thanks(request)  # a bot: same answer, nothing stored or checked
    if not form.is_valid():
        return _form_page(request, form, status=400)
    if not turnstile.verify(request.POST.get(turnstile.RESPONSE_FIELD)):
        return _form_page(
            request,
            form,
            error="We couldn't confirm you're a person. Please try again.",
            status=400,
        )
    data = form.cleaned_data
    email = access.normalize_email(data["email"])
    if ratelimit.hit("request-access-email", email, _email_rate()).allowed:
        access.submit(
            access.Submission(
                name=data["name"],
                email=email,
                relationship=data["relationship"],
                note=data["note"],
            ),
            client_ip=client_ip,
        )
    return _thanks(request)
