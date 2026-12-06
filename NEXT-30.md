# NEXT-30 (item 30, T29 mobile shell; lane 2, branch item/30)

- **State:** done. `./dev test-quick` 2940 + 287 passed, `./dev lint` clean, `./dev e2e` green incl. PWA check (all exit 0, lane 2). D-150 (take the
  next free number at merge; the code comments and docs say D-150).
- **What changed:** mobile tabs Map / Trips / History / Me (`shells/mobileTabs.ts`, pure rules);
  `/me` page (`pages/Me.tsx`) holds the account menu (`accountLinks()` shared with the desktop
  `ShellMenu`); mobile header has no menu; each tab remembers its page; map large / small / hidden
  per page with a "Larger map / Larger list" bar; trip filters fold behind "Filters · n" on mobile;
  Who went has "Edit" on the trip page (both shells, same `ParticipantsEditor`); safe-area insets
  (`viewport-fit=cover`) and `.touch-ui` 44 px targets; AppStatus pills clear the bottom inset.
- **e2e:** smoke, pwa and recheck scripts open the Me tab instead of the header `summary` menu;
  smoke adds a phone-viewport flow (create, find via Trips search, open, tag, note add + edit,
  delete the tag from Me → My tags, delete the trip); screenshot `out/mobile-trip.png`.
- **For merge with item 12:** its `/history/bakeoff` falls under the History tab with no change;
  if 12 adds a link to it from somewhere else, nothing in the shell needs updating. If 12 touched
  `ShellMenu.tsx`, merge onto `accountLinks()`.
- **No backend or API change.** Real-device check (iPhone standalone insets, Android) joins
  Adam's review batch.
