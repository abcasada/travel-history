# Home history

Moved from PLAN.md §10 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 10. Home history

### 10.1 Suggestion algorithm ("dominant sleeping location")

1. For each local night *n* (local time from the point's time zone, via `timezonefinder` on the
   first point of the night), collect the owner's points and visit segments between 01:00 and
   05:00 local.
2. Cluster that night's points with `ST_ClusterDBSCAN(eps = 150 m, minpoints = 3)` (visits
   contribute their centroid weighted by duration). The night's location is the cluster with the
   most dwell time, if it covers ≥ 50 % of the window; otherwise the night is "unknown".
3. Snap night locations to stable sites: cluster all night locations of the person (eps 150 m) →
   site ids.
4. Walk nights in order with a 28-night sliding window. A site is the *candidate home* when it is
   the location on ≥ 60 % of known nights in the window.
5. A **move** is suggested when the candidate home changes and the new site holds for ≥ 21 days
   (configurable). The suggested boundary is between the last night at the old site and the
   first night at the new one; precision is `day` if they are adjacent nights, else
   `approximate` with the gap recorded in `evidence`.
6. Hints: Google `HOME`/`INFERRED_HOME` labels (visit `semanticType` and
   `userLocationProfile` frequent places, if present — §8.1) boost a site's score and are shown
   as evidence; they never override the night data.
7. Runs of ≥ 21 nights at a non-home site while a home exists elsewhere are suggested as
   **long stay** (e.g. a work assignment), not as a move.

The user confirms, edits or rejects each suggestion and sets `kind` (home or long stay).
Rejected suggestions are remembered by (site, date range) and not re-suggested.

### 10.2 Manual entry and validation

- Address (geocoded against GeoNames/boundaries for a rough point; the user drags the pin to the
  exact spot) or map point, with from/to dates and precisions — covers childhood homes too.
- Validation flags **gaps** (no home period covering a span between the first and last known
  homes) and **overlaps** (allowed only when both periods have `overlap_allowed`).

### 10.3 As built (work-order item 15, D-160)

Code: `travel/history/home_detection.py` (steps 1–5), `travel/history/home_periods.py`
(writing suggestions, validation, coverage), `travel/history/home_api.py` (endpoints, api.md).

**Detection, where it differs from §10.1 or fills in what §10.1 leaves open:**

- Night *n* is 01:00–05:00 local on the morning after date *n*; a period's dates are the nights
  slept there. The zone comes from the history sample nearest the night: the nearest gazetteer
  place's zone (within 100 km; `timezonefinder` isn't used, the GeoNames zones are already
  loaded), else the visit's recorded UTC offset, else the longitude's solar offset. Windows come
  from local wall times, so they are 3 or 5 hours on DST nights.
- Night location: current Timeline visits take priority over points for the time they cover;
  points (accuracy ≤ 250 m) locate the rest — consecutive fixes ≤ 150 m and ≤ 12 h apart mean
  the person stayed at the first; fixes farther apart but ≤ 30 min apart split the interval;
  anything else is unknown. The located time is clustered greedily (150 m around the
  longest-dwelling pieces); the night is the biggest cluster if it covers ≥ 50 % of the window.
  This replaces `ST_ClusterDBSCAN(minpoints = 3)`: dwell weighting does minpoints' job, and
  DBSCAN's chaining along a slow walk isn't wanted.
- Candidate home: ≥ 60 % of the known nights among the last 28, with at least 7 known; a site
  within 150 m of a Google home label (place hint or `HOME`/`INFERRED_HOME` visit) needs 50 %.
- A run counts when the nights actually slept at its site span ≥ 21 nights. A counted run
  between two runs of one other site is a long stay; the home holds across it. Runs of 20 nights
  or fewer never become anything.
- Boundaries: the new home starts on its first night there after the last night at the old one,
  and the old one ends the day before (no gap, no overlap); `day` precision if those nights are
  adjacent, else `approximate` with `evidence.move_gap`. The first home starts with the data
  (`approximate`, `evidence.starts_with_data`); a home still held within 28 nights of the end of
  the data is open-ended (`valid_to` null).
- Runs: the nightly job `home_periods` (03:47 UTC, Admin and Members, each under their own RLS
  context), a queued run after every Timeline/GPX import (`history.detect_homes`, at most one
  waiting per user), and `POST /home-periods/detect`. A per-user advisory lock serializes runs;
  each writes a `detection_run` row (params and counts only).

**The user's word wins (rule 7).** A run only adds, updates (in place, so ids stay stable) or
removes rows that are still `suggested` and came from detection; the statements re-check the
status, so a suggestion confirmed mid-run keeps the user's decision. It skips a suggestion that
a confirmed period already says (same kind, overlapping, pin within 250 m; or, for homes,
confirmed homes cover every day of it), and one that matches a rejected row (same kind, within
150 m, both ends within 7 days; open ends match only open ends). Editing a suggestion confirms
it. A deleted suggestion can come back; a rejected one can't, unchanged.

**Validation (§10.2):** saving a confirmed period refuses (409, with the conflicting ids) an
overlap with another confirmed period of the same person *and kind* unless both have
`overlap_allowed`: homes against homes, long stays against long stays (a long stay lies inside
a home by definition). Gaps between confirmed homes, disallowed overlaps (e.g. after a flag was
switched off by other means) and the open-ended current homes are reported by
`GET /home-periods/validation`, never refused. Suggested and rejected rows take no part.

**Coverage:** a change to a confirmed home of the caller's own person (create, edit, confirm,
reject, delete) queues `history.refresh_coverage_range` for the union of the old and new
ranges, clipped to the data, so the bake-off's day zones follow (D-140).

**Privacy:** home periods never reach public snapshots (§6.5); the module and endpoints log no
location, address or date; the `near` label is from the offline gazetteer (rule 13). Others'
family-shared periods are listed only with `include_shared`, read-only and without `evidence`.

**Scale** (D-160): a synthetic 12-year history the size of the real dev data (187k points, 51k
visits) takes 3.7 s per run with 3 MiB of peak Python allocations (`tests/scale/home_scale.py`).
