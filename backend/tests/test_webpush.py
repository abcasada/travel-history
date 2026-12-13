"""Web Push (work-order item 37, auth.md §7.5): the `webpush` channel with the push service
faked (no request leaves the test), what a push carries (decrypted here, checked for personal
data), dead subscriptions, the endpoint allowlist, the settings default and the key command.
Who may subscribe, per actor, is tests/permissions/test_push_and_invites.py."""

import base64
import json
import os
import subprocess
import sys

import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.core.management import call_command

from tests.factories import UserFactory
from tests.helpers import as_owner, load_settings, loaded
from travel.accounts import access, notify, webpush
from travel.accounts.models import AccessRequest, PushSubscription, Role
from travel.core.rls import rls_context

pytestmark = pytest.mark.django_db

ENDPOINT = "https://fcm.googleapis.com/fcm/send/SYNTHETIC-endpoint-1"


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class Browser:
    """A browser's push keys (RFC 8291), so a test can decrypt what the server sent."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = os.urandom(16)
        point = self.key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        self.p256dh = b64(point)
        self.auth_b64 = b64(self.auth)

    def decrypt(self, body: bytes) -> dict:
        import http_ece

        plain = http_ece.decrypt(
            body, private_key=self.key, auth_secret=self.auth, version="aes128gcm"
        )
        return json.loads(plain)


class FakeResponse:
    def __init__(self, status: int):
        self.status_code = status
        self.reason = "SYNTHETIC"
        self.text = "SYNTHETIC answer"
        self.headers = {}


class FakePushService:
    """Stands in for the requests session: records each post, answers `status` (per endpoint
    if a dict)."""

    def __init__(self, status=201):
        self.status = status
        self.posts: list[dict] = []
        self.max_redirects = None

    def post(self, endpoint, timeout=None, data=None, headers=None):
        self.posts.append({"endpoint": endpoint, "data": data, "headers": headers or {}})
        status = self.status.get(endpoint, 201) if isinstance(self.status, dict) else self.status
        if isinstance(status, Exception):
            raise status
        return FakeResponse(status)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to reach the network")

    monkeypatch.setattr(requests.Session, "request", refuse)


@pytest.fixture
def push_on(settings):
    settings.VAPID_PRIVATE_KEY = webpush.generate_private_key()
    settings.VAPID_SUBJECT = "https://travel.example.org"
    settings.NOTIFY_CHANNELS = ["email", "webpush"]
    settings.TRAVEL_PUBLIC_BASE_URL = "https://travel.example.org"
    return settings


@pytest.fixture
def service(monkeypatch):
    fake = FakePushService()
    monkeypatch.setattr(webpush, "_session", lambda: fake)
    return fake


@pytest.fixture
def admin(db):
    with as_owner():
        return UserFactory(role=Role.ADMIN, email="admin@example.test")


def subscribe(user, endpoint=ENDPOINT, browser=None) -> tuple[PushSubscription, Browser]:
    browser = browser or Browser()
    with as_owner():
        row = PushSubscription.objects.create(
            user=user, endpoint=endpoint, p256dh=browser.p256dh, auth=browser.auth_b64
        )
    return row, browser


def send(user_id: int, message: notify.Message) -> bool:
    with rls_context(user_id):
        return webpush.WebPushChannel().send(user_id, message)


# --- The channel --------------------------------------------------------------------------


def test_a_push_is_encrypted_to_the_browser_and_signed(push_on, service, admin):
    row, browser = subscribe(admin)
    message = notify.Message(
        subject="Travel History: a new request to join", body="x", path="/app/a"
    )
    assert send(admin.pk, message) is True
    (sent,) = service.posts
    assert sent["endpoint"] == ENDPOINT
    headers = {k.lower(): str(v) for k, v in sent["headers"].items()}
    assert headers["content-encoding"] == "aes128gcm"
    assert headers["ttl"] == "86400" and headers["urgency"] == "high"
    assert headers["authorization"].startswith("vapid t=")
    assert f"k={webpush.public_key()}" in headers["authorization"]
    assert browser.decrypt(sent["data"]) == {
        "title": "Travel History",
        "body": "A new request to join",
        "path": "/app/a",
        "tag": "/app/a",
    }
    with as_owner():
        row.refresh_from_db()
    assert row.last_success_at is not None and row.failures == 0


def test_the_vapid_token_names_the_site_never_a_person(push_on, service, admin):
    subscribe(admin)
    send(admin.pk, notify.Message(subject="s", body="b", path="/app/"))
    headers = {k.lower(): v for k, v in service.posts[0]["headers"].items()}
    token = headers["authorization"].split("t=")[1].split(",")[0]
    claims = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=="))
    assert claims["sub"] == "https://travel.example.org"
    assert claims["aud"] == "https://fcm.googleapis.com"
    assert "admin@example.test" not in json.dumps(claims)


def test_a_new_request_reaches_the_admins_browser_without_personal_data(
    push_on, service, admin, mailoutbox
):
    _row, browser = subscribe(admin)
    with as_owner():
        request = AccessRequest.objects.create(
            name="Synthetic Requester",
            email="requester@example.test",
            relationship="SYNTHETIC cousin",
            note="SYNTHETIC note",
        )
    assert access.process_new(request.pk, None) == "notified 1"
    (sent,) = service.posts
    pushed = json.dumps(browser.decrypt(sent["data"]))
    for personal in ("Synthetic Requester", "requester@example.test", "cousin", "note"):
        assert personal not in pushed
    assert json.loads(pushed)["path"] == f"/app/admin/requests/{request.pk}"
    assert len(mailoutbox) == 1  # email still goes out in parallel


@pytest.mark.parametrize("status", [404, 410])
def test_a_gone_subscription_is_removed(push_on, service, admin, status):
    gone, _ = subscribe(admin)
    kept, _ = subscribe(admin, endpoint="https://updates.push.services.mozilla.com/wpush/v2/SYN")
    service.status = {ENDPOINT: status}
    assert send(admin.pk, notify.Message(subject="s", body="", path="/app/")) is True
    with as_owner():
        assert not PushSubscription.objects.filter(pk=gone.pk).exists()
        assert PushSubscription.objects.filter(pk=kept.pk).exists()


@pytest.mark.parametrize("failure", [500, 429, requests.ConnectionError("SYNTHETIC")])
def test_other_failures_are_counted_and_kept(push_on, service, admin, failure, caplog):
    row, _ = subscribe(admin)
    service.status = failure
    assert send(admin.pk, notify.Message(subject="s", body="", path="/app/")) is False
    with as_owner():
        row.refresh_from_db()
    assert row.failures == 1
    # Never the endpoint (a capability URL) or the service's answer in the log.
    assert "SYNTHETIC-endpoint" not in caplog.text and "SYNTHETIC answer" not in caplog.text


def test_an_endpoint_outside_the_push_services_is_never_posted_to(push_on, service, admin):
    """A row that got past the API's check some other way (the owner role): dropped unsent."""
    row, _ = subscribe(admin, endpoint="https://db.internal/steal")
    assert send(admin.pk, notify.Message(subject="s", body="", path="/app/")) is False
    assert service.posts == []
    with as_owner():
        assert not PushSubscription.objects.filter(pk=row.pk).exists()


