# UI layouts and keyboard shortcuts

Moved from PLAN.md §18 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 18. UI layouts and keyboard shortcuts

### 18.1 Shell selection

One React codebase, two shells on the same API, served under `/app/` (public pages and the API live outside it). Desktop shell when
`(min-width: 1024px) and (pointer: fine)` matches, else mobile; a manual switch in the menu
overrides it (stored as a preference per device class). The route editor and review queue are
lazy-loaded chunks imported only by the desktop shell. The statistics page (/stats, item 28,
D-180) is small and read-only, so both shells have it: the desktop's Stats tab, and the mobile
Me tab's first row "Statistics" (the map takes half the screen there, for the choropleth).

### 18.2 Desktop

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ ◉ Travel   [Map] [Trips] [Review 12] [Stats] [Vehicles] [History]   🔍 /  ☰ │
├─────────────────────────────┬─┬──────────────────────────────────────────────┤
│ Filters: 2019–2024 · Work × │ │                                              │
│ ☐ ▸ 2024-08 Colorado roadtrip│║│            MapLibre map                      │
│ ☑ ▸ 2024-06 Chicago (work)  │║│   trips (vector tiles) · selected trip       │
│ ☑ ▸ 2024-05 Family visit    │║│   highlighted · flights as arcs              │
│ ☐ ▸ 2024-03 Denver flight   │║│                                              │
│ ...                         │ │                                              │
│ [2 selected] Tag · Purpose ·│ │                        [layers] [+/-] [fit]  │
│ Participants · Visibility   │ │                                              │
└─────────────────────────────┴─┴──────────────────────────────────────────────┘
   list pane                 draggable divider (ratio saved per user + device class)
