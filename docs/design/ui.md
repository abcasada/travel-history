# UI layouts and keyboard shortcuts

Moved from PLAN.md §18 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 18. UI layouts and keyboard shortcuts

### 18.1 Shell selection

One React codebase, two shells on the same API, served under `/app/` (public pages and the API live outside it). Desktop shell when
`(min-width: 1024px) and (pointer: fine)` matches, else mobile; a manual switch in the menu
overrides it (stored as a preference per device class). The route editor, review queue and
stats pages are lazy-loaded chunks imported only by the desktop shell.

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
│ ◉ Travel        🔍  ☰ │
├───────────────────────┤
│                       │
│      map (half)       │
│                       │
├───────────────────────┤
│ ▔▔ (drag sheet)       │
│ 2024-08 Colorado …    │
│ 2024-06 Chicago …     │
│ ...                   │
├───────────────────────┤
│ Map  Trips  Add  Me   │
└───────────────────────┘
```

Browse/filter trips, view them on the map, edit tags, participants, notes and own
contributions, add basic photos. No route editing, review queue or stats editing.

**Interim tabs (2026-11-10):** the mobile shell currently shows Map / Trips / History, not the
Map / Trips / Add / Me above. That is a deliberate interim state while History is the only
working feature; the final mobile tabs are decided in T29 (mobile features).

### 18.4 Keyboard shortcuts (desktop)

No Ctrl/Cmd combinations are used (they collide with browser and OS shortcuts such as Ctrl+T/W/N/L/R/S/P/F, Ctrl+Tab, Alt+←).
Shortcuts are ignored while typing in a text field, except `Esc`. Implemented behind the
`shortcuts` adapter so a desktop wrapper can add global shortcuts later.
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
| Review queue | `a` | accept (confirm + lock) |
| | `r` | reject |
| | `m` | merge with next candidate |
| | `s` | split at the selected point |
| | `z` | undo last action |
| Route editor | `Enter` | save as new route version |
| | `Esc` | discard changes |
| | `Backspace` / `Delete` | remove selected anchor |
| | `z` / `Shift+z` | undo / redo |
| | `r` | re-route from current anchors |
| | `f` | fit to route |

### 18.5 Installed app, offline and updates (D-130)

- **Install:** the account menu shows "Install app" where the browser offers an install prompt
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

