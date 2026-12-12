# Android companion and desktop wrapper

Moved from PLAN.md §19 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 19. Android companion and desktop wrapper

### 19.1 Android companion (phase 9)

Kotlin, single-activity, two jobs only:

1. **Background uploads** of basic trip photos (and later Timeline exports) that survive closing
   the app.
2. **Share target** ("Share to Travel") for images (and later `application/json` Timeline files),
   with a trip picker (recent and in-progress trips).

Not a tracker (live tracking stays with OwnTracks, GPSLogger, Overland, Colota) and not a second
UI (a button opens the PWA).

**As built (item 44, D-310; patterns in [android-patterns.md](android-patterns.md), build and
signing in [android.md](../android.md)):** `android/` holds a Gradle project with two modules:
`:core` (plain Kotlin/JVM: pairing links, the sealed pairing record, the upload API client, the
resumable uploader, the queue and its runner, QR decoding; 42 JVM tests against a fake server)
and `:app` (Compose Material 3: the pairing screen with QR scan, paste or opened link, a confirm
dialog, the paired screen with a connection check, unpairing; 6 view-model tests). Kotlin 2.4,
AGP 9.5, minSdk 26, targetSdk 36, compileSdk 37.2. `./dev android build|test` build the debug
APK and run the tests in a pinned container. Item 45 adds the background jobs, the share target,
the trip picker and notifications on top of `:core`'s runner.

- **Pairing (now):** a per-device upload token (D-290) from the web app's Upload devices page,
  by scanning its QR code (CameraX + ZXing on the phone), pasting the link, or opening
  `com.adamcasada.travel:/pair?server=…&token=upl_…`; always confirmed in a dialog naming the
  server. Release builds pair only with HTTPS; debug builds also with plain HTTP on the LAN.
- **Token storage:** sealed with an AES-256-GCM key made inside the Android Keystore; only the
  ciphertext and the server address are stored (private SharedPreferences, no backup or device
  transfer). Unpairing deletes both.
- **Trip picker (item 45):** needs a `trips_read` token scope and a minimal trip list endpoint
  (D-310 (7)), a separate backend item. Timeline uploads need an `imports` scope (another
  backend item).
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

### 19.2 Desktop wrapper (later)

The PWA is installable now (item 32a, D-130; [pwa.md](../pwa.md)). The frontend isolates these
behind adapters in `frontend/src/platform/`:

| Adapter | PWA implementation now | Wrapper implementation later |
|---|---|---|
| `files` | `<input type=file>` / File System Access API where available; drag-and-drop | native dialogs, **folder watching** of the Downloads/Timeline folder for auto-import |
| `shortcuts` | in-page key handling (§18.4) | global shortcuts, full key control |
| `notifications` | Web Push + `Notification` API | native notifications |
| `install` | held `beforeinstallprompt` ("Install app" in the account menu); iOS Share-menu hint | reports "installed" (no entry) |
| `updates` | service worker in prompt mode: new version at launch, else a Reload banner | the wrapper's own updater |
| `network` | `navigator.onLine` and its events | the same, or the OS's network state |

A thin Tauri 2 wrapper (smaller, Rust) is the likely choice over Electron (§24 D-26); it only
loads the hosted app and implements the three adapters.
