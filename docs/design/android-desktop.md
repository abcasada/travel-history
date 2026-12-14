# Android companion and desktop wrapper

Moved from PLAN.md §19 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 19. Android companion and desktop wrapper

### 19.1 Android companion (phase 9)

Kotlin, single-activity, two jobs only:

1. **Background uploads** of basic trip photos and Timeline exports (item 44c, D-430) that
   survive closing the app.
2. **Share target** ("Share to Travel") for images, with a trip picker (recent and in-progress
   trips); Timeline exports are picked in the system file picker instead.

Not a tracker (live tracking stays with OwnTracks, GPSLogger, Overland, Colota) and not a second
UI (a button opens the PWA).

**As built (items 44, 45, 44b and 44c, D-310, D-350, D-390 and D-430; patterns in [android-patterns.md](android-patterns.md), build and
signing in [android.md](../android.md)):** `android/` holds a Gradle project with two modules:
`:core` (plain Kotlin/JVM: pairing links, the sealed pairing record, the upload API client, the
resumable uploader, the queue and its runner, the outbox, the upload manager and engine, trip
number and share parsing, the sentences the app shows; about 100 JVM tests against a fake server)
and `:app` (Compose Material 3: the pairing screen, the upload list, the share screen, the two
job runners, notifications, the adaptive icon; view-model tests). Kotlin 2.4, AGP 9.5, minSdk 26,
targetSdk 36, compileSdk 37.2. `./dev android build|test` build the debug APK and run the tests
in a pinned container. What a phone does today: pair, then "Share to Travel" from the gallery or
any app, pick the trip from the list (or type its number), and watch the photos go.

- **Share target (item 45):** the same activity takes `ACTION_SEND` and `ACTION_SEND_MULTIPLE`
  for `image/*`. Each shared photo is copied into the app's private outbox the moment it arrives
  (the share's read grant ends with it); the person then names the trip and the copies are
  queued. Backing out deletes the copies; a sweep at every launch deletes any a crash left behind
  (only those untouched for an hour, so a share in progress is safe). At most 30 photos a share;
  files that aren't images or can't be read are counted and left out, with a sentence saying so.
- **Trip picker (item 44b, D-390):** while the photos are copied the app asks the server for
  the trips this account may add photos to (`GET /companion/trips`: id, title, dates; in
  progress, then nearest to today; at most 50) and shows them as a radio list with the dates
  ("3–9 Mar 2026"). The last trip used is preselected when it is listed, else the first trip
  when it is in progress, else nothing (photos never go to a guessed trip). The typed trip
  number or pasted trip page address (`…/app/trips/12`) stays as the fallback: "Another trip:
  type its number" (past the 50), a pairing made before the list (403: it says to add the
  device again), no trips yet, or a list that couldn't load. A picked trip's title travels with
  the queue item, so rows and notifications say “Title”; a typed one says "trip 12". A trip
  the account can no longer add photos to fails at the first request (404) with a sentence.
- **Queue and runners:** the queue is `filesDir/queue.json` (the platform's `AtomicFile`,
  replaced on every change); the server's upload id is stored before the first chunk. Android 14+
  runs it as a user-initiated data transfer job (`RUN_USER_INITIATED_JOBS`, network constraint,
  estimated bytes, its own notification with progress, started only while the app is on screen:
  after a share, a Retry, a pairing, or when the app opens with photos waiting). Android 8-13
  runs it as expedited WorkManager work (a `dataSync` foreground service before Android 12).
  Waits (a rate limit, an outage, the server still processing) go to delayed WorkManager work at
  the time the runner asked for, on every version. Both runners call one `UploadRun`; only one
  run at a time per process, and a run goes round again for photos queued while it was busy.
