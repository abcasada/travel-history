"""Map matching a trace to roads (docs/design/routing.md §13.3; work-order item 24, D-270).

Pure functions over [(lon, lat, unix time, accuracy)] points; the caller loads the points (as
their owner, under RLS) and stores the result as a new frozen route version. Steps:

1. **Thin** to ≥ `THIN_M` spacing (points worse than `MAX_ACCURACY_M` are dropped first).
2. **Split by coverage**: runs of points inside the Valhalla coverage polygon are matched;
   points outside it stay GPS and are flagged as gaps (reason `outside_coverage`).
3. **Match each run** with `trace_route` in windows of ≤ `MAX_SHAPE` points and ≤ `MAX_WINDOW_M`
   along the trace (Valhalla's trace `max_shape` 16,000 and `max_distance` 200 km). Valhalla
   answers matched pieces with the point indexes each covers (it splits a match where it
   can't route from one point to the next; points no piece covers weren't matched). Pieces
   meeting at neighbouring points join directly, or with a flagged straight segment when
   they lie more than `JUMP_M` apart. Matching walks forward:
   - the window was matched to its end: the next window starts `OVERLAP` points earlier (so the
     matcher has context at the seam) and is **stitched** by cutting it at its vertex nearest to
     where the previous piece ended;
   - the match stopped early or the window failed: the unmatched points are
     kept as GPS straight segments and flagged (reason `no_match`), and matching resumes after
     them, skipping ahead faster while failures repeat.
4. The result is one continuous line: matched pieces joined by the GPS gaps.

`Unavailable` from the trace function (Valhalla down, timeout) aborts the whole match: the
caller keeps the GPS version and retries later. Nothing here talks to a hosted provider.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

from .providers import NoMatch

THIN_M = 25.0
MAX_ACCURACY_M = 250.0  # coarser fixes (cell towers, Wi-Fi guesses) only mislead the matcher
MAX_SHAPE = 16_000
MAX_WINDOW_M = 150_000.0  # below Valhalla's 200 km trace max_distance
OVERLAP = 20
MAX_REQUESTS = 400  # per leg; what's left after that stays GPS (flagged)
# Consecutive points matched as separate pieces further apart than this are joined by a
# flagged straight segment; closer ones are just the matcher's split between neighbours.
JUMP_M = 100.0
MAX_SKIP = 32  # points skipped at once after repeated failures (≤ about 1 km at 25 m spacing)
DEFAULT_RADIUS_M = 50.0  # Valhalla's own default, for points without an accuracy
MIN_RADIUS_M = 15.0
MAX_RADIUS_M = 100.0  # the service's configured limit (valhalla.md)

Point = tuple[float, float, int, float | None]  # lon, lat, unix seconds, accuracy (m) or None
TraceFn = Callable[..., list[tuple[list[list[float]], int, int]]]


def metres(a: tuple[float, float] | list[float], b: tuple[float, float] | list[float]) -> float:
    """Haversine distance between two (lon, lat) positions."""
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6_371_008.8 * math.asin(min(1.0, math.sqrt(h)))


def thin(points: list[Point], spacing: float = THIN_M) -> list[Point]:
    """Keep the first point, then each point at least `spacing` from the last one kept, and the
    last point (so the match reaches the end of the leg). Imprecise fixes are dropped first,
    unless that would leave fewer than two points."""
    good = [p for p in points if p[3] is None or p[3] <= MAX_ACCURACY_M]
    if len(good) < 2:
        good = list(points)
    if not good:
        return []
    kept = [good[0]]
    for p in good[1:]:
        if metres(kept[-1], p) >= spacing:
            kept.append(p)
    if len(good) > 1 and kept[-1] is not good[-1]:
        if len(kept) > 1 and metres(kept[-2], good[-1]) < spacing:
            kept[-1] = good[-1]
        else:
            kept.append(good[-1])
    return kept


def search_radius(points: list[Point]) -> tuple[float, float]:
    """(search radius, gps accuracy) for a window: the 75th percentile of the points' accuracy
    within 15–100 m, and the median within 5–100 m; Valhalla's defaults when none is known."""
    known = sorted(p[3] for p in points if p[3] is not None and p[3] > 0)
    if not known:
        return DEFAULT_RADIUS_M, 5.0
    p75 = known[min(len(known) - 1, int(len(known) * 0.75))]
    median = known[len(known) // 2]
    return (
        float(min(MAX_RADIUS_M, max(MIN_RADIUS_M, round(p75)))),
        float(min(MAX_RADIUS_M, max(5.0, round(median)))),
    )


def window_end(points: list[Point], start: int, max_shape: int, max_metres: float) -> int:
    """Exclusive end of the window starting at `start`: ≤ max_shape points, ≤ max_metres."""
    end = start + 1
    along = 0.0
    while end < len(points) and end - start < max_shape:
        along += metres(points[end - 1], points[end])
        if along > max_metres:
            break
        end += 1
    return end


def _nearest(line: list[list[float]], target: list[float], lo: int, hi: int) -> int:
    best, best_d = lo, math.inf
    for i in range(lo, hi):
        d = metres(line[i], target)
        if d < best_d:
            best, best_d = i, d
    return best


def stitch(previous: list[list[float]], piece: list[list[float]]) -> list[list[float]]:
    """Append an overlapping piece: cut it at its vertex nearest to where `previous` ends,
    searching only its first half (the overlap), so a loop later on can't catch the seam."""
    if not previous:
        return list(piece)
    cut = _nearest(piece, previous[-1], 0, max(1, (len(piece) + 1) // 2))
    rest = piece[cut + 1 :]
    return previous + [p for i, p in enumerate(rest) if i or p != previous[-1]]


@dataclass
class Gap:
    """A stretch kept as GPS straight segments: thinned-point indexes it lies between."""

    after: int
    before: int
    reason: str  # no_match | outside_coverage
    length_m: float = 0.0

    def as_dict(self) -> dict:
        return {
            "after_point": self.after,
            "before_point": self.before,
            "reason": self.reason,
            "length_m": round(self.length_m, 1),
        }


@dataclass
class Result:
    line: list[list[float]] = field(default_factory=list)
    points: int = 0  # thinned points
    matched_points: int = 0
    requests: int = 0
    windows: int = 0  # successful trace requests (chunks)
    gaps: list[Gap] = field(default_factory=list)

    @property
    def matched(self) -> bool:
        return self.matched_points > 0


class _Builder:
    """Assembles the line: matched pieces, and GPS points between them."""

    def __init__(self, points: list[Point]):
        self.points = points
        self.line: list[list[float]] = []
        self.gaps: list[Gap] = []
        self._open: Gap | None = None

    def gps(self, index: int, reason: str) -> None:
        """Point `index` stays as recorded (part of a gap)."""
        p = [round(self.points[index][0], 6), round(self.points[index][1], 6)]
        extends = self._open is not None and self._open.reason == reason
        if not (extends and self._open.before >= index):
            self._close(index)
            self._open = Gap(after=index - 1, before=index + 1, reason=reason)
        self._open.before = index + 1
        self._add(p)

    def jump(self, to: list[float]) -> float:
        """How far the line would jump from its end to `to`."""
        return metres(self.line[-1], to) if self.line else 0.0

    def discontinuity(self, after: int) -> None:
        """The match broke after point `after`: what follows joins it with a straight
        segment, flagged even when the next point matches again."""
        self._close(None)
        self._open = Gap(after=after, before=after + 1, reason="no_match")

    def matched(self, piece: list[list[float]], overlapping: bool) -> None:
        self._close(None)
        if overlapping:
            self.line = stitch(self.line, piece)
        else:
            for p in piece:
                self._add(p)

    def _close(self, before: int | None) -> None:
        if self._open is not None:
            if before is not None:
                self._open.before = before
            self.gaps.append(self._open)
            self._open = None

    def _add(self, p: list[float]) -> None:
        if not self.line or self.line[-1] != p:
            self.line.append(p)

    def finish(self) -> tuple[list[list[float]], list[Gap]]:
        self._close(None)
        for gap in self.gaps:
            lo = max(gap.after, 0)
            hi = min(gap.before, len(self.points) - 1)
            gap.length_m = sum(
                metres(self.points[i], self.points[i + 1]) for i in range(lo, hi)
            )
        # A first or last fix the matcher left out, a few metres off the road, isn't worth a
        # flag (it stays in the line).
        end = len(self.points)
        gaps = [
            g
            for g in self.gaps
            if not ((g.after < 0 or g.before >= end) and g.length_m < JUMP_M)
            or g.reason != "no_match"
        ]
        return self.line, gaps


def match(
    points: list[Point],
    trace: TraceFn,
    *,
    inside: Callable[[float, float], bool] | None = None,
    max_shape: int = MAX_SHAPE,
    max_metres: float = MAX_WINDOW_M,
    overlap: int = OVERLAP,
    max_requests: int = MAX_REQUESTS,
) -> Result:
    """Match already-sorted raw points (thinned here). `trace(shape, search_radius=…,
    gps_accuracy=…)` is `providers.valhalla_trace` or a test fake; `inside(lon, lat)` says
    whether Valhalla has roads there (None: everywhere)."""
    pts = thin(points)
    result = Result(points=len(pts))
    if len(pts) < 2:
        return result
    builder = _Builder(pts)
    flags = [inside is None or inside(p[0], p[1]) for p in pts]

    i = 0
    while i < len(pts):
        if not flags[i]:
            builder.gps(i, "outside_coverage")
            i += 1
            continue
        run_end = i
        while run_end < len(pts) and flags[run_end]:
            run_end += 1
        i = _match_run(pts, i, run_end, trace, builder, result, max_shape, max_metres, overlap,
                       max_requests)
    result.line, result.gaps = builder.finish()
    return result


def _match_run(pts, start, end, trace, builder, result, max_shape, max_metres, overlap,
               max_requests) -> int:
    """Match points [start, end) (all inside coverage); returns `end`."""
    pos = start
    covered = start - 1  # points up to here are in the line (matched or kept as GPS)
    seam = False  # the next window overlaps the matched piece that ends at `covered`
    failures = 0
    while covered < end - 1:
        if end - pos < 2 or result.requests >= max_requests:
            for k in range(covered + 1, end):
                builder.gps(k, "no_match")
            break
        stop = min(end, window_end(pts, pos, max_shape, max_metres))
        window = pts[pos:stop]
        radius, accuracy = search_radius(window)
        result.requests += 1
        try:
            pieces = trace(
                [(p[0], p[1], p[2]) for p in window],
                search_radius=radius,
                gps_accuracy=accuracy,
            )
        except NoMatch:
            pieces = []
        pieces = [(line, pos + first, pos + last) for line, first, last in pieces]
        if not pieces or max(last for _, _, last in pieces) <= covered:
            if seam:
                # The overlapping window found nothing new: start fresh after the seam.
                seam = False
                builder.discontinuity(covered)
                pos = covered + 1
                continue
            # Point `pos` stays GPS; skip ahead faster while failures repeat (1, 2, 4, …
            # points, at most MAX_SKIP), so a long unmatched stretch costs few requests.
            failures += 1
            step = min(end - pos, 2 ** (failures - 1), MAX_SKIP)
            for k in range(pos, pos + step):
                builder.gps(k, "no_match")
            pos += step
            covered = pos - 1
            continue
        failures = 0
        result.windows += 1
        for line, first, last in pieces:
            if last <= covered:
                continue  # inside what the line already has (an overlap, an alternative)
            if first <= covered:
                builder.matched(line, overlapping=True)
            else:
                for k in range(covered + 1, first):
                    builder.gps(k, "no_match")
                if first == covered + 1 and builder.jump(line[0]) > JUMP_M:
                    builder.discontinuity(covered)  # Valhalla couldn't route between them
                builder.matched(line, overlapping=False)
            result.matched_points += last - max(first, covered + 1) + 1
            covered = last
        got = covered
        if got >= stop - 1 and stop < end:
            seam = True  # matched to the window's end: overlap the next window
            pos = max(pos + 1, got - overlap)
        elif got < end - 1:
            seam = False  # nothing matched after `got`: a discontinuity
            builder.discontinuity(got)
            pos = got + 1
    return end
