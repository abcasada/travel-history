"""The self-hosted basemap (item 46c, D-480): the fetch command's size guard, the PMTiles header
reader, the asset allowlist, and serving with HTTP range requests (content type, partial
content, conditional requests, login wall, no way out of the directory)."""

import io
import json
import struct
import tarfile

import pytest
from django.core.management import call_command

from tests.factories import UserFactory
from tests.helpers import as_owner
from travel.geo import basemap

# A synthetic PMTiles v3 header, then filler: enough for the reader and the range server (no
# real tile data is needed to test either).
SYNTHETIC = b"SYNTHETIC"


def header_bytes(*, min_zoom=0, max_zoom=15, bounds=(-102.05, 36.99, -94.59, 40.0), tile_type=1):
    raw = bytearray(basemap.HEADER_BYTES)
    raw[0:7] = b"PMTiles"
    raw[7] = 3
    raw[98] = 2  # gzip
    raw[99] = tile_type
    raw[100] = min_zoom
    raw[101] = max_zoom
    struct.pack_into("<iiii", raw, 102, *(round(v * 1e7) for v in bounds))
    return bytes(raw)


def archive_bytes(**kwargs) -> bytes:
    body = bytes(i % 251 for i in range(5000))
    return header_bytes(**kwargs) + SYNTHETIC + body


@pytest.fixture
def basemap_dir(tmp_path, settings):
    root = tmp_path / "basemap"
    root.mkdir()
    settings.BASEMAP_DIR = root
    settings.BASEMAP_SELF_HOSTED = True
    return root


def install_assets(root):
    glyphs = root / "assets" / "fonts" / basemap.FONT_STACKS[0]
    glyphs.mkdir(parents=True)
    (glyphs / "0-255.pbf").write_bytes(b"\x0a\x02glyphs")
    sprites = root / "assets" / "sprites" / "v4"
    sprites.mkdir(parents=True)
    (sprites / "light.json").write_text("{}")
    (sprites / "light.png").write_bytes(b"\x89PNG")


@pytest.fixture
def installed(basemap_dir):
    (basemap_dir / "region.pmtiles").write_bytes(archive_bytes())
    (basemap_dir / "region.json").write_text(json.dumps({"name": "kansas", "build": "20261213"}))
    install_assets(basemap_dir)
    return basemap_dir


@pytest.fixture
def member(client):
    with as_owner():
        user = UserFactory()
        client.force_login(user)
    return client


# --- The size guard ------------------------------------------------------------------------------

DRY_RUN = (
    "2026/12/14 22:00:28 extract.go:606: Completed in 3.7s with 4 download threads.\n"
    "2026/12/14 22:00:28 extract.go:612: Extract transferred 279 MB (overfetch 0.05) "
    "for an archive size of 265 MB\n"
)


def test_the_dry_run_size_is_read_in_bytes():
    assert basemap.parse_extract_size(DRY_RUN) == 265_000_000
    assert basemap.parse_extract_size("for an archive size of 1.9 GB") == 1_900_000_000
    assert basemap.parse_extract_size("for an archive size of 8.3 kB") == 8_300
    with pytest.raises(basemap.BasemapError):
        basemap.parse_extract_size("nothing useful here")


def test_a_download_above_the_limit_is_refused_unless_allowed():
    big = 4_300_000_000  # lower 48 states to zoom 13
    basemap.check_size(265_000_000, max_bytes=basemap.DEFAULT_MAX_BYTES, allow_large=False)
    with pytest.raises(basemap.GuardError, match="--allow-large"):
        basemap.check_size(big, max_bytes=basemap.DEFAULT_MAX_BYTES, allow_large=False)
    basemap.check_size(
        big, max_bytes=basemap.DEFAULT_MAX_BYTES, allow_large=True, free_bytes=40 * 1000**3
    )


