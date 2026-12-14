# Third-party notices

This file lists third-party code ported into this repository and the data/services whose
licenses require attribution. The app's About page shows the same attributions.

## Code

### gpx.studio (MIT)

The drag-to-reshape route editor (docs/design/routing.md §13.4) is ported from gpx.studio's
anchor routing (https://github.com/gpxstudio/gpx.studio, commit 2e0edc7, 2026-11-15):
`frontend/src/routing/editor/geometry.ts`, `model.ts` and `controller.ts`. Each of those files
carries the notice below in its header.

> MIT License
>
> Copyright (c) 2026 gpx.studio
>
> Permission is hereby granted, free of charge, to any person obtaining a copy
> of this software and associated documentation files (the "Software"), to deal
> in the Software without restriction, including without limitation the rights
> to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
> copies of the Software, and to permit persons to whom the Software is
> furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all
> copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
> IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
> FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
> AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
> LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
> OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
> SOFTWARE.

## Backend dependencies with file-level copyleft

The backend installs its Python dependencies unmodified with pip (versions pinned in
`backend/requirements.txt`); no code from them is copied into this repository. Two are under
the Mozilla Public License 2.0, a file-level copyleft: it covers those packages' own files
only, which this project neither copies nor changes, so this repository stays MIT (D-370).
Their source: https://github.com/web-push-libs/pywebpush and
https://github.com/web-push-libs/vapid.

| Library | Licence | Used for |
|---|---|---|
| pywebpush 2.5 | MPL-2.0 | Web Push: encrypting and sending notifications (auth.md §7.5) |
| py-vapid 1.9 (dependency of pywebpush) | MPL-2.0 | signing the VAPID token |
| http-ece (dependency of pywebpush) | MIT | the payload encryption (RFC 8188) |

## Android companion dependencies

The companion app (`android/`, D-310) uses these libraries unmodified, through Gradle (versions in
`android/gradle/libs.versions.toml`, checksums in `android/gradle/verification-metadata.xml`).
No code from them is copied into this repository.

Shipped in the APK:

| Library | Licence |
|---|---|
| AndroidX (Core, Activity, Lifecycle, Compose UI, Foundation, Material 3, CameraX, WorkManager with its Room, SQLite, Startup and Tracing dependencies, and the rest of their AndroidX dependencies) | Apache-2.0 |
| Kotlin standard library, kotlinx.coroutines, kotlinx.serialization | Apache-2.0 |
| OkHttp, Okio (Square) | Apache-2.0 |
| ZXing core (QR decoding) | Apache-2.0 |
| Guava listenablefuture / failureaccess, Dagger and javax/jakarta inject annotations, error-prone and j2objc annotations, JSR-305 annotations, AutoValue annotations, JSpecify, JetBrains annotations (transitive) | Apache-2.0 |
| Checker Framework qualifiers (transitive) | MIT |

Tests only, not shipped: JUnit 4 (EPL-1.0), Hamcrest (BSD-3-Clause), kotlin-test,
kotlinx-coroutines-test and OkHttp MockWebServer (Apache-2.0). The build toolchain (Temurin
JDK, Android SDK, Gradle, Android Gradle Plugin) runs in the build container and is not part of
the repository or the APK.

## Data and services

- Map data © OpenStreetMap contributors (ODbL 1.0).
- Basemap: OpenFreeMap © OpenMapTiles, data from OpenStreetMap.
- Self-hosted basemap (optional, docs/basemap.md): tiles cut from Protomaps' daily planet builds
  (© OpenStreetMap contributors, ODbL 1.0; Protomaps); style generator `@protomaps/basemaps` and
  reader `pmtiles` (both BSD-3-Clause, Protomaps LLC; npm dependencies); glyphs (Noto Sans, SIL
  Open Font License 1.1, © The Noto Project Authors) and sprite sheets from
  github.com/protomaps/basemaps-assets (BSD-3-Clause), downloaded at a pinned commit into the bulk
  directory with their licence files, not committed; the `pmtiles` command-line tool
  (go-pmtiles, BSD-3-Clause) runs in its own container.
- Routing: Valhalla (MIT); OpenRouteService results © openrouteservice by HeiGIT (CC-BY-SA 4.0);
  FOSSGIS OSRM demo server (routing.openstreetmap.de).
- Airports: OurAirports (public domain).
- Airlines and aircraft: OpenFlights.org (ODbL 1.0 / DbCL 1.0).
- Countries and states/provinces: Natural Earth (public domain).
- US counties: US Census Bureau cartographic boundary files (public domain).
- Place names: GeoNames (geonames.org), CC BY 4.0.
