# Android companion: patterns

How code in `android/` is written. Item 44 (T39 session 1, D-310) set these up with the
skeleton; item 45 and later work follow them. The architecture is in
[android-desktop.md](android-desktop.md) §19.1, the API in [companion-upload.md](../companion-upload.md),
and the build in [android.md](../android.md).

## Structure

- **Two Gradle modules.**
  - `:core` is plain Kotlin on the JVM: pairing links, the sealed pairing record, the upload
    API client, the resumable uploader, the queue and its runner, and QR decoding. Anything that
    can be decided without a device goes here, because its tests run on the JVM in seconds with
    no emulator.
  - `:app` is the Android shell: the activity, Compose screens, view models, the Keystore, and
    the jobs and notifications that item 45 adds. Keep it thin: it adapts Android types to
    `:core`'s interfaces (`SecretBox`, `RecordStore`, `QueueStore`, `ChunkSource`).
- **No dependency injection framework.** `TravelApp` (the `Application`) holds the few
  long-lived objects as `lazy` properties. View models get theirs through
  `viewModelFactory { initializer { … } }`. Hilt or Koin would add a code generator and
  memory to every build for a graph of five objects.
- **Single activity**, Compose screens, no navigation library until there are more than three
  screens. The share target (item 45) is a second, translucent activity only if Android needs
  one for `ACTION_SEND`; otherwise it's the same activity with a different intent.
- **Packages** by feature (`pairing`, `upload`, `share`), plus `ui` for shared composables and
  the theme, and `platform` for Android implementations of `:core` interfaces.

## State

- **One immutable UI state per screen**: a data class exposed as `StateFlow` by its view model.
  The composable renders it and sends events as plain callbacks (`PairingActions`). Composables
  never hold business state; `rememberSaveable` is only for what the person is typing or
  toggling on the screen.
- **View models take their dependencies and an `io` dispatcher in the constructor**, so tests
  pass fakes and a test dispatcher (`PairingViewModelTest`). Blocking calls (`store.load()`,
  HTTP) run in `withContext(io)`.
- **Persisted state is small and written through.** The pairing is one SharedPreferences record;
  the queue is one JSON file written atomically (`AtomicFile` on Android) on every change, so a
  killed process loses nothing it already reported. No Room: the queue holds tens of items at
  most and needs no queries, and a database would add a code generator to every build.
- **The server is the truth for uploads.** The queue keeps the server's upload id; after any
  doubt the uploader asks the server (`GET`) and continues at its `next_index`.

## Networking

- **OkHttp only, one client** (`UploadApi.client`): no cookies, no cache, the app's own
  User-Agent (`TravelCompanion/<version>`), nothing else about the device. Timeouts fit 32 MiB
  chunks on a slow uplink. No logging interceptor in any build: a request log would hold the
  token.
- **The token goes only in the `Authorization` header**, never in a URL, log line, exception
  message, notification or `toString()` (`Pairing.toString()` shows the 8-character prefix the
  Upload devices page shows). Errors carry the server's `detail` sentence or the HTTP status.
- **Every call is blocking and returns a value or throws an `ApiException`**, a sealed class
  sorted by what to do: `Unauthorized` (re-pair), `NotFound`, `Conflict`, `Gone`,
  `RateLimited` (with `Retry-After`), `Rejected` (other 4xx: never retry as is), `ServerError`
  and `Network` (retry later), `BadResponse` (a 2xx that isn't the API: a captive portal or a
  different server; retry later).
- **HTTPS only in release builds**: the network security config forbids cleartext and trusts
  only system CAs. Debug builds allow plain HTTP, and the app itself allows it only to a private
  address or LAN name (`PairLink.isPrivateHost`), for the dev stack before go-live.
- **The pairing check is `GET /companion/session`** (200 accepted, 401 refused; D-390); the
  share screen's trip list is `GET /companion/trips`, asked while the photos are copied, with
  the typed number as the fallback for every failure (`TripPicker`).
- **Requests are built from the pairing's `server`**, normalised at pairing time
  (`https://host[:port][/prefix]`, no credentials, query or fragment).
- **Large bodies are streamed**: a chunk's SHA-256 is computed by reading its range once, then
  the request body streams the same range again (`ChunkBody`). Never hold a whole chunk in memory.

## Errors and retries

- **The uploader returns an outcome, never throws**: `Done`, `Failed(reason, detail)`,
  `RetryLater(seconds)`, `StillProcessing`, `Unpaired`, `Cancelled` (`UploadOutcome`). The
  queue runner turns outcomes into item states; the job turns the runner's summary into "run
  again at" for the scheduler.