def test_allow_large_cannot_override_a_full_disk():
    with pytest.raises(basemap.GuardError, match="can't override"):
        basemap.check_size(
            8_900_000_000,
            max_bytes=basemap.DEFAULT_MAX_BYTES,
            allow_large=True,
            free_bytes=9_000_000_000,
        )
    # Small enough for the limit, still too big for what is free.
    with pytest.raises(basemap.GuardError):
        basemap.check_size(
            265_000_000,
            max_bytes=basemap.DEFAULT_MAX_BYTES,
            allow_large=False,
            free_bytes=1_000_000_000,
        )


def test_the_guard_command_exits_3_when_it_refuses(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(DRY_RUN))
    call_command("basemap", "guard", "--max-mb", "1000")  # fits: no exception
    monkeypatch.setattr("sys.stdin", io.StringIO(DRY_RUN))
    with pytest.raises(SystemExit) as stop:
        call_command("basemap", "guard", "--max-mb", "100")
    assert stop.value.code == 3
    assert "--allow-large" in capsys.readouterr().err
    monkeypatch.setattr("sys.stdin", io.StringIO(DRY_RUN))
    call_command("basemap", "guard", "--max-mb", "100", "--allow-large")


# --- Archives and the API ------------------------------------------------------------------------


def test_the_header_gives_zooms_and_bounds(installed):
    found = basemap.archive("region")
    assert found is not None
    assert (found.header.min_zoom, found.header.max_zoom) == (0, 15)
    assert found.header.bounds == pytest.approx((-102.05, 36.99, -94.59, 40.0))
    assert (found.name, found.build) == ("kansas", "20261213")
    assert basemap.archive("world") is None


@pytest.mark.parametrize("raw", [b"", b"PMTiles", b"NotPMTiles" + bytes(200)])
def test_something_that_isnt_pmtiles_is_not_an_archive(basemap_dir, raw):
    (basemap_dir / "region.pmtiles").write_bytes(raw)
    assert basemap.archive("region") is None


def test_raster_archives_are_ignored(basemap_dir):
    (basemap_dir / "region.pmtiles").write_bytes(archive_bytes(tile_type=2))
    assert basemap.archive("region") is None


def test_a_replaced_archive_is_seen_at_once(installed):
    assert basemap.archive("region").header.max_zoom == 15
    (installed / "region.pmtiles").write_bytes(archive_bytes(max_zoom=12) + b"x")
    assert basemap.archive("region").header.max_zoom == 12


@pytest.mark.django_db
def test_me_says_nothing_until_the_basemap_is_on_and_complete(member, basemap_dir, settings):
    settings.BASEMAP_SELF_HOSTED = False
    assert member.get("/api/v1/me").json()["basemap"] is None
    settings.BASEMAP_SELF_HOSTED = True
    (basemap_dir / "region.pmtiles").write_bytes(archive_bytes())
    assert member.get("/api/v1/me").json()["basemap"] is None  # no assets yet
    install_assets(basemap_dir)
    body = member.get("/api/v1/me").json()["basemap"]
    assert "enabled" not in body
    assert body["base"] == "/basemap"
    assert body["fallback"] == "hosted"
    assert body["region"]["maxzoom"] == 15 and body["world"] is None
    assert body["region"]["bounds"] == pytest.approx([-102.05, 36.99, -94.59, 40.0])


@pytest.mark.django_db
def test_the_fallback_setting_reaches_the_map(member, installed, settings):
    settings.BASEMAP_FALLBACK = "none"
    assert member.get("/api/v1/me").json()["basemap"]["fallback"] == "none"


def test_record_verifies_the_header_and_writes_the_sidecar(basemap_dir):
    (basemap_dir / "world.pmtiles").write_bytes(
        archive_bytes(max_zoom=6, bounds=(-180, -85, 180, 85))
    )
    call_command("basemap", "record", "world", "--name", "world", "--build", "20261213")
    record = json.loads((basemap_dir / "world.json").read_text())
    assert (record["maxzoom"], record["build"], record["name"]) == (6, "20261213", "world")
    assert basemap.archive("world").build == "20261213"
    (basemap_dir / "region.pmtiles").write_bytes(b"not an archive")
    with pytest.raises(Exception, match=r"region\.pmtiles|PMTiles"):
        call_command("basemap", "record", "region", "--name", "x")