```

- Home screen: map of all my trips (and trips visible to me, toggle) with the list collapsed.
- Trip detail replaces the list pane: header, legs timeline, participants, tags, notes,
  photos, route versions; "Edit route" opens the route editor over the map.
- Review queue: list of candidates on the left, candidate's points/segments and proposed legs on
  the map, action bar with keys.

**Built so far (item 20, 2026-11-19):** the map home and `/trips` show the list with filters
and every trip on the map; `/trips/:id` replaces the list with the trip's detail (`e` edits);
`/trips/:id/edit` edits fields, people, stops and legs; `/trips/:id/legs/:legId/route` is a leg's
route view, where the route editor will open. Selection, bulk edit and list shortcuts come in
item 21. How pages are built: [frontend-patterns.md](frontend-patterns.md). Item 21b (2026-11-24) completed the trip page:
tags with their authors, notes, per-leg people and "I was on this leg", public consent,
participants' own legs, flight details (airport codes, airline, seat, cabin); and the small
pages `/tags`, `/purposes`, `/people` from the account menu.

### 18.3 Mobile

```
┌───────────────────────┐
│ ◉ Travel              │
├───────────────────────┤
│                       │
│  map (62 % on Map,    │
│  34 % on a page,      │
│  hidden on Me pages)  │
├──── Larger list ──────┤
│ [Search titles][Filt.]│
│ 2024-08 Colorado …    │
│ 2024-06 Chicago …     │
├───────────────────────┤
│ Map  Trips History Me │
└───────────────────────┘
```

Browse/filter trips, view them on the map, edit tags, participants, notes and own
contributions, add basic photos (item 31). No route drag editing, review queue or stats editing.
Built in item 30 (D-150):

- **Tabs: Map / Trips / History / Me.** Map is the map home (`/`); Trips is `/trips` and every
  trip page; History is `/history` and its sub-pages (item 12's bake-off page `/history/bakeoff`);
  Me (`/me`) is the account menu as a page: import, My tags, My purposes, People, Flights,
  Location trackers, About, the layout switch, Install app (D-130) and Sign out. The pages it
  opens count as the Me tab. The header has no menu. Each tab returns to the page and filters it
  was left on; tapping the open tab goes to its first page. "Add" from the sketch was dropped:
  New trip is a button on Trips, and photos (item 31) are added on a trip's page.
- **Homes** (item 16, D-190): `/homes` is an account page (desktop account menu, mobile Me
  tab) with half the map, so the home editor's pin can be placed and dragged on a phone too
  (home-history.md §10.4).
- **Map share:** large on the map home, smaller on trip, history and spreadsheet-preview pages,
  hidden (still mounted) on pages that draw nothing; the "Larger map / Larger list" bar flips it.
- **Editing:** the trip page has tags, notes, own legs, "I was on this leg" and Who went
  ("Edit" opens the participants editor). The owner's Edit page and a leg's "Propose a route"
  stay available; the drag editor is desktop-only. Trip filters fold under the search box
  behind "Filters · n".
- **Touch and iOS:** `viewport-fit=cover` with safe-area padding on the header, sides and tab
  bar; status pills sit above the tab bar. In the mobile shell (`.touch-ui`) buttons, selects,
  inputs and summaries are at least 44 px high and checkboxes 20 px. Nothing depends on hover.

### 18.4 Keyboard shortcuts (desktop)

No Ctrl/Cmd combinations are used (they collide with browser and OS shortcuts such as Ctrl+T/W/N/L/R/S/P/F, Ctrl+Tab, Alt+←).
Shortcuts are ignored while typing in a text field, except `Esc`. Implemented behind the
`shortcuts` adapter; the desktop app (D-470) keeps the same in-page keys and adds one global "show Travel" shortcut, off by default. The adapter reads a
sequence once for every binding (D-230): `g r` goes to Review and is never also the queue's `r`.
The review queue keys are built (item 19, D-230); the planned `z` undo isn't (no review action
is reversible through the API: reject asks first, merge and split undo each other).
The list keys are built (item 21a, 2026-11-24): with nothing selected, `t`/`p`/`u`/`1`-`7`
act on the cursor's trip; `Esc` first closes the bulk panel, then clears the selection; `/`
focuses the header search, which searches trip titles (details in frontend-patterns.md §8).

| Scope | Keys | Action |
|---|---|---|
| Global | `?` | shortcut help |
| | `/` | focus search |
| | `g` then `m` / `t` / `r` / `s` / `v` / `h` | go to Map / Trips / Review / Stats / Vehicles / History |
| | `[` / `]` | shrink / grow list pane; `\` toggle list pane |
| | `Esc` | close dialog / clear selection / cancel edit |
| Lists | `j` / `k` | next / previous |
| | `x` | toggle select; `Shift+j/k` extend selection; `*` then `a` / `n` select all / none |
| | `Enter` / `o` | open |
| | `e` | edit selected |
| | `t` | tag selected |
| | `p` | participants for selected |
| | `u` | purpose for selected; `1`–`7` set purpose directly |
| | `f` | fit map to selection |
| Review queue | `j` / `k` | next / previous candidate (while choosing a split: move the split point) |
| | `a` | accept (confirm + lock) |
| | `Shift+A` | add it to the trip of yours it overlaps (when suggested for one; D-250) |
| | `r` then `r` or `Enter` | reject (`Esc` cancels) |
| | `m` / `Shift+M` | merge with the next / previous candidate |
| | `s` then `Enter` or `s` | split after a leg (`j` / `k` choose it, `Esc` cancels) |
| | `o` / `Enter` | open the candidate's trip page |
| | `t` / `u` / `1`–`7` | tag / purpose for the trips accepted on this visit |
| Route editor | `Enter` | save as new route version |
| | `Esc` | discard changes |
| | `Backspace` / `Delete` | remove selected anchor |
| | `z` / `Shift+z` | undo / redo |
| | `r` | re-route from current anchors |
| | `f` | fit to route |

### 18.5 Installed app, offline and updates (D-130)

- **Install:** the account menu (the Me tab on a phone) shows "Install app" where the browser offers an install prompt
  (Chromium on Android, Windows, Linux) and "To install, tap Share, then Add to Home Screen" on
  iPhone and iPad; nothing when running installed.
- **Offline:** the service worker serves the app shell only. Opening or reloading the app with
  no network shows "You're offline" (centred, like the Sign in screen) and continues by itself
  when the network returns. Losing the network while signed in keeps the current screen and
  shows a dark pill above the bottom edge: "Offline. Saving needs a connection."
- **Updates:** a new version is taken at launch with no prompt; on a page already in use a blue
  pill "A new version of Travel History is ready." with a Reload button. The pills sit above the
  mobile tab bar.
- Details and the real-device test: [docs/pwa.md](../pwa.md).

