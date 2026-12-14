# Licenses and attributions

Moved from PLAN.md §27 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 27. Licenses and attributions

This repository: MIT (`LICENSE`, D-80). Third-party notices are
collected in `THIRD_PARTY_NOTICES.md` and shown on the app's About page (menu → *About and data
sources*, `/app/about`; the loaded reference datasets come from `dataset_version`).

| Item | License | Required attribution / obligation |
|---|---|---|
| OpenStreetMap data (basemap, routing, geocoding derivatives) | ODbL 1.0 | "© OpenStreetMap contributors" on every map |
| OpenFreeMap / OpenMapTiles | OpenFreeMap terms; OpenMapTiles schema | "OpenFreeMap © OpenMapTiles Data from OpenStreetMap" |
| Protomaps basemap builds (self-hosted extract, item 46c) | ODbL 1.0 (OpenStreetMap data); Protomaps' tooling BSD-3-Clause | "© OpenStreetMap contributors" and "Protomaps" (carried in the archive's metadata, shown by the map's attribution control) |
| `@protomaps/basemaps`, `pmtiles` (npm), go-pmtiles (container), basemaps-assets sprites | BSD-3-Clause | notice in THIRD_PARTY_NOTICES; the assets' licence files are kept beside the downloaded files |
| Noto Sans (glyph ranges served by the self-hosted basemap) | SIL OFL 1.1 | notice in THIRD_PARTY_NOTICES; `LICENSE-fonts-OFL.txt` beside the downloaded glyphs |
| Valhalla | MIT | notice in THIRD_PARTY_NOTICES |
| OpenRouteService results | CC-BY-SA 4.0 | "© openrouteservice by HeiGIT, data © OpenStreetMap" where ORS-derived routes are shown |
| FOSSGIS OSRM | service terms | attribution + "fix the map" link when used |
| gpx.studio (ported anchor routing: `frontend/src/routing/editor/geometry.ts`, `model.ts`, `controller.ts`; item 26) | MIT | copyright + permission notice kept in ported file headers and THIRD_PARTY_NOTICES |
| MapLibre GL JS | BSD-3-Clause | notice |
| react-map-gl | MIT | notice |
| OurAirports | public domain | courtesy credit |
| OpenFlights airlines/aircraft | ODbL 1.0 / DbCL 1.0 | "Airline and aircraft data: OpenFlights.org (ODbL)" with link; derived public datasets under a free license |
| Natural Earth (admin-0, admin-1 1:10m, v5.1.2) | public domain | courtesy credit "Boundaries: Natural Earth (public domain)" on the About page from `DatasetVersion` (item 14a-1); invalid polygons repaired, otherwise unchanged |
| US Census cartographic boundaries (2025 counties, 1:500k) | public domain (US federal work) | courtesy credit "US counties: US Census Bureau cartographic boundary files (public domain)" on the About page from `DatasetVersion` |
| GeoNames | CC BY 4.0 | "Place names: GeoNames (geonames.org), CC BY 4.0" with license link, on the About page from `DatasetVersion` (item 14). Loaded as a subset (cities500, US populated places, country and admin-1 names), names copied onto places, accents folded for search; no other changes |
| Python/JS dependencies | various permissive (BSD/MIT/Apache) | generated notices file at build time |
| pywebpush, py-vapid (Web Push, item 37) | MPL-2.0 (file-level copyleft) | used unmodified as pip dependencies, no file copied or changed, so nothing here becomes MPL; listed in THIRD_PARTY_NOTICES (D-370) |