# --- Serving -------------------------------------------------------------------------------------


def body_of(response) -> bytes:
    return b"".join(response.streaming_content) if response.streaming else response.content


@pytest.mark.django_db
def test_the_archive_is_served_whole_with_range_support_advertised(member, installed):
    raw = (installed / "region.pmtiles").read_bytes()
    response = member.get("/basemap/region.pmtiles")
    assert response.status_code == 200
    assert response["Accept-Ranges"] == "bytes"
    assert response["Content-Type"] == "application/octet-stream"
    assert response["Content-Length"] == str(len(raw))
    assert response["Cache-Control"].startswith("private")
    assert response["X-Content-Type-Options"] == "nosniff"
    assert body_of(response) == raw


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("header", "first", "last"),
    [
        ("bytes=0-126", 0, 126),  # the header read
        ("bytes=127-", 127, None),  # open ended
        ("bytes=-100", None, None),  # the final 100 bytes
        ("bytes=500-999", 500, 999),
        ("bytes=5000-999999", 5000, None),  # clipped to the end
    ],
)
def test_ranges_return_exactly_the_requested_bytes(member, installed, header, first, last):
    raw = (installed / "region.pmtiles").read_bytes()
    response = member.get("/basemap/region.pmtiles", HTTP_RANGE=header)
    assert response.status_code == 206
    if first is None:
        start, end = len(raw) - 100, len(raw) - 1
    else:
        start, end = first, len(raw) - 1 if last is None else min(last, len(raw) - 1)
    assert response["Content-Range"] == f"bytes {start}-{end}/{len(raw)}"
    assert response["Content-Length"] == str(end - start + 1)
    assert body_of(response) == raw[start : end + 1]


@pytest.mark.django_db
def test_a_range_past_the_end_is_416_and_a_multi_range_gets_the_whole_file(member, installed):
    size = (installed / "region.pmtiles").stat().st_size
    response = member.get("/basemap/region.pmtiles", HTTP_RANGE=f"bytes={size}-")
    assert response.status_code == 416
    assert response["Content-Range"] == f"bytes */{size}"
    response = member.get("/basemap/region.pmtiles", HTTP_RANGE="bytes=0-9,20-29")
    assert response.status_code == 200 and len(body_of(response)) == size


@pytest.mark.django_db
def test_if_range_with_an_old_etag_starts_over_and_if_none_match_gives_304(member, installed):
    first = member.get("/basemap/region.pmtiles", HTTP_RANGE="bytes=0-9")
    tag = first["ETag"]
    again = member.get("/basemap/region.pmtiles", HTTP_RANGE="bytes=0-9", HTTP_IF_RANGE=tag)
    assert again.status_code == 206
    stale = member.get(
        "/basemap/region.pmtiles", HTTP_RANGE="bytes=0-9", HTTP_IF_RANGE='"old-etag"'
    )
    assert stale.status_code == 200
    assert member.get("/basemap/region.pmtiles", HTTP_IF_NONE_MATCH=tag).status_code == 304
    (installed / "region.pmtiles").write_bytes(archive_bytes(max_zoom=9) + b"more")
    assert member.get("/basemap/region.pmtiles", HTTP_IF_NONE_MATCH=tag).status_code == 200


@pytest.mark.django_db
def test_head_answers_without_a_body(member, installed):
    response = member.head("/basemap/region.pmtiles")
    assert response.status_code == 200
    assert response["Content-Length"] == str((installed / "region.pmtiles").stat().st_size)
    assert member.post("/basemap/region.pmtiles").status_code == 405


