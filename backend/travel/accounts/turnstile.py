"""Cloudflare Turnstile, checked on the server (auth.md §7.3, work-order item 36).

The request-access form carries the widget's token (`cf-turnstile-response`); the server asks
Cloudflare's siteverify endpoint whether it is genuine. Only the secret and the token are sent:
not the visitor's address, which the API accepts but doesn't need (rule 13).

Cloudflare documents test keys that always pass, always fail, or answer "already spent". With a
test secret the answer is computed here, as Cloudflare would give it, without a network call:
development, lanes and tests never reach Cloudflare's API, and production refuses the test keys
(`travel.core.exposure.request_access_problems`). The test site key's widget fills in the dummy
token below, the only one test secrets accept.
"""

from __future__ import annotations

import logging

import requests
from django.conf import settings

from travel.core.exposure import TURNSTILE_TEST_SECRETS

log = logging.getLogger(__name__)

VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
# The field the widget adds to the form.
RESPONSE_FIELD = "cf-turnstile-response"
# What the test site keys' widget produces; test secrets accept only this token.
DUMMY_TOKEN = "XXXX.DUMMY.TOKEN.XXXX"  # noqa: S105 - Cloudflare's public test value
ALWAYS_PASS_SECRET = "1x0000000000000000000000000000000AA"  # noqa: S105 - public test value
# Cloudflare's tokens are at most 2,048 characters.
MAX_TOKEN_LENGTH = 2048


def verify(token: str | None) -> bool:
    """True if Cloudflare vouches for this widget token. Anything else, including Cloudflare
    being unreachable, is False: the form fails closed and asks the visitor to try again."""
    if not token or len(token) > MAX_TOKEN_LENGTH:
        return False
    secret = settings.TURNSTILE_SECRET_KEY
    if secret in TURNSTILE_TEST_SECRETS:
        return secret == ALWAYS_PASS_SECRET and token == DUMMY_TOKEN
    try:
        response = requests.post(
            VERIFY_URL,
            data={"secret": secret, "response": token},
            timeout=settings.TURNSTILE_TIMEOUT,
        )
        response.raise_for_status()
        result = response.json()
    except (requests.RequestException, ValueError) as error:
        # The exception's class only: its message could quote the request.
        log.warning("turnstile: siteverify failed (%s)", type(error).__name__)
        return False
    if not isinstance(result, dict) or result.get("success") is not True:
        return False
    # A token solved on another site that uses the same keys doesn't count (Cloudflare's own
    # advice: check the hostname the widget ran on).
    expected = settings.TRAVEL_CANONICAL_HOST
    return not expected or result.get("hostname") == expected
