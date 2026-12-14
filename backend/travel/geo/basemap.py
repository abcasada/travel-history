"""The self-hosted regional basemap (work-order item 46c, D-480; map-rendering.md §14,
docs/basemap.md).

What this module knows, none of it personal:

- **Archives:** up to two PMTiles files under `settings.BASEMAP_DIR` (`/bulk/reference/basemap`):
  `region.pmtiles` (an extract of a Protomaps build, such as Kansas or the lower 48 states) and
  `world.pmtiles` (the same build's low zooms for the whole world). `./dev basemap fetch` makes
  them; their zooms and bounds are read from the PMTiles header, their name and build date from
  a small `<slot>.json` the fetch writes beside them.
- **Assets:** Noto Sans glyph ranges and the light/dark sprite sheets from Protomaps'
  `basemaps-assets` (BSD-3-Clause, fonts under the SIL OFL), pinned to a commit and a SHA-256, so
  the map never asks `protomaps.github.io` for them.
- **Serving:** `serve()` answers GET/HEAD with HTTP range support for the one allowlist of
  paths below (no directory walk, no user input reaches the filesystem unchecked).
- **The size guard** of the fetch command (`parse_extract_size`, `check_size`), kept here so it
  is tested like any other code; `scripts/basemap.sh` calls it through `manage.py basemap guard`.

Tiles, glyphs and sprites are public reference data (OpenStreetMap, ODbL), but the app serves no
reference data to anonymous visitors today, so `/basemap/` sits behind the login wall; the
public trip pages get the same files at `/pm/basemap/` only when `TRAVEL_BASEMAP_PUBLIC` is on.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import re
import shutil
import struct
import tarfile
from collections.abc import Iterator
from dataclasses import dataclass
from email.utils import formatdate
from pathlib import Path
from typing import Any

import requests
from django.conf import settings
from django.http import HttpRequest, HttpResponse, StreamingHttpResponse
from django.http.response import HttpResponseBase

SLOTS = ("region", "world")
HEADER_BYTES = 127
TILE_TYPE_MVT = 1
USER_AGENT = "travel-history-basemap-loader/1.0"
TIMEOUT = 120

# Protomaps' basemaps-assets, pinned (checked 2026-12-14; BSD-3-Clause, fonts SIL OFL 1.1).
ASSETS_REPO = "protomaps/basemaps-assets"
ASSETS_COMMIT = "028c18f713baecad011301ff7a69acc39bcc2ae7"
ASSETS_SHA256 = "57e40e8c512bd8042d0a3a251f19d0d1c8523ad963c666c3c6643bada4dc92d0"
ASSETS_URL = f"https://codeload.github.com/{ASSETS_REPO}/tar.gz/{ASSETS_COMMIT}"
FONT_STACKS = (
    "Noto Sans Regular",
    "Noto Sans Medium",
    "Noto Sans Italic",
    "Noto Sans Devanagari Regular v1",
)
SPRITE_FLAVORS = ("light", "dark")
MAX_ASSET_MEMBER_BYTES = 2 * 1024 * 1024

_ARCHIVE_PATH = re.compile(r"^(region|world)\.pmtiles$")
_GLYPH_PATH = re.compile(
    r"^fonts/(" + "|".join(re.escape(f) for f in FONT_STACKS) + r")/\d{1,5}-\d{1,5}\.pbf$"
)
_SPRITE_PATH = re.compile(r"^sprites/v4/(" + "|".join(SPRITE_FLAVORS) + r")(@2x)?\.(json|png)$")
_ASSET_MEMBERS = (
    re.compile(
        r"^[^/]+/fonts/(" + "|".join(re.escape(f) for f in FONT_STACKS) + r")/\d{1,5}-\d{1,5}\.pbf$"
    ),
    re.compile(r"^[^/]+/sprites/v4/(" + "|".join(SPRITE_FLAVORS) + r")(@2x)?\.(json|png)$"),
    re.compile(r"^[^/]+/fonts/OFL\.txt$"),
    re.compile(r"^[^/]+/scripts/LICENSE\.md$"),
)

CONTENT_TYPES = {
    ".pmtiles": "application/octet-stream",
    ".pbf": "application/x-protobuf",
    ".json": "application/json",
    ".png": "image/png",
}


class BasemapError(Exception):
    pass


class GuardError(BasemapError):
    """The fetch would be larger than allowed (or than the disk can hold)."""


# --- PMTiles archives ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Header:
    min_zoom: int
    max_zoom: int
    bounds: tuple[float, float, float, float]  # west, south, east, north (degrees)
    tile_type: int
    tile_compression: int


def parse_header(raw: bytes) -> Header:
    """The PMTiles v3 header (127 bytes); only the fields the style needs."""
    if len(raw) < HEADER_BYTES or raw[:7] != b"PMTiles":
        raise BasemapError("not a PMTiles archive")
    if raw[7] != 3:
        raise BasemapError(f"PMTiles version {raw[7]} (only version 3 is supported)")
    west, south, east, north = struct.unpack_from("<iiii", raw, 102)
    return Header(
        min_zoom=raw[100],
        max_zoom=raw[101],
        bounds=(west / 1e7, south / 1e7, east / 1e7, north / 1e7),
        tile_type=raw[99],
        tile_compression=raw[98],
    )


def read_header(path: Path) -> Header:
    try:
        with path.open("rb") as f:
            header = parse_header(f.read(HEADER_BYTES))
    except OSError as exc:
        raise BasemapError(f"{path.name}: {exc}") from exc
    if header.tile_type != TILE_TYPE_MVT:
        raise BasemapError(f"{path.name}: not vector tiles")
    return header


@dataclass(frozen=True)
class Archive:
    slot: str
    path: Path
    size: int
    header: Header
    name: str  # "kansas", "lower48", "custom", "world"
    build: str  # the Protomaps build's date ("20261213"), "" if unknown


def base_dir() -> Path:
    return Path(settings.BASEMAP_DIR)


def _sidecar(slot: str) -> dict[str, Any]:
    try:
        data = json.loads((base_dir() / f"{slot}.json").read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


_archive_cache: dict[tuple[str, int, int], Archive | None] = {}


def archive(slot: str) -> Archive | None:
    """The installed archive for a slot, or None (missing or unreadable: the map then simply
    doesn't use it). Cached by file identity, so a replaced file is picked up at once."""
    if slot not in SLOTS:
        return None
    path = base_dir() / f"{slot}.pmtiles"
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if key not in _archive_cache:
        _archive_cache.clear()
        try:
            header = read_header(path)
        except BasemapError:
            found = None
        else:
            meta = _sidecar(slot)
            found = Archive(
                slot=slot,
                path=path,
                size=stat.st_size,
                header=header,
                name=str(meta.get("name") or slot),
                build=str(meta.get("build") or ""),
            )
        _archive_cache[key] = found
    return _archive_cache[key]


def assets_ready() -> bool:
    root = base_dir() / "assets"
    return (root / "fonts" / FONT_STACKS[0] / "0-255.pbf").is_file() and (
        root / "sprites" / "v4" / "light.json"
    ).is_file()


def _archive_info(found: Archive) -> dict[str, Any]:
    h = found.header
    return {
        "name": found.name,
        "minzoom": h.min_zoom,
        "maxzoom": h.max_zoom,
        "bounds": [round(v, 5) for v in h.bounds],
        "bytes": found.size,
    }


def info(*, public: bool = False) -> dict[str, Any]:
    """What the map needs to build its style (GET /reference/basemap; for a public trip page,
    the same embedded in the page). `enabled` is false unless the setting is on, an archive is
    installed and the assets are there, so a half-finished install never breaks the map."""
    region, world = archive("region"), archive("world")
    on = settings.BASEMAP_SELF_HOSTED and (not public or settings.BASEMAP_PUBLIC)
    enabled = bool(on and assets_ready() and (region or world))
    build = next((a.build for a in (region, world) if a and a.build), "")
    return {
        "enabled": enabled,
        "base": "/pm/basemap" if public else "/basemap",
        "fallback": settings.BASEMAP_FALLBACK,
        "build": build,
        "region": _archive_info(region) if enabled and region else None,
        "world": _archive_info(world) if enabled and world else None,
    }


# --- The fetch command's size guard --------------------------------------------------------------

_SIZE = re.compile(r"archive size of ([0-9]+(?:\.[0-9]+)?) ?(B|kB|KB|MB|GB|TB)\b")
_UNITS = {"B": 1, "kB": 1000, "KB": 1000, "MB": 1000**2, "GB": 1000**3, "TB": 1000**4}
DEFAULT_MAX_BYTES = 1000 * 1000**2
FREE_RESERVE_BYTES = 2 * 1000**3


def parse_extract_size(output: str) -> int:
    """The archive size `pmtiles extract --dry-run` reports ("... for an archive size of
    265 MB"; decimal units, rounded), in bytes."""
    found = _SIZE.findall(output)
    if not found:
        raise BasemapError("the dry run didn't report an archive size")
    number, unit = found[-1]
    return round(float(number) * _UNITS[unit])


def human(n: int) -> str:
    for unit, size in (("GB", 1000**3), ("MB", 1000**2), ("kB", 1000)):
        if n >= size:
            return f"{n / size:.1f} {unit}"
    return f"{n} B"


def check_size(
    estimate: int, *, max_bytes: int, allow_large: bool, free_bytes: int | None = None
) -> None:
    """Refuses a download above the configured limit unless `--allow-large` (it is Adam's call
    whether that much space is worth it), and, whatever the flag says, one the disk can't hold
    with a reserve left over."""
    if estimate > max_bytes and not allow_large:
        raise GuardError(
            f"the extract would be {human(estimate)}, above the limit of {human(max_bytes)}: "
            "pick a smaller region or --maxzoom, or confirm the space is yours to spend and "
            "run again with --allow-large (docs/basemap.md)"
        )
    if free_bytes is not None and estimate * 1.1 + FREE_RESERVE_BYTES > free_bytes:
        raise GuardError(
            f"the extract would be {human(estimate)} but only {human(free_bytes)} is free here "
            f"(a {human(FREE_RESERVE_BYTES)} reserve is kept): --allow-large can't override this"
        )


def write_record(slot: str, *, name: str, build: str, source: str, directory: Path | None = None):
    """The sidecar the fetch writes after it has verified the archive's header."""
    root = directory or base_dir()
    header = read_header(root / f"{slot}.pmtiles")
    record = {
        "name": name,
        "build": build,
        "source": source,
        "minzoom": header.min_zoom,
        "maxzoom": header.max_zoom,
        "bounds": list(header.bounds),
        "bytes": (root / f"{slot}.pmtiles").stat().st_size,
        "fetched": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    tmp = root / f".{slot}.json.new"
    tmp.write_text(json.dumps(record, indent=2) + "\n")
    tmp.replace(root / f"{slot}.json")
    return record


# --- Assets (fonts and sprites) ------------------------------------------------------------------


def extract_assets(tarball: bytes, destination: Path) -> int:
    """Unpacks only the allowlisted members of the pinned tarball into `destination` (a fresh
    directory): glyph ranges of four Noto Sans stacks, the light and dark sprite sheets and the
    two license files. Nothing else, no links, no path from the archive used as is."""
    if hashlib.sha256(tarball).hexdigest() != ASSETS_SHA256:
        raise BasemapError("the basemaps-assets download doesn't match its pinned SHA-256")
    written = 0
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tar:
        for member in tar:
            if not member.isfile() or not any(p.match(member.name) for p in _ASSET_MEMBERS):
                continue
            if member.size > MAX_ASSET_MEMBER_BYTES:
                raise BasemapError(f"{member.name} is unexpectedly large")
            relative = member.name.split("/", 1)[1]
            if relative == "scripts/LICENSE.md":
                relative = "LICENSE-basemaps-assets.md"
            elif relative == "fonts/OFL.txt":
                relative = "LICENSE-fonts-OFL.txt"
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            source = tar.extractfile(member)
            if source is None:
                continue
            target.write_bytes(source.read())
            written += 1
    if not (destination / "fonts" / FONT_STACKS[0] / "0-255.pbf").is_file():
        raise BasemapError("the basemaps-assets archive has no glyphs: layout changed?")
    return written


def fetch_assets(directory: Path | None = None) -> int:
    """Downloads the pinned basemaps-assets once and swaps the files in atomically."""
    root = directory or base_dir()
    final = root / "assets"
    if (final / "fonts" / FONT_STACKS[0] / "0-255.pbf").is_file():
        return 0
    root.mkdir(parents=True, exist_ok=True)
    try:
        response = requests.get(ASSETS_URL, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise BasemapError(f"can't download the basemap assets: {exc}") from exc
    staging = root / ".assets.new"
    shutil.rmtree(staging, ignore_errors=True)
    try:
        count = extract_assets(response.content, staging)
        shutil.rmtree(final, ignore_errors=True)
        staging.replace(final)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return count


# --- Serving -------------------------------------------------------------------------------------


def resolve(relative: str) -> Path | None:
    """The file behind a request path, or None. Only paths that match an allowlist pattern
    are looked up, so nothing like `..` or an absolute path can get near the filesystem."""
    root = base_dir()
    if _ARCHIVE_PATH.match(relative):
        path = root / relative
    elif _GLYPH_PATH.match(relative) or _SPRITE_PATH.match(relative):
        path = root / "assets" / relative
    else:
        return None
    return path if path.is_file() and path.resolve().is_relative_to(root.resolve()) else None


def content_type(path: Path) -> str:
    return CONTENT_TYPES.get(path.suffix, "application/octet-stream")


_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
CHUNK = 64 * 1024


def _slice(path: Path, start: int, length: int) -> Iterator[bytes]:
    with path.open("rb") as f:
        f.seek(start)
        left = length
        while left > 0:
            block = f.read(min(CHUNK, left))
            if not block:
                return
            left -= len(block)
            yield block


class RangeNotSatisfiable(BasemapError):
    pass


def parse_range(header: str, size: int) -> tuple[int, int] | None:
    """(first, last) of a single satisfiable byte range; None if the header isn't one single
    range (the whole file is sent, as the standard allows); raises RangeNotSatisfiable when
    the range lies outside the file."""
    match = _RANGE.match(header.strip())
    if not match:
        return None
    first, last = match.groups()
    if first == "" and last == "":
        return None
    if first == "":  # the final N bytes
        n = int(last)
        if n == 0:
            raise RangeNotSatisfiable
        return (max(size - n, 0), size - 1)
    start = int(first)
    end = int(last) if last else size - 1
    if start >= size or end < start:
        raise RangeNotSatisfiable
    return (start, min(end, size - 1))


def etag(path: Path) -> str:
    stat = path.stat()
    return f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'


def serve(request: HttpRequest, path: Path, *, cache_control: str) -> HttpResponseBase:
    """The file with `Accept-Ranges: bytes`: PMTiles clients read a header, then directories,
    then single tiles, each as its own byte range. A strong ETag changes whenever the file
    does, and `If-Range` makes a client that holds an older copy start over."""
    size = path.stat().st_size
    tag = etag(path)
    headers = {
        "Accept-Ranges": "bytes",
        "ETag": tag,
        "Cache-Control": cache_control,
        "Last-Modified": formatdate(path.stat().st_mtime, usegmt=True),
        "X-Content-Type-Options": "nosniff",
    }
    wanted = request.headers.get("Range")
    if_range = request.headers.get("If-Range")
    if wanted and if_range and if_range.strip() != tag:
        wanted = None
    ctype = content_type(path)
    if not wanted and request.headers.get("If-None-Match", "").strip() == tag:
        response = HttpResponse(status=304)
        for key, value in headers.items():
            response[key] = value
        return response
    try:
        selected = parse_range(wanted, size) if wanted else None
    except RangeNotSatisfiable:
        response = HttpResponse(status=416)
        response["Content-Range"] = f"bytes */{size}"
        for key, value in headers.items():
            response[key] = value
        return response
    if selected:
        first, last = selected
        length = last - first + 1
        status = 206
        headers["Content-Range"] = f"bytes {first}-{last}/{size}"
    else:
        first, length, status = 0, size, 200
    headers["Content-Length"] = str(length)
    final: HttpResponseBase
    if request.method == "HEAD":
        final = HttpResponse(status=status, content_type=ctype)
    else:
        final = StreamingHttpResponse(
            _slice(path, first, length), status=status, content_type=ctype
        )
    for key, value in headers.items():
        final[key] = value
    return final
