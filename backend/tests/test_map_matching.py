"""Map matching drive legs (work-order item 24, routing.md §13.3, D-270): the pure matcher
(thinning, windows, stitching, discontinuities, coverage) with a fake trace_route. Synthetic
points only: a straight eastward line in Kansas."""

import itertools
import math

import pytest

from travel.routing import matching
from travel.routing.providers import NoMatch, Unavailable

T0 = 1_700_000_000
STEP_DEG = 0.0004  # about 35 m of longitude at 38.5°N, above the 25 m thinning


def line_points(n, *, lon0=-98.0, lat=38.5, step=STEP_DEG, accuracy=10.0):
    return [(lon0 + i * step, lat, T0 + i * 10, accuracy) for i in range(n)]


class FakeTrace:
    """Snaps each point 5 m north. `breaks`: global point indexes after which Valhalla's
    match splits; `unmatchable`: indexes no piece covers (and no window may start at).
    `alternates=True` answers the pieces after a split too (as Valhalla's `alternates`),
    else only the first; `jump` moves pieces after a split 200 m north (unroutable)."""

    def __init__(self, breaks=(), unmatchable=(), fail=False, alternates=False, jump=False):
        self.breaks = set(breaks)
        self.unmatchable = set(unmatchable)
        self.fail = fail
        self.alternates = alternates
        self.jump = jump
        self.calls = []

    def __call__(self, shape, *, search_radius, gps_accuracy):
        if self.fail:
            raise Unavailable("down")
        idx = [(t - T0) // 10 for _, _, t in shape]
        self.calls.append((idx[0], idx[-1], len(shape), search_radius))
        if idx[0] in self.unmatchable:
            raise NoMatch("443")
        pieces, current = [], []
        for k, i in enumerate(idx):
            if i not in self.unmatchable:
                current.append(k)
            if current and (i in self.breaks or i in self.unmatchable or k == len(idx) - 1):
                pieces.append(current)
                current = []
        out = []
        for n, ks in enumerate(pieces):
            north = 0.0018 if self.jump and n else 0.0
            line = [[shape[k][0], shape[k][1] + 0.000045 + north] for k in ks]
            if len(line) >= 2:
                out.append((line, ks[0], ks[-1]))
        if not out:
            raise NoMatch("empty")
        return out if self.alternates else out[:1]


def lons(line):
    return [p[0] for p in line]


def test_thinning_keeps_at_least_25_m_and_the_last_point():
    dense = line_points(101, step=0.00005)  # about 4.4 m apart
    thinned = matching.thin(dense)
    assert thinned[0] == dense[0] and thinned[-1] == dense[-1]
    gaps = [matching.metres(a, b) for a, b in itertools.pairwise(thinned)]
    assert all(g >= 25 for g in gaps[:-1])
    assert len(thinned) < 20


def test_thinning_drops_imprecise_fixes():
    pts = line_points(5)
    pts[2] = (pts[2][0], 39.5, pts[2][2], 2000.0)  # a cell-tower fix far off the road
    assert all(p[3] == 10.0 for p in matching.thin(pts))


def test_search_radius_from_accuracy_is_capped():
    assert matching.search_radius(line_points(4, accuracy=None)) == (50.0, 5.0)
    assert matching.search_radius(line_points(4, accuracy=400.0))[0] == 100.0
    assert matching.search_radius(line_points(4, accuracy=3.0)) == (15.0, 5.0)


def test_one_window_matches_the_whole_trace():
    fake = FakeTrace()
    result = matching.match(line_points(50), fake)
    assert result.matched_points == 50 and result.gaps == [] and result.windows == 1
    assert len(result.line) == 50


def test_a_long_trace_is_chunked_with_overlap_and_stitched_without_backtracking():
    fake = FakeTrace()
    result = matching.match(line_points(1000), fake, max_shape=120, overlap=10)
    assert result.windows > 8
    assert all(n <= 120 for _, _, n, _ in fake.calls)
    # Consecutive windows overlap by the requested points.
    for (_, end_a, _, _), (start_b, _, _, _) in itertools.pairwise(fake.calls):
        assert start_b == end_a - 10
    xs = lons(result.line)
    assert xs == sorted(xs) and len(set(xs)) == len(xs)  # monotonic: the seams don't double back
    assert len(result.line) == 1000 and result.gaps == []
    assert result.matched_points == 1000


def test_windows_are_also_capped_by_distance():
    fake = FakeTrace()
    matching.match(line_points(300), fake, max_metres=2_000)
    assert all(
        matching.metres((-98.0, 38.5), (-98.0 + (n - 1) * STEP_DEG, 38.5)) <= 2_100
        for _, _, n, _ in fake.calls
    )


def test_a_discontinuity_is_kept_as_gps_and_flagged():
    fake = FakeTrace(breaks={29}, unmatchable={30, 31, 32})
    result = matching.match(line_points(80), fake)
    assert result.matched
    [gap] = result.gaps
    assert gap.reason == "no_match" and gap.after == 29 and gap.before == 33
    assert gap.length_m == pytest.approx(4 * 34.8, rel=0.05)
    # The unmatched points are in the line as recorded (not snapped north).
    raw = {(round(p[0], 6), round(p[1], 6)) for p in line_points(80)[30:33]}
    assert raw <= {tuple(p) for p in result.line}
    assert lons(result.line) == sorted(lons(result.line))


def test_a_break_where_the_next_point_matches_again_is_still_flagged():
    fake = FakeTrace(breaks={39})
    result = matching.match(line_points(80), fake)
    [gap] = result.gaps
    assert (gap.after, gap.before) == (39, 40)
    assert result.matched_points == 80


def test_pieces_split_between_neighbours_join_without_a_gap():
    fake = FakeTrace(breaks={19, 39}, alternates=True)
    result = matching.match(line_points(80), fake)
    assert result.gaps == [] and result.matched_points == 80 and len(fake.calls) == 1
    assert len(result.line) == 80


def test_pieces_far_apart_are_joined_by_a_flagged_straight_segment():
    fake = FakeTrace(breaks={39}, alternates=True, jump=True)
    result = matching.match(line_points(80), fake)
    [gap] = result.gaps
    assert (gap.after, gap.before, gap.reason) == (39, 40, "no_match")
    assert len(fake.calls) == 1


def test_unmatched_points_between_pieces_stay_gps():
    fake = FakeTrace(unmatchable={30, 31}, alternates=True)
    result = matching.match(line_points(80), fake)
    [gap] = result.gaps
    assert (gap.after, gap.before) == (29, 32)
    assert result.matched_points == 78 and len(fake.calls) == 1


def test_points_outside_coverage_stay_gps_and_are_flagged():
    fake = FakeTrace()
    result = matching.match(
        line_points(60), fake, inside=lambda lon, lat: lon < -98.0 + 30 * STEP_DEG
    )
    [gap] = result.gaps
    assert gap.reason == "outside_coverage" and gap.after == 29 and gap.before == 60
    assert result.matched_points == 30


def test_nothing_inside_coverage_matches_nothing():
    fake = FakeTrace()
    result = matching.match(line_points(20), fake, inside=lambda lon, lat: False)
    assert not result.matched and fake.calls == []


def test_valhalla_unavailable_aborts():
    with pytest.raises(Unavailable):
        matching.match(line_points(20), FakeTrace(fail=True))


def test_a_long_unmatchable_stretch_costs_few_requests():
    fake = FakeTrace(unmatchable=set(range(10, 400)), breaks={9})
    result = matching.match(line_points(460), fake)
    assert len(fake.calls) < 30
    assert result.gaps[0].after == 9
    assert result.matched_points >= 20  # the stretch after it matched again


def test_stitch_cuts_at_the_seam():
    a = [[0.0, 0.0], [0.001, 0.0], [0.002, 0.0]]
    b = [[0.001, 0.0], [0.002, 0.00001], [0.003, 0.0], [0.004, 0.0]]
    assert matching.stitch(a, b) == [*a, [0.003, 0.0], [0.004, 0.0]]
    assert math.isclose(matching.metres((0, 0), (0.001, 0)), 111.2, rel_tol=0.01)
