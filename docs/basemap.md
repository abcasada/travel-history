# Self-hosted basemap (regional PMTiles)

Design: [map-rendering.md §14](design/map-rendering.md); decision D-480; sizes measured in
[resource-budget.md §21.12](design/resource-budget.md). Today the map draws OpenFreeMap's hosted
style, so every map view tells a third party roughly where you are looking. This replaces that,
for a region you choose, with map data served by the app itself. It is **off** until you turn it
on, and the hosted style stays the default and the fallback.

## What you get

- Tiles come from a **regional extract** of a dated [Protomaps](https://protomaps.com/) build
  (OpenStreetMap data, ODbL), cut out of the planet file with the pinned `pmtiles` CLI over HTTP
  range requests, so nothing planet-sized (140 GB) ever touches the disk.
- An optional **world low-zoom file** (zoom 0 to 6, 45 MB) so the whole world has coasts,
  borders and big-city labels, with the regional extract taking over from zoom 7.
- **Fonts and sprites** (Noto Sans glyphs, Protomaps' icon sheets, 14 MB) downloaded once from a
  pinned commit and checked against its SHA-256.
- The app serves all three from **its own origin** at `/basemap/` with HTTP range support, behind
  the login wall. No new host in the content security policy, no request to a third party while
  you look inside the extract. Where the extract ends (a trip in Europe with a US extract) the
  map falls back to the hosted style, unless you set the fallback to `none`.

## Choose a region: sizes

Measured 2026-12-14 against Protomaps build 20261213 (`pmtiles extract --dry-run`, which reads
only the archive's directories). Disk on this host: 28 GB free on the SSD, and the 60 GB budget
for the database is already over it (resource-budget.md §21), so keep the basemap small until the
Ryzen move.

| Extract | Zoom 0 to 12 | to 13 | to 14 | to 15 |
|---|---|---|---|---|
| Kansas (`kansas`) | 33 MB | 66 MB | 130 MB | **265 MB** |
| World low zoom (`world`) | to 6: **45 MB**, to 7: 191 MB, to 8: 566 MB | | | |
| Lower 48 states (`lower48`) | 1.9 GB | **4.3 GB** | 8.9 GB | 19 GB |
| North America (`northamerica`) | 4.3 GB | 9.0 GB | 18 GB | 36 GB |
| Planet (not extracted) | | | | 140 GB |

Zoom 13 is already street level; deeper zooms add buildings, house numbers and small points of
interest, and the map keeps drawing from zoom 13 or 15 tiles (just without that detail) when you
zoom further in.

**Recommendation.** For now: `kansas` (265 MB) plus `world` (45 MB), 310 MB in all; it covers the
development data and shows how it feels. After the move to the Ryzen host: `lower48` to zoom 14
(8.9 GB) plus `world` to zoom 7 (191 MB), about 9 GB. Anything beyond the default limit needs
you to say yes with `--allow-large` (below).

## Fetch it

```
./dev basemap fetch kansas                      # 265 MB, zoom 0 to 15
./dev basemap fetch world                       # 45 MB, zoom 0 to 6
./dev basemap fetch lower48 --maxzoom 14 --allow-large   # 8.9 GB: your call, see the guard
./dev basemap fetch -102,37,-94.6,40 --maxzoom 13        # any box "west,south,east,north"
./dev basemap fetch kansas --dry-run            # only the size
./dev basemap status                            # what is installed and whether the map uses it
./dev basemap remove all                        # delete the archives (they can be fetched again)
```

Regions and their default zoom: `kansas` 15, `lower48` 13, `northamerica` 12, `world` 6, or a
bounding box (15). `--build YYYYMMDD` picks a dated build instead of the newest, `--minzoom`
cuts the low zooms (leave it at 0 unless you also install the world file).

- A region goes to `var/bulk/reference/basemap/region.pmtiles` and the world file to
  `world.pmtiles`; the fonts and sprites to `assets/`. Fetching again replaces the file in one
  step (a half-finished download is never used). A lane has its own `var/bulk`.
- **The size guard.** Before downloading, the command asks the build for the extract's size and
  **refuses above 1000 MB** (`--max-mb N` or `BASEMAP_MAX_MB` change it) unless you pass
  `--allow-large`. Whatever the flag, it also refuses when the disk can't hold the extract with a
  2 GB reserve left over. Exit code 3 means "refused".
- Outbound requests carry no personal data: the build's directory reads, a generic User-Agent,
  and the region's box (a public rectangle, not where you went).
- Production: `./dev prod basemap fetch kansas` writes to production's own bulk directory. It
  needs the deployed image to include this feature (deploy first).

## Turn it on, turn it off

In `.env` (development) or `.env.prod` (production):

```
TRAVEL_BASEMAP=on
TRAVEL_BASEMAP_FALLBACK=hosted      # or none: never ask OpenFreeMap, even outside the extract
TRAVEL_BASEMAP_PUBLIC=off           # on: visitors of public trip pages use it too (see below)
```

Then `./dev up` (production: `./dev prod up`). The map picks its basemap when the page loads;
reload the app once. To turn it off set `TRAVEL_BASEMAP=off` (or remove it) and `./dev up`
again: the map is back on OpenFreeMap at once, and the files stay where they are.

If the setting is on but the files are missing (nothing fetched, the assets not downloaded), the
app behaves as if it were off: `GET /me` carries no `basemap` block. Check with
`./dev basemap status` ("in use by the map: yes").

`./dev e2e --basemap` checks the whole path in a browser: zooming into the extract draws it with
byte-range answers and no request to a third party, and leaving the extract falls back to the
hosted style.

## Public trip pages

Visitors of a public trip page (`/t/<slug>`) have no login, so `/basemap/` is not theirs. They
keep using OpenFreeMap unless you also set `TRAVEL_BASEMAP_PUBLIC=on`: then the page embeds the
same block and loads tiles from `/pm/basemap/…`, a copy of the same files that needs no login,
is rate-limited per address (`PUBLIC_BASEMAP_RATE_PER_IP`, 1200 a minute) and exists only while
public pages are on. A trip that lies partly outside the extract still uses the hosted style.
Leave it off until the public pages are live and you have decided that serving map tiles to the
internet from the home connection is fine (the range requests are small, tens of KB each).

## Updating and licences

Protomaps publishes a new planet build daily and keeps only the past week's builds, so
`--build` works only for a recent date (the default is the newest). Run the same fetch again when
you want newer roads and places (every few months is plenty); `./dev basemap status` shows the
build date. Protomaps discourages hotlinking its downloads; cutting an extract once with the CLI
is the documented way to take what you need.
Maps read "© OpenStreetMap contributors" and "Protomaps" from the archive's own metadata.
Licences are in [design/licenses.md](design/licenses.md) and `THIRD_PARTY_NOTICES.md`: the
style generator (`@protomaps/basemaps`) and the reader (`pmtiles`) are BSD-3-Clause, the fonts
SIL OFL 1.1, the data ODbL; their licence files are kept next to the downloaded assets.