def test_the_channel_reads_only_the_accounts_own_subscriptions(push_on, service, admin):
    with as_owner():
        other = UserFactory(email="other@example.test")
    subscribe(other)
    # As the Admin: row-level security hides the other account's subscription.
    assert send(admin.pk, notify.Message(subject="s", body="", path="/app/")) is False
    assert service.posts == []
    # And the channel is never asked for another account inside the wrong context.
    with rls_context(admin.pk):
        assert webpush.WebPushChannel().send(other.pk, notify.Message("s", "", "/app/")) is False
    assert service.posts == []


def test_without_a_key_nothing_is_sent(settings, service, admin):
    settings.VAPID_PRIVATE_KEY = ""
    subscribe(admin)
    assert send(admin.pk, notify.Message(subject="s", body="", path="/app/")) is False
    assert webpush.available() is False and service.posts == []
    settings.VAPID_PRIVATE_KEY = "not-a-key"
    settings.NOTIFY_CHANNELS = ["email", "webpush"]
    assert webpush.public_key() is None and webpush.available() is False


def test_redirects_are_not_followed():
    session = webpush._session()
    assert session.max_redirects == 0 and session.trust_env is False


# --- Checks on what a browser sends -------------------------------------------------------


@pytest.mark.parametrize(
    ("endpoint", "allowed"),
    [
        ("https://fcm.googleapis.com/fcm/send/abc", True),
        ("https://updates.push.services.mozilla.com/wpush/v2/abc", True),
        ("https://web.push.apple.com/QGx", True),
        ("https://wns2-by3p.notify.windows.com/w/?token=abc", True),
        ("http://fcm.googleapis.com/fcm/send/abc", False),
        ("https://fcm.googleapis.com:8443/fcm/send/abc", False),
        ("https://user:pw@fcm.googleapis.com/fcm/send/abc", False),
        ("https://evilfcm.googleapis.com.example.org/x", False),
        ("https://push.apple.com.example.org/x", False),
        ("https://localhost/x", False),
        ("https://10.0.0.1/x", False),
        ("https://[::1]/x", False),
        ("not a url", False),
    ],
)
def test_endpoint_allowlist(endpoint, allowed):
    assert webpush.endpoint_allowed(endpoint) is allowed


