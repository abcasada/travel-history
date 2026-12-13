# The installed app (PWA)

Work-order item 32a, D-130; design in [design/ui.md §18.5](design/ui.md) and
[design/android-desktop.md §19.2](design/android-desktop.md).

The SPA under `/app/` installs as an app on Android, iOS, Windows and Linux. What ships:

- **Manifest** (`/app/manifest.webmanifest`, public, D-59): id, start URL and scope `/app/`,
  standalone display, theme and background colours, 192 and 512 px icons plus a maskable one.
- **iOS tags** in `index.html`: `apple-touch-icon` (180 px), `apple-mobile-web-app-capable`,
  title "Travel", status bar `default`. No per-device startup images: iOS shows a plain
  screen for a moment while the app opens.
- **Service worker** (`/app/sw.js`, Workbox via vite-plugin-pwa): precaches the app shell only
  (the built HTML, JS, CSS, icons). It caches no API response and no map tile, and never
  answers anything outside `/app/`, so `/api/` 401s and the redirect to `/auth/login` reach the
  page unchanged.
- **Offline:** a reload without a network shows the shell with "You're offline"; the app carries
  on by itself when the network returns. While signed in, losing the network shows "Offline.
  Saving needs a connection." at the bottom.
- **Updates:** a new version installs in the background. If the page hasn't been touched yet
  (a fresh launch), it switches at once; otherwise a "A new version of Travel History is ready.
  Reload" bar appears. Open pages check hourly and when brought back to the front (at most
  every 10 minutes).
- **Install entry:** the account menu (the Me tab on a phone, D-150) shows "Install app" where the browser offers it
  (Chrome and Edge on Android, Windows, Linux), and "To install, tap Share, then Add to Home
  Screen" on iPhone and iPad. Installed, it shows neither.
- **Notifications (Web Push, item 37, D-370):** where the server has a VAPID key, the same menu
  offers "Turn on notifications on this device"; the browser asks for permission only after
  that click. On, it offers "Send a test notification" and "Turn off notifications". The worker
  imports `/app/push-sw.js` (public like `sw.js`, code only, no caching): a push shows "Travel
  History" with a short text; tapping it (or "Review" on Android and desktop) opens the page in
  the app. On iPhone and iPad notifications work only in the installed app (iOS 16.4 or later);
  in Safari the menu says to install first. Turning them on is per device.

## Automated checks

`./dev e2e` ends with the PWA check (`scripts/e2e-pwa.sh`, `e2e/pwa.mjs`): it builds the SPA,
serves the build from a one-off copy of the dev `web` container on `127.0.0.1:<web port + 6>`
(WhiteNoise, the login wall and D-107's headers, as production serves it), and checks in
headless Chrome: the manifest and icons, the iOS tags, the CSP on `sw.js` and `index.html`, the
worker's scope and precache, that `push-sw.js` is served and imported by `sw.js`, the install
entry, the notifications control where the stack has a VAPID key (without asking for
permission), an offline reload, recovery, and that after sign-out the shell shows Sign in with
no API response in any cache. `./dev e2e --no-pwa` skips
it. The dev server (Vite, port 5173) has no service worker.

## Testing on real devices (Adam, later)

A service worker needs a secure context: HTTPS, or `localhost`. Until go-live the way in is an
SSH port-forward to the production stack (Q-8 (a); [production.md](production.md) "Signing in
before go-live"), after a production deploy that includes item 32a. Signing in needs the
Authentik provider (40c-2); without it the installed app opens on its Sign in screen, which
still tests install, icons, offline and updates.

**Windows or Linux desktop (Chrome or Edge):**

1. `ssh -N -L 8784:127.0.0.1:8784 <user>@<server>`
2. Open `http://localhost:8784/app/`, sign in.
3. Install: the install icon in the address bar, or the account menu's "Install app". The app
   opens in its own window with the blue icon and the title "Travel History".
4. Offline: stop the `ssh` forward, then reload the app window. Expect "You're offline", not a
   browser error page. Start the forward again: the app carries on.

**Android (Chrome):** run the same forward on the phone, for example from Termux
(`pkg install openssh`, then the `ssh -N -L …` line above), keep it running, and open
`http://localhost:8784/app/` in Chrome. Install from the account menu or Chrome's menu ("Add to
Home screen" / "Install app"). The home-screen icon should be the full-bleed blue (maskable)
one. Offline test: stop the forward (or airplane mode) and open the app.

**iPhone or iPad (Safari):** an SSH app with local port forwarding (for example Termius) can
forward `localhost:8784`, but iOS suspends it in the background and Safari drops the `Secure`
session cookie on plain-HTTP localhost, so sign-in loops there. Before go-live, check only:
Share → Add to Home Screen shows the "Travel" title and the icon, and the app opens full screen
on its Sign in screen. The full iOS test (sign-in, offline, updates) waits for the HTTPS host
after go-live.

**Update test (any platform):** with the installed app open and used, deploy a newer commit;
within an hour, or on bringing the app back to the front after 10 minutes, the "A new version …
Reload" bar appears; Reload opens the new version. Closing and reopening the app instead picks
it up at launch with no bar.

**Notifications (after go-live, HTTPS; production needs its VAPID key first, go-live.md "Phone
notifications"):** on each device, in the account menu or the Me tab, choose "Turn on
notifications on this device", allow them, then "Send a test notification". Expect "Travel
History" with "Notifications work on this device" within seconds, also with the app closed. Tap it:
the app opens. On Android and desktop, a request to join shows a "Review" button that opens the
request. On iPhone, do this in the installed app; in Safari the menu says to install first.

What to report: the platform and browser, whether install worked, how the icon looks, whether
the offline screen appeared, and whether the test notification arrived and opened the app.