- **Notifications:** progress in the job's own notification (a low-importance channel); one
  result per trip once nothing is left to send ("3 photos added to trip 12", tapping opens the
  trip in the browser, or the failure's sentence); "uploads are paused, pair again" when the
  token was refused. `POST_NOTIFICATIONS` is asked when the first photos are queued, never at
  launch; uploads work without it. Only the person's own file names appear, on this phone.
- **Upload list:** on the paired screen: each photo with where it stands (waiting, sending with
  a percent, preparing, added, paused, failed with a sentence), Retry (a failed photo whose copy
  still exists), Remove, and Clear for the ones added. A failed photo keeps its copy until it is
  removed; an added one loses it at once.

- **Pairing (now):** a per-device upload token (D-290) from the web app's Upload devices page,
  by scanning its QR code (CameraX + ZXing on the phone), pasting the link, or opening
  `com.adamcasada.travel:/pair?server=…&token=upl_…`; always confirmed in a dialog naming the
  server, then checked with `GET /companion/session` (200 accepted, 401 refused; D-390). Release builds pair only with HTTPS; debug builds also with plain HTTP on the LAN.
- **Token storage:** sealed with an AES-256-GCM key made inside the Android Keystore; only the
  ciphertext and the server address are stored (private SharedPreferences, no backup or device
  transfer). Unpairing deletes both.
- **Timeline uploads (item 44c, D-430):** with the opt-in `imports` token scope the paired
  screen offers "Upload a Timeline export": the system file picker (`ACTION_OPEN_DOCUMENT`, so
  the app reads only the picked file and needs no storage permission), a copy in the outbox,
  a `TIMELINE` queue item sent by the same uploader through the import uploads
  (`ImportTarget`, a file name fixed by kind), and one result notification opening the
  Imports page.
- **OIDC sign-in (later, only if the companion needs more than uploads):** authorization code +
  PKCE (S256) against Authentik's native client (auth.md §7.2 (3)) with AppAuth-Android,
  redirect `com.adamcasada.travel:/oauth2redirect`, plus the server's `(iss, sub)` mapping.
  Not needed for the two jobs above.
- **Uploads:** the resumable chunked upload API ([companion-upload.md](../companion-upload.md)):
  start → `PUT …/chunks/{n}` (32 MiB chunks, each with SHA-256; under Cloudflare's 100 MB
  request limit) → complete → poll. The server's record is the truth: after any doubt the app
  asks and resumes at `next_index`. The upload id is stored before the first chunk, so retries
  resume rather than repeat.
  - API 34+: **user-initiated data transfer (UIDT) job** scheduled when the user taps Upload or
    shares a file (no fixed runtime limit, retried by the system).
  - API 26–33: WorkManager expedited work with `setForeground` (dataSync foreground service).
  - Both run the same queue runner; shared files are copied into a private outbox first (the
    share's read grant ends with it).
- **Photos:** uploaded as-is; the server strips metadata (keeps capture time). No media-location
  permission is requested. The server learns the token, the trip id, the size, the bytes and the
  chunk checksums; nothing else (no file name or device details).
- **Distribution:** an APK for sideloading, built in a container (`./dev android build`;
  `./dev android release` signs with Adam's key, kept outside git). Publishing to any store needs
  Adam's approval.

### 19.2 Desktop wrapper

The PWA is installable (item 32a, D-130; [pwa.md](../pwa.md)). The frontend isolates
platform differences behind adapters in `frontend/src/platform/`; inside the desktop app
(item 46b, D-470; build, install and first run in [desktop.md](../desktop.md)) they pick the
wrapper's side, detected by Tauri's injected bridge (`platform/desktop.ts`); in a browser
nothing changes.

| Adapter | PWA implementation | Desktop app (as built, D-470) |
|---|---|---|
| `files` | `<input type=file>`; downloads through a link | the same `<input type=file>` (the webview shows the system's own open dialog); `saveFile` through a native save dialog; **watched folder**: opt-in, one folder picked in a native dialog, new `.json` exports offered on Raw history (Import / Ignore) and announced by a notification; read read-only in ≤ 8 MiB pieces as the uploader asks for each chunk |
| `shortcuts` | in-page key handling (§18.4) | the same in-page handling, plus one global "show Travel" shortcut (Ctrl+Alt+Shift+T, ⌘⌥⇧T on a Mac), off by default, keys fixed by the app |
| `notifications` | Web Push + `Notification` API | no Web Push (an embedded webview has no push service); native notifications for this computer's events (`notifyHere`: a new export in the watched folder, an upload finished in the background) |
| `install` | held `beforeinstallprompt` ("Install app" in the account menu); iOS Share-menu hint | reports "installed" (no entry); the account menu shows "Desktop app <version>" |
| `updates` | service worker in prompt mode: new version at launch, else a Reload banner | the web app: the same service-worker flow (the window loads the server's pages); the shell: no auto-updater yet (it needs a signing key and an update host, Adam's call; install a newer package) |
| `network` | `navigator.onLine` and its events | the same |

**Shape (D-470):** `desktop/core` (plain Rust: server address rules, navigation decisions, the
origin guard, the watched folder's scope, settings; unit tests without Tauri) and `desktop/app`
(the Tauri 2.12 shell: one window, a Travel menu with "Change server…" and Reload, an Edit
menu, twelve commands, the folder poller). The bundled `desktop/ui/` is only the setup page.
Tauri 2 over Electron (D-26): a 10 MB package using the system webview, Rust for the native
side. WebKitGTK renders MapLibre (WebGL) on Linux; to be confirmed on Adam's desktop.

**Threat notes (the wrapper loads remote content; [threat-model.md](threat-model.md) "Desktop
wrapper"):**

- **Which pages can reach native code:** Tauri's ACL with an app manifest: every command needs
  a capability. The nine page commands are granted at start-up to the chosen server's origin in
  the main window only (`CapabilityBuilder::remote`), the three setup commands only to the
  bundled setup page (`capabilities/setup.json`). Each command checks the calling page's URL
  again (`desktop/core/src/guard.rs`). No plugin's commands are granted to anything. Changing
  the server restarts the app, so the old origin keeps nothing.
- **What they can do:** no command takes a path, runs a program or opens an arbitrary URL.
  Save: a native dialog decides where; the page suggests a file name only. Watched folder: the
  folder comes from a native dialog; files are read by plain `.json` name directly in it, not
  hidden, not links, read-only, in bounded pieces; the page learns the folder's name, not its
  path. Notifications: text only, capped. Global shortcut: on or off; the keys are the app's.
- **Where the window can go:** the server; the sign-in provider only once the server's own
  OIDC request names it (`redirect_uri` on the server's origin), and its pages get no IPC;
  other web links open in the system browser; nothing else (file:, data:, custom schemes, the
  setup page outside setup). `window.open` never opens an app window; downloads only from the
  server's origin.
- **Pages are left as the server sends them:** the server's CSP is untouched (Tauri's binary
  IPC channel is blocked by `connect-src 'self'`, so it falls back to `postMessage`; file
  pieces travel as base64); no plugin page scripts (tauri-plugin-dialog's would turn
  `window.confirm` into an always-truthy Promise, so it isn't used; nor
  tauri-plugin-notification, which replaces `window.Notification`).
- **Server address:** https anywhere; http only to loopback, private, link-local, CGNAT
  addresses and LAN names (the Android rule). Typed on the setup page; the page never reads
  its own URL, so a link can't pre-fill it.
- **Stored on the computer:** settings JSON (server, watched folder, shortcut, the fingerprints
  of exports already handled) and the webview's cookie store with the session, as a browser
  profile would; no token of its own.
