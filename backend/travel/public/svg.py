"""A public trip's map as a self-contained SVG (no script, no tiles, no third-party request):
every published leg's line, styled by its mode (D-36), on a Web Mercator projection fitted to
the routes. Built only from the snapshot's numbers and the fixed mode list, never from text a
person typed, so it can go into the page as it is. An interactive map is item 39's."""

from __future__ import annotations

import math
from collections.abc import Sequence

WIDTH = 800
HEIGHT = 500
PADDING = 24
# Line styling per mode (the only use of a leg's mode on a public page, D-36).
STYLES = {
    "flight": ("#7c3aed", "8 6"),
    "drive": ("#2563eb", ""),
    "bus": ("#0891b2", ""),
    "train": ("#059669", "2 4"),
    "boat": ("#0369a1", "10 4 2 4"),
    "walk": ("#b45309", "1 4"),
}
DEFAULT_STYLE = ("#475569", "")

Line = Sequence[tuple[float, float]]


def _project(lon: float, lat: float) -> tuple[float, float]:
    lat = max(-85.0, min(85.0, lat))
    return lon, math.degrees(math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)))


def render(lines: Sequence[Line], legs: Sequence[dict]) -> str:
    """`lines` are the geometry's line strings ((lon, lat) pairs) in order; `legs` the
    snapshot's [{mode, first, count}]. Empty string when there's nothing to draw."""
    projected = [[_project(lon, lat) for lon, lat in line] for line in lines]
    points = [p for line in projected for p in line]
    if not points:
        return ""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    span = max(max_x - min_x, max_y - min_y, 1e-6)
    scale = min((WIDTH - 2 * PADDING) / max(max_x - min_x, span * 1e-3),
                (HEIGHT - 2 * PADDING) / max(max_y - min_y, span * 1e-3))  # fmt: skip
    off_x = (WIDTH - (max_x - min_x) * scale) / 2
    off_y = (HEIGHT - (max_y - min_y) * scale) / 2

    def xy(p: tuple[float, float]) -> str:
        return f"{off_x + (p[0] - min_x) * scale:.1f} {off_y + (max_y - p[1]) * scale:.1f}"

    paths = []
    for leg in legs:
        color, dash = STYLES.get(str(leg.get("mode")), DEFAULT_STYLE)
        first, count = int(leg.get("first", 0)), int(leg.get("count", 0))
        d = " ".join(
            "M " + " L ".join(xy(p) for p in line)
            for line in projected[first : first + count]
            if len(line) >= 2
        )
        if not d:
            continue
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        paths.append(
            f'<path d="{d}" fill="none" stroke="{color}" stroke-width="3" '
            f'stroke-linecap="round" stroke-linejoin="round"{dash_attr}/>'
        )
    if not paths:
        return ""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'role="img" aria-label="Route map">'
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#f1f5f9"/>' + "".join(paths) + "</svg>"
    )