@pytest.mark.django_db
def test_glyphs_and_sprites_have_their_own_content_types(member, installed):
    glyph = member.get(f"/basemap/fonts/{basemap.FONT_STACKS[0].replace(' ', '%20')}/0-255.pbf")
    assert glyph.status_code == 200 and glyph["Content-Type"] == "application/x-protobuf"
    assert member.get("/basemap/sprites/v4/light.json")["Content-Type"] == "application/json"
    assert member.get("/basemap/sprites/v4/light.png")["Content-Type"] == "image/png"
    assert glyph["Cache-Control"].startswith("private")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "path",
    [
        "region.json",  # the sidecar isn't served
        "../region.pmtiles",
        "%2e%2e/region.pmtiles",
        "assets/fonts/Noto%20Sans%20Regular/0-255.pbf",  # the on-disk layout isn't the URL layout
        "fonts/Noto%20Sans%20Regular/../../region.pmtiles",
        "fonts/Other%20Font/0-255.pbf",
        "fonts/Noto%20Sans%20Regular/0-255.pbf%00.png",
        "sprites/v4/white.json",  # not installed
        "world.pmtiles",  # not installed
        "region.pmtiles/extra",
        "",
    ],
)
def test_nothing_outside_the_allowlist_is_served(member, installed, path):
    assert member.get(f"/basemap/{path}").status_code == 404


@pytest.mark.django_db
def test_a_symlink_out_of_the_directory_is_not_followed(member, installed, tmp_path):
    outside = tmp_path / "elsewhere.pmtiles"
    outside.write_bytes(archive_bytes())
    (installed / "world.pmtiles").symlink_to(outside)
    assert member.get("/basemap/world.pmtiles").status_code == 404


@pytest.mark.django_db
def test_off_means_404_even_for_members(member, installed, settings):
    settings.BASEMAP_SELF_HOSTED = False
    assert member.get("/basemap/region.pmtiles").status_code == 404


@pytest.mark.django_db
def test_signed_out_visitors_are_sent_to_sign_in(client, installed):
    """Tiles are public map data, but the app serves no reference data to anonymous visitors
    today, so the self-hosted basemap stays behind the login wall."""
    for path in ("/basemap/region.pmtiles", "/basemap/sprites/v4/light.json"):
        response = client.get(path)
        assert response.status_code == 302 and response["Location"].startswith("/auth/login")
    assert client.get("/basemap/region.pmtiles", HTTP_RANGE="bytes=0-9").status_code == 302


# --- Assets --------------------------------------------------------------------------------------