- **In-run retries are few and short**: up to 4 attempts with 1, 2 and 4 s waits for network,
  5xx and unexpected answers; a `Retry-After` up to 60 s is waited out. Anything longer goes back
  to the scheduler (`RetryLater`), which waits with the network constraint, so a phone without
  signal isn't kept awake.
- **409 means "ask where it stands"** (`GET`, resume at `next_index`), at most 5 times in a row.
  **410**, and an upload the server failed before completion (it stalled for a day), start a new
  upload, at most twice per run. **401 pauses the whole queue** (`NEEDS_PAIRING`) until the
  person pairs again; nothing retries a refused token.
- **A passing problem ends the run**: the other items would hit it too. A permanent failure ends
  only that item.
- **Chunks and complete are safe to repeat** (the server answers a repeated last chunk with 200),
  so retrying after a lost answer is always fine. Starting an upload is not (each counts toward
  the trip's photo limit), so the upload id is persisted before the first chunk is sent.
- **Failures shown to people are sentences** saying what happened and what to do, in
  `strings.xml` (see Writing below). The server's `detail` is shown as it is: it's already
  written for people.

## Background work

Built in item 45 (D-350).

- **Android 14+ (API 34+): a user-initiated data transfer job** (`UploadJobService`,
  `JobInfo.Builder.setUserInitiated(true)`, `RUN_USER_INITIATED_JOBS`, a network constraint,
  `setEstimatedNetworkBytes`), scheduled while the app is visible: after a share, a Retry, a
  pairing, and at `onStart` when photos are waiting. Its notification (required) shows progress.
  No fixed runtime limit. If the system refuses to schedule it, the same request goes to the
  WorkManager path.
- **Android 8-13 (API 26-33): WorkManager** expedited one-time work (`UploadWorker`, a blocking
  `Worker`, not a `CoroutineWorker`: the runner is blocking), with a network constraint, backoff,
  and `getForegroundInfo` for the `dataSync` foreground service before Android 12. `RunnerKind.forSdk`
  chooses.
- **Both call the same `UploadRun`**, which calls `UploadEngine.runOnce()` on a background thread.
  A run turns the runner's `Summary` into a `RunDecision` (`Idle`, `RunAgainAt`, `NeedsPairing`,
  `Interrupted`, all in `:core` and tested). The stop signal (the system or the person ended the
  job) maps to the runner's `cancelled`; an interrupted upload resumes on the next run from the
  server's record.
- **Waits are ordinary delayed work, on every version.** A user-initiated job can't be scheduled
  from the background, and its own backoff doesn't know a `Retry-After`, so a run that has to
  wait enqueues unique delayed WorkManager work (network constraint) for the time the runner
  asked for, replacing any earlier one. A delayed run is not expedited; if the system stops it,
  the next run resumes.
- **One run at a time per process** (`UploadRun`): a second caller returns at once, because the
  run in progress goes round again for anything queued while it was busy.
