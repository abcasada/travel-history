"""Where the public trip page's map script and its styles are (item 39, D-440).

The map is the SPA build's second entry (`frontend/src/public/map.ts`); its hashed file names
come from Vite's manifest in the built SPA (`SPA_ROOT/app/.vite/manifest.json`), served from
this origin under `/app/assets/` (outside the login wall: bundles hold no data). A DEBUG server
without a build points at the Vite dev server's module instead (the page works through Vite's
port, which proxies `/t/`). Without either the page keeps its server-drawn SVG.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

ENTRY = "src/public/map.ts"
BASE = "/app/"


@dataclass(frozen=True)
class MapAssets:
    script: str
    styles: tuple[str, ...]
    dev: bool = False


_cache: dict[tuple[str, float], MapAssets | None] = {}


def _from_manifest(path: Path) -> MapAssets | None:
    try:
        manifest = json.loads(path.read_text())
        entry = manifest[ENTRY]
    except (OSError, ValueError, KeyError):
        return None
    styles: list[str] = []
    seen: set[str] = set()

    def collect(key: str) -> None:
        if key in seen or key not in manifest:
            return
        seen.add(key)
        chunk = manifest[key]
        for css in chunk.get("css", []):
            if css not in styles:
                styles.append(css)
        for imported in chunk.get("imports", []):
            collect(imported)

    collect(ENTRY)
    return MapAssets(script=BASE + entry["file"], styles=tuple(BASE + css for css in styles))


def map_assets() -> MapAssets | None:
    manifest = Path(settings.SPA_ROOT) / "app" / ".vite" / "manifest.json"
    try:
        stamp = manifest.stat().st_mtime
    except OSError:
        if settings.DEBUG:
            return MapAssets(script=BASE + ENTRY, styles=(), dev=True)
        return None
    key = (str(manifest), stamp)
    if key not in _cache:
        _cache.clear()
        _cache[key] = _from_manifest(manifest)
    return _cache[key]