def test_browser_keys_are_checked():
    browser = Browser()
    assert webpush.keys_valid(browser.p256dh, browser.auth_b64)
    assert not webpush.keys_valid(browser.p256dh[:-4], browser.auth_b64)
    assert not webpush.keys_valid(browser.p256dh, b64(b"short"))
    assert not webpush.keys_valid("!!!", browser.auth_b64)


# --- Settings and the key command ---------------------------------------------------------


def test_webpush_is_on_by_default_only_with_a_key():
    names = ["NOTIFY_CHANNELS", "VAPID_SUBJECT"]
    base = {"VAPID_PRIVATE_KEY": "", "VAPID_SUBJECT": "", "NOTIFY_CHANNELS": ""}
    from tests.test_production import PROD_ENV

    prod = loaded(load_settings({**PROD_ENV, **base}, names))
    assert prod["NOTIFY_CHANNELS"] == ["email"]
    key = webpush.generate_private_key()
    site = {"TRAVEL_PUBLIC_BASE_URL": "https://travel.example.org"}
    prod_key = loaded(load_settings({**PROD_ENV, **base, **site, "VAPID_PRIVATE_KEY": key}, names))
    assert prod_key["NOTIFY_CHANNELS"] == ["email", "webpush"]
    assert prod_key["VAPID_SUBJECT"] == "https://travel.example.org"
    dev = loaded(load_settings({**base, "TRAVEL_PUBLIC_BASE_URL": "http://localhost:8780"}, names))
    assert dev == {"NOTIFY_CHANNELS": ["email"], "VAPID_SUBJECT": "mailto:noreply@example.com"}
    chosen = loaded(load_settings({**base, "NOTIFY_CHANNELS": "email"}, names))
    assert chosen["NOTIFY_CHANNELS"] == ["email"]


def test_the_key_command_prints_a_working_key(settings, capsys):
    call_command("vapid_keys")
    line = capsys.readouterr().out.strip()
    assert line.startswith("VAPID_PRIVATE_KEY=")
    settings.VAPID_PRIVATE_KEY = line.split("=", 1)[1]
    call_command("vapid_keys", "--public")
    public = capsys.readouterr().out.strip()
    assert public == webpush.public_key()
    raw = base64.urlsafe_b64decode(public + "=")
    assert len(raw) == 65 and raw[0] == 4


def test_invite_tokens_are_redacted_from_every_log_line():
    from travel.core.logredact import redact

    line = '"GET /invite/inv_SYNTHETICtoken-abc_123 HTTP/1.1" 200'
    assert redact(line) == '"GET /invite/inv_[redacted] HTTP/1.1" 200'


def test_gunicorns_access_log_redacts_the_path():
    """The access log line is written by gunicorn, outside Django's formatters."""
    script = (
        "from types import SimpleNamespace as N\n"
        "from config.gunicorn_logger import RedactingLogger\n"
        "from gunicorn.config import Config\n"
        "log = RedactingLogger(Config())\n"
        "req = N(method='GET', path='/invite/inv_SYNTHETICsecret123', query='', "
        "uri='/invite/inv_SYNTHETICsecret123', version=(1, 1), headers=[])\n"
        "resp = N(status='200 OK', response_length=10, sent=10, headers=[])\n"
        "import datetime\n"
        "atoms = log.atoms(resp, req, {'RAW_URI': req.uri, 'PATH_INFO': req.path, "
        "'REQUEST_METHOD': 'GET', 'SERVER_PROTOCOL': 'HTTP/1.1', 'REMOTE_ADDR': '127.0.0.1'}, "
        "datetime.timedelta(seconds=0))\n"
        "print(atoms['U'], atoms['r'])\n"
    )
    out = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, "-c", script], capture_output=True, text=True, check=True
    ).stdout
    assert "SYNTHETICsecret" not in out and out.count("inv_[redacted]") == 2