- **Shared files are copied into the app's private outbox** (`filesDir/outbox/<localId>`) the
  moment they arrive, because the content URI's read grant ends with the share. A copy is
  written under a temporary name and renamed when whole. It is deleted when its photo is added,
  or when the person removes the row. **A failed photo keeps its copy** so Retry works; Remove
  (or the failure being a missing copy) ends it. A launch-time sweep deletes copies no queue
  item names, but only those untouched for an hour (a share still being chosen isn't queued yet),
  and drops rows added more than a week ago.
- **Result notifications**: one per trip once nothing is left to send ("3 photos added to trip
  12", or the failure sentence), on a channel the person can turn off, tapping through to the
  trip in the browser. Each finished photo is told once (`reported`). Progress lives in the
  job's own notification. Ask for `POST_NOTIFICATIONS` (Android 13+) when the first photos are
  queued, not at launch; uploads work without it.
- **Timeline exports (item 44c, D-430)** are queue items of kind `TIMELINE`: picked in the
  system file picker (`ACTION_OPEN_DOCUMENT`), copied to the outbox at once (checked to be JSON
  and within `import_limits.max_bytes`), and sent by the same runner through `ImportTarget`
  (the import uploads; the batch's status stands for the upload's once complete). Their result
  notification is separate from the trips' ("Timeline export imported") and opens the Imports
  page. The button shows only when `GET /companion/session` reports the `imports` scope.

## Tests

- **`:core` tests run on the JVM against a fake server** (`FakeUploadServer`, an OkHttp
  `mockwebserver3` dispatcher that implements the upload API's documented rules: chunk order,
  checksums, repeated last chunk, 409/410/429, processing, abort). Add a fault with
  `fake.fault(method, pathSuffix, code)` to drive a retry path. Waiting is a `Sleeper` the test
  records, so no test sleeps.
- **When the server's API changes, change `FakeUploadServer` in the same item** and keep it in
  line with docs/companion-upload.md.
- **`:app` unit tests are for view models** (coroutines-test, `Dispatchers.setMain`), with fakes
  for `SecretBox`, `RecordStore`, checkers and `SharedFiles`, and a real `FileOutbox` in a temp
  directory (it is plain `java.io`). No Robolectric: it would add hundreds of
  megabytes to the build's memory and downloads.
- **Device-only code** (Keystore, CameraX, the job service, the worker, notifications, the
  content resolver) stays thin, and is checked by hand on a real
  phone until an instrumented-test setup is worth its emulator (it isn't on this host; see
  [resource-budget.md](resource-budget.md) §21.11).
- `./dev android test` runs both modules' tests; run it, and `./dev android build`, at the end
  of every Android item.

## Accessibility

- Material 3 components at their default sizes (48 dp touch targets); text in `sp` from the
  theme's typography; no text in images.
- Screen titles are headings (`Modifier.semantics { heading() }`); status lines that change on
  their own (connection check, upload progress, errors) are polite live regions.
- Every non-text control has a content description (the camera preview says what to point it at).
- Colour is never the only signal: errors are sentences, not just red.
- The theme follows the system's light or dark mode and dynamic colour (Android 12+).
- Everything works with TalkBack and with a hardware keyboard; nothing depends on gestures alone.

## Privacy

- **The server receives only what an upload needs**: the token (header), the trip id, the
  file's size, its bytes and each chunk's SHA-256 (for a Timeline export, its kind and the name
  `Timeline.json`, fixed by kind). No file name of the person's, device name, model, location,
  or identifiers. The file name stays on the phone for notifications. Photos are sent as they
  are; the server strips their metadata (§16.1).
- **No analytics, crash reporting or advertising SDKs, and no library that phones home.** No
  Google Play services or Firebase: ML Kit's scanner was rejected for ZXing on the device
  (D-310). A new dependency must be Apache-2.0, MIT or BSD, make no network requests of its
  own, and be listed in THIRD_PARTY_NOTICES.md.
- **No media-location permission** (`ACCESS_MEDIA_LOCATION`) and no broad storage access: the
  app only reads what the person shares with it, or the one file they pick for a Timeline
  upload. The camera is asked for only when the person taps "Scan".
- **The token is sealed at rest** with an AES-256-GCM key made inside the Android Keystore; the
  stored record holds only the server address in the clear. Unpairing deletes the record and the
  key.
- **Nothing is backed up or transferred to a new phone** (`allowBackup="false"`, data
  extraction rules exclude everything): the sealed token is useless elsewhere, and the outbox
  holds copies of photos. A new phone pairs again.
- **Links can come from anywhere**: an opened `com.adamcasada.travel:/pair` link only offers
  the pairing; the person confirms the server's name in a dialog before anything is stored,
  including when it would replace the current pairing.

## Writing

User-visible text lives in `app/src/main/res/values/strings.xml`, in the same plain voice as
the web app: short sentences that say what happened and what to do next, no "Oops", no
exclamation marks, no jargon beyond the page names people see (Upload devices).

**Exception:** the sentences that depend on counts, states and the server's own wording (an
upload's status line, failure sentences, notification titles and bodies) are built in
`:core` (`Sentences`, `NotificationTexts`) so JVM tests check them (no Robolectric, so a
resource string can't be tested); `SentencesTest` also checks that every failure ends in a full
stop and has no exclamation mark. Screen labels and buttons stay in `strings.xml`.

## Dependencies and build

- Versions live in `android/gradle/libs.versions.toml`, pinned, at least 14 days old when
  chosen (D-78). Gradle's dependency verification (`android/gradle/verification-metadata.xml`)
  checks every download's SHA-256; after changing a dependency run `./dev android verify-deps`
  and commit the result.
- Repositories: Google's Maven only for `androidx.*`, `com.android.*` and `com.google.*`
  groups; Maven Central for the rest. No other repository, no Gradle plugin portal.
- Memory: the build's JVM settings in `android/gradle.properties` are part of the budget
  (resource-budget.md §21.11). A change that raises the peak needs a new measurement there.