def make_tarball(members: dict[str, bytes], *, link: bool = False) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(f"basemaps-assets-x/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        if link:
            info = tarfile.TarInfo("basemaps-assets-x/fonts/Noto Sans Regular/9-9.pbf")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tar.addfile(info)
    return buffer.getvalue()


def test_only_allowlisted_asset_files_are_unpacked(tmp_path, monkeypatch):
    tarball = make_tarball(
        {
            "fonts/Noto Sans Regular/0-255.pbf": b"g",
            "fonts/Noto Sans Italic/256-511.pbf": b"i",
            "fonts/Noto Sans Devanagari Regular v1/0-255.pbf": b"d",
            "fonts/Some Other Font/0-255.pbf": b"no",
            "fonts/OFL.txt": b"ofl",
            "sprites/v4/light.json": b"{}",
            "sprites/v4/light@2x.png": b"p",
            "sprites/v3/light.json": b"no",
            "scripts/LICENSE.md": b"bsd",
            "scripts/create_fonts.sh": b"no",
            "README.md": b"no",
        },
        link=True,
    )
    monkeypatch.setattr(basemap, "ASSETS_SHA256", __import__("hashlib").sha256(tarball).hexdigest())
    written = basemap.extract_assets(tarball, tmp_path / "out")
    names = sorted(
        str(p.relative_to(tmp_path / "out")) for p in (tmp_path / "out").rglob("*") if p.is_file()
    )
    assert written == len(names) == 7
    assert "fonts/Some Other Font/0-255.pbf" not in names
    assert "LICENSE-basemaps-assets.md" in names and "LICENSE-fonts-OFL.txt" in names
    assert not any("v3" in n or "scripts" in n or "README" in n for n in names)
    assert not (tmp_path / "out" / "fonts" / "Noto Sans Regular" / "9-9.pbf").exists()


def test_a_download_that_doesnt_match_its_pin_is_refused(tmp_path):
    with pytest.raises(basemap.BasemapError, match="SHA-256"):
        basemap.extract_assets(make_tarball({"fonts/Noto Sans Regular/0-255.pbf": b"g"}), tmp_path)
    assert not any(tmp_path.iterdir())


def test_assets_are_downloaded_once(tmp_path, monkeypatch):
    tarball = make_tarball(
        {"fonts/Noto Sans Regular/0-255.pbf": b"g", "sprites/v4/light.json": b"{}"}
    )
    monkeypatch.setattr(basemap, "ASSETS_SHA256", __import__("hashlib").sha256(tarball).hexdigest())
    calls = []

    class Reply:
        content = tarball

        def raise_for_status(self):
            pass

    def fake_get(url, **kwargs):
        calls.append((url, kwargs["headers"]))
        return Reply()

    monkeypatch.setattr(basemap.requests, "get", fake_get)
    assert basemap.fetch_assets(tmp_path) == 2
    assert basemap.fetch_assets(tmp_path) == 0  # already there
    assert len(calls) == 1
    url, headers = calls[0]
    assert url.startswith("https://codeload.github.com/protomaps/basemaps-assets/tar.gz/")
    assert headers == {"User-Agent": basemap.USER_AGENT}  # nothing personal (rule 13)
    assert (tmp_path / "assets" / "fonts" / "Noto Sans Regular" / "0-255.pbf").read_bytes() == b"g"


# --- Public trip pages (TRAVEL_BASEMAP_PUBLIC) ---------------------------------------------------

PUBLIC_DB = pytest.mark.django_db(databases=["default", "ratelimit"])


@pytest.fixture
def public_on(settings):
    settings.TRAVEL_PUBLIC_SHARING = True
    settings.TRAVEL_PUBLIC_SCOPE = "all"
    settings.BASEMAP_PUBLIC = True


@PUBLIC_DB
def test_visitors_get_the_basemap_only_when_public_pages_and_the_public_switch_are_on(
    client, installed, settings, public_on
):
    response = client.get("/pm/basemap/region.pmtiles", HTTP_RANGE="bytes=0-126")
    assert response.status_code == 206 and len(body_of(response)) == 127
    assert response["Cache-Control"] == "public, max-age=300"
    assert response["X-Robots-Tag"] == "noindex, nofollow"
    assert not response.cookies  # public pages set no cookie
    assert client.get("/pm/basemap/sprites/v4/light.json").status_code == 200
    settings.BASEMAP_PUBLIC = False
    assert client.get("/pm/basemap/region.pmtiles").status_code == 404
    settings.BASEMAP_PUBLIC = True
    settings.BASEMAP_SELF_HOSTED = False
    assert client.get("/pm/basemap/region.pmtiles").status_code == 404
    settings.BASEMAP_SELF_HOSTED = True
    settings.TRAVEL_PUBLIC_SHARING = False
    assert client.get("/pm/basemap/region.pmtiles").status_code == 404


@PUBLIC_DB
def test_the_public_basemap_serves_nothing_outside_its_allowlist(client, installed, public_on):
    for path in (
        "region.json",
        "../region.pmtiles",
        "fonts/x/0-255.pbf",
        "assets/sprites/v4/light.json",
    ):
        assert client.get(f"/pm/basemap/{path}").status_code == 404


@PUBLIC_DB
def test_the_public_basemap_is_rate_limited(client, installed, settings, public_on):
    settings.PUBLIC_BASEMAP_RATE_PER_IP = 3
    codes = [client.get("/pm/basemap/sprites/v4/light.json").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]


@PUBLIC_DB
def test_info_for_public_pages_follows_the_public_switch(installed, settings):
    settings.BASEMAP_PUBLIC = False
    assert basemap.info(public=True)["enabled"] is False
    assert basemap.info()["enabled"] is True
    settings.BASEMAP_PUBLIC = True
    own = basemap.info(public=True)
    assert own["enabled"] is True and own["base"] == "/pm/basemap"
