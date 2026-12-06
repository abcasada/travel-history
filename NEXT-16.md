# NEXT-16 (item 16, lane 1, branch item/16)

- **Status:** done. Lane checks: `./dev test-quick` 3095 + 321 passed; lint and typecheck clean; `./dev e2e` green twice (fresh run and rerun, PWA ok). Homes page `/homes` (account menu / Me tab), suggestions with evidence
  (Confirm / Edit / Reject), timeline with gaps and overlaps, Detect again, manual entry and edit
  (town search, draggable pin, dates with precision or open, may overlap, 409 "Allow the
  overlap"). D-190 (decisions.md, PLAN.md line); home-history.md §10.4; ui.md; phases.md 2.5 ✅;
  frontend-patterns.md (homes/ folder, Marker mock).
- **No backend or API change.** Frontend only, plus e2e: a second SYNTHETIC Timeline fixture
  (`e2e/fixtures/timeline-homes-synthetic.json`, built by `scripts/make_e2e_home_timeline.py`:
  30 nights at a Hutchinson KS city-centre point in Jan 2020), and `./dev e2e` now runs
  `e2e_cleanup` for both fixtures' duplicate batches (`dev`).
- **e2e leaves behind** in dev-member's history: that fixture's 30 visits (first run only; later
  runs are duplicates, cleaned). Its home periods are deleted at the end of the step and at the
  start of the next (label "E2E…" or starting 2020-01).
- **Shared files touched:** `test/setup.ts` (Marker mock), `shells/ShellMenu.tsx` (Homes entry),
  `shells/mobileTabs.ts` (/homes → Me tab, half map), `map/MapLayers.tsx` (HomeLayers),
  `pages/routes.tsx`, `shells/MobileShell.test.tsx` (menu list).
- **For Adam:** look at the 7 home + 1 long-stay suggestions on the real dev history at
  `/app/homes` as dev-admin (thresholds untested on real data, D-160 (1)).
- **Open:** a disallowed overlap that already exists (validation-reported) can't be fixed by
  "Allow the overlap" (each side's PATCH is refused while the other lacks the flag); fix the
  dates instead. Would need a server-side "allow both" if it ever matters.
