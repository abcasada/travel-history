# NEXT-46c: self-hosted regional PMTiles basemap (branch item/46c, lane 1)

Built and tested; the orchestrator merges the branch (fold this into NEXT.md; renumber D-480 if needed).

## Status

Everything in the brief is done: size check with sources, `./dev basemap fetch`, serving with ranges
on the app's origin (members only), self-hosted glyphs and sprites, the frontend style with
OpenFreeMap fallback, the public map option, production wiring and docs. **Off by default**:
nothing changes until `TRAVEL_BASEMAP=on` and archives are fetched.

## Size table (Protomaps build 20261213, measured with `pmtiles extract --dry-run`)

| Extract | z6 | z7 | z8 | z10 | z12 | z13 | z14 | z15 |
|---|---|---|---|---|---|---|---|---|
| World | 45 MB | 191 MB | 566 MB | | | | | |
| Lower 48 | | | | 387 MB | 1.9 GB | 4.3 GB | 8.9 GB | 19 GB |
| North America | | | | | 4.3 GB | 9.0 GB | 18 GB | 36 GB |
| Kansas | | | | 8.3 MB | 33 MB | 66 MB | 130 MB | 265 MB |

Planet 140 GB. SSD free here: 28 GB (the brief said ~39). Kansas z15 + world z6 (310 MB) were
fetched in the lane (var/bulk, gitignored); nothing else was downloaded.

## What needs Adam's OK

1. **Any extract above 1000 MB** (the command refuses without `--allow-large`): the useful ones
   are lower 48 to z13 (4.3 GB) or z14 (8.9 GB); North America (9 to 36 GB) and z15 of the lower 48
   (19 GB) only after the Ryzen move. My recommendation: `kansas` + `world` now (310 MB, no OK
   needed), lower 48 z14 (8.9 GB) + world z7 (191 MB) after the move.
2. **Enabling it in production** (`TRAVEL_BASEMAP=on` in `.env.prod`, after a deploy that
   includes this branch and `./dev prod basemap fetch …`): docs/production.md "Self-hosted
   basemap".
3. **`TRAVEL_BASEMAP_PUBLIC=on`** (public trip pages use it too) opens `/pm/basemap/` to the
   internet (rate-limited, allowlisted, no login, only while public pages are on). Default off;
   his exposure call, together with the go-live "Public sharing" step.

## For the merge and for later

- API: `GET /me` has a new optional `basemap` block (generated client and openapi.json
  regenerated). After merging with other API work, regenerate both again.
- CSP: **not touched** for the app (same origin). The public trip page's CSP drops the hosted
  basemap host only when `TRAVEL_BASEMAP_PUBLIC` is on and the fallback is `none`
  (`travel/public/views.py` `trip_csp`); the default CSP is byte-identical.
- Files touched outside basemap code: `compose.yaml` (three env vars), `.env.example`,
  `.env.prod.example`, `dev` (the `basemap` command and `e2e --basemap`), `scripts/prod.sh` (one
  line), `frontend/vite.config.ts` (a `/basemap` proxy), `frontend/package.json` + lock (`pmtiles`
  4.5.0, `@protomaps/basemaps` 5.7.2), `auth/AuthGate.tsx` (`useOptionalMe`), the public map
  entry (`public/map.ts`). Item 46b (desktop wrapper) owns `desktop/` and `src/platform/`: not
  touched.
- Tauri wrapper note for 46b: the wrapper loads the app remotely, so `/basemap/` works for it like
  any page; it needs no change.
- Production still needs `./dev prod deploy` before `./dev prod basemap …` exists (the command
  runs in the deployed image).
- Possible follow-ups, not built: a dark flavor (`namedFlavor("dark")` and `sprites/v4/dark` are
  already downloaded; the app has no map theme setting), terrain/hillshade, a "Basemap" status
  line on the account or about page, language choice (`lang: "en"` is fixed in
  `selfHostedStyle.ts`).
- The `labelFonts` test still guards every app label layer: the self-hosted glyph stacks are the
  same four Noto Sans names, so no change was needed.
