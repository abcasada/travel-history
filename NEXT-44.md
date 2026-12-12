# NEXT-44 (item 44, T39 session 1; lane 2, branch item/44)

Status: done. D-310 (renumber at merge if taken). Footprint: `android/`, `dev` + `scripts/android.sh`,
docs, `.gitignore`, THIRD_PARTY_NOTICES.md. No backend or frontend change.

## What exists

- `android/` Gradle project: `:core` (pure Kotlin/JVM: `PairLink`, `PairingStore` + `SecretBox`,
  `UploadApi`, `ChunkedUploader`, `UploadQueue`, `QueueRunner`, `QrDecoder`) and `:app`
  (Compose: `PairingViewModel`, pairing screens, CameraX `QrScanner`, `KeystoreSecretBox`,
  `PrefsRecordStore`, `ServerPairingChecker`). 48 JVM tests (`FakeUploadServer` implements the
  upload API's rules on mockwebserver3).
- `./dev android build|test|release|verify-deps|gradle|image|clean` (scripts/android.sh); image
  `travel-history-android:<Dockerfile hash>`; Gradle cache + debug key in `var/android/`.
- Docs: docs/android.md (build, install, pair, Adam's release signing), docs/design/android-patterns.md,
  android-desktop.md §19.1 as built, resource-budget.md §21.11, phases.md 9.1–9.3, development.md.

## Item 45 must build (android/ only)

1. **Queue on Android:** `AtomicFileQueueStore` (androidx `AtomicFile`, `filesDir/queue.json`),
   outbox dir `filesDir/outbox/`, `FileChunkSource`, a launch-time sweep deleting unreferenced
   outbox copies; `queue.resumeAfterPairing()` from `PairingViewModel`'s `onPaired`.
2. **Runners:** API 34+ a `JobService` scheduled with `setUserInitiated(true)` (permission
   `RUN_USER_INITIATED_JOBS`, network constraint, `setEstimatedNetworkBytes`, its notification via
   `setNotification`), API 26–33 a `CoroutineWorker` (expedited, `setForeground` with type
   `dataSync`, permissions `FOREGROUND_SERVICE` + `FOREGROUND_SERVICE_DATA_SYNC`, backoff). Both call
   `QueueRunner.runOnce()` on a background thread and schedule again at `Summary.nextRunAt`; the
   stop signal maps to `cancelled`. Add WorkManager (Apache-2.0) to the catalog, then
   `./dev android verify-deps`.
3. **Share target:** `ACTION_SEND`/`SEND_MULTIPLE` for `image/*`: copy each stream to the outbox
   (with its display name for notifications only), pick the trip, enqueue, schedule the job while
   the activity is visible.
4. **Trip picker:** until the backend's `trips_read` scope exists, a typed trip number (the
   trip page's URL) with a 404 = "can't add photos to that trip"; switch to the list when it lands.
5. **Notifications:** progress in the job's notification; one result per batch; ask
   `POST_NOTIFICATIONS` when the first upload is queued.
6. **Upload list** on the paired screen (state, progress, failure sentence, Retry/Remove).
7. An app icon (adaptive, vector), then re-measure the build (§21.11).
8. Real-device check: pairing by QR and link against a lane's dev stack (debug build, LAN HTTP),
   one photo through to `/trips/<id>`, revoke on /devices → "paired again" flow.

## Backend items to queue (separate from 45; each changes the API and RLS)

- **B1 `trips_read` scope + trip list (before 45's picker):** `UploadToken.scope` becomes a set
  (or a combined value) with `trips_read`; `GET /api/v1/companion/trips` for the token: id,
  title, start/end dates only, trips the account may add photos to (`app.can_contribute`, RLS
  already opens those rows to a live token per D-290 (2)), recent and in-progress first, capped
  (~50); new tokens get it (decide whether existing tokens are upgraded or re-paired), shown on
  /devices. API + RLS tests, permissions §6.3 matrix, companion-upload.md, OpenAPI + client.
- **B2 "who am I" for the token:** `GET /api/v1/companion/session` (token prefix, scopes, the
  photo limits). Then replace `UploadApi.checkToken()`'s nil-UUID probe in `:core`.
- **B3 `imports` scope (Timeline uploads from the phone):** opens the import upload endpoints and
  the three history tables their completion touches to the token context in a new migration
  (D-290 (4)); every new RLS table keeps the `upload_token_scope` policy (test_rls_coverage).

## Notes

- **Verification metadata is written from an empty cache** (`ANDROID_CACHE_DIR=$PWD/var/<dir>
  ./dev android verify-deps`, on disk, never tmpfs): from a warm cache Gradle leaves out BOMs and
  parent POMs, and a fresh checkout then fails verification (found at 44's merge check).
- AGP 9 test method names must not contain `;` (dex rule); spaces and commas are fine.
- `memory.peak` counts page cache and reaches the cap on long builds; the script's sampled
  "peak anon" is the real figure.
- Adam's steps: the release key (docs/android.md "Release signing"); installing the debug APK
  on his phone to try pairing.

## Test results (2026-12-12, lane 2)

- `./dev android test`: 48 passed (42 `:core`, 6 `:app`), with dependency verification on.
- From empty Gradle caches (2026-12-12, after metadata regeneration): `./dev android build` 439 s, `./dev android test` 286 s (48 passed), both verified.
- `./dev android build`: debug APK 18.8 MB; cold build 246 s, peak anon 1,992 MiB (cap 2,560).
- `./dev android gradle :app:assembleRelease` (unsigned, R8): built, 335 s.
- `./dev test-quick`: 4057 passed, 35 deselected (backend); 430 passed (frontend). `./dev lint`: clean.
- pre-commit (gitleaks): no leaks on every commit.
