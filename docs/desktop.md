# Desktop app: build, install, first run

The desktop app (`desktop/`; design [android-desktop.md](design/android-desktop.md) §19.2,
D-470) is a thin Tauri 2 window on your Travel History server. It shows the same web app as the
browser and adds a few things a browser can't: a native save dialog, a watched folder for new
Google Timeline exports, native notifications, and a shortcut that brings the window to the
front from any app. It holds no data of its own: everything stays on the server.

## Build

Everything runs in a container, as for the Android app. Nothing is installed on the host.

```
./dev desktop build    # Linux package: var/desktop/target/release/bundle/deb/Travel History_<version>_amd64.deb
./dev desktop test     # unit tests of desktop/core and rustfmt
```

The first run builds the image `travel-history-desktop:<hash>` (Rust 1.99.1 on Debian 12, the
WebKitGTK 4.1 and GTK 3 headers, and the Tauri CLI 2.12.6 compiled in the image; about 22
minutes once) and downloads the crates into `var/desktop/` (per checkout, git-ignored). Each run
prints its time and peak memory. Measured figures are in
[resource-budget.md](design/resource-budget.md) §21.12.

Memory: the container is capped at 3 GiB without swap (`DESKTOP_BUILD_MEMORY`) with two compiler
jobs (`DESKTOP_JOBS`). Check `free -m` first when a lane is running tests: keep 2 GiB available.

`./dev desktop smoke [server-url]` starts the built app under Xvfb in a throwaway container,
first on its setup page, then on the server (default: this checkout's Vite dev server), and
fails if it exits; screenshots in `e2e/out/desktop-*.png`.

Other commands: `./dev desktop check` runs clippy over the app (compiling it without packaging), `./dev desktop fmt`
formats the Rust code, `./dev desktop cargo <args>` runs any cargo command, `./dev desktop clean`
deletes the build output (keeps the crate cache), `./dev desktop image` builds only the image.

## Install on Linux

The package is built on Debian 12, so it installs on Debian 12 or newer and Ubuntu 22.04 or
newer (anything with WebKitGTK 4.1). Copy the `.deb` to the computer, then:

```
sudo apt install ./Travel\ History_0.1.0_amd64.deb
```

apt installs the libraries it needs (WebKitGTK 4.1, GTK 3). The app appears as **Travel
History** in the applications menu (`travel-history` on the command line). To remove it:
`sudo apt remove travel-history`.

## First run

1. The app asks for your server's address. Type it the way you'd type it in a browser, for
   example `https://travel.example.com` (before go-live, over the SSH forward from
   [production.md](production.md) "Signing in before go-live": `http://localhost:8784`; the dev
   stack: `http://<lan-host>:8780`). Plain `http://` is accepted only for this computer, a
   private address or a LAN name; anything else must be `https://`.
2. Choose **Open**. The app restarts on that server and shows its Sign in page. Sign in as in a
   browser: Authentik's pages open in the same window and bring you back. Links to any other
   site open in your normal browser.
3. To change the server later: **Travel → Change server…** in the window's menu (Cancel goes
   back). The app restarts on the new server; you sign in there again.

## What it adds

- **Watched folder (off until you pick one):** on **Raw history**, under the Import button,
  **Watch a folder…** opens the system's folder dialog. Pick the folder your Timeline exports
  land in (a dedicated one is best: every new `.json` file in it is offered). New exports are
  listed there with **Import** and **Ignore**, and a notification says when one arrives
  (exports already in the folder are listed but not announced). Nothing is uploaded until you
  choose Import; the upload is the same resumable one as the browser's. The app reads only
  `.json` files directly in that folder, never subfolders or linked files. **Stop watching**
  turns it off.
- **Save dialog:** reports the app makes (the spreadsheet import's check report) ask where to
  save instead of going to Downloads.
- **Notifications:** new Timeline exports in the watched folder, and "Timeline uploaded" when an
  upload finishes while the window is in the background. Notifications from the server (Web
  Push: offers, requests) reach browsers and phones only: turn them on there.
- **Shortcut:** in the account menu (the Me tab in the phone layout), tick **Show Travel with
  Ctrl+Alt+Shift+T from any app**. Off by default. On Linux it works under X11; most Wayland
  desktops don't let apps register system-wide shortcuts.
- **Install and updates:** the app is the installed app, so the menu shows no Install entry.
  The web app inside it updates itself as in a browser (the "new version" bar). The desktop
  app itself has no auto-updater (it would need a signing key and a place to publish updates):
  install a newer `.deb` over the old one when there is one.

Where it keeps things: the server address, the watched folder, the shortcut setting and the
list of exports already imported or ignored in `~/.config/com.adamcasada.travel.desktop/settings.json`;
the sign-in cookie and page cache in WebKitGTK's store under
`~/.local/share/com.adamcasada.travel.desktop/`. Removing both forgets everything.

## Windows and macOS

- **Windows:** not built yet. Tauri's Windows build needs the MSVC toolchain and Windows SDK
  (cross-compiling from Linux uses `cargo-xwin`, which downloads Microsoft's CRT and SDK under
  Microsoft's licence, plus NSIS for the installer). That is a separate image of several GB
  and a licence acceptance, so it waits until there's a Windows computer to run it on. Two ways
  when wanted: (a) on a Windows PC with Rust and the Visual Studio Build Tools:
  `cargo install tauri-cli --version 2.12.6 --locked`, then in `desktop/app`:
  `cargo tauri build --bundles nsis`; (b) a cross-compiling image (Debian + `clang`, `lld`,
  `llvm`, `nsis`, `cargo-xwin`, target `x86_64-pc-windows-msvc`) and
  `cargo tauri build --runner cargo-xwin --target x86_64-pc-windows-msvc --bundles nsis`.
  WebView2 ships with Windows 10 and 11.
- **macOS:** Apple's SDK and code signing exist only on a Mac, so it can't be built here. On a
  Mac with Xcode's command-line tools and Rust: `cargo install tauri-cli --version 2.12.6
  --locked`, then `cargo tauri build --bundles dmg` in `desktop/app`. Unsigned, macOS shows
  "can't be opened" the first time: right-click → Open. Signing and notarising need an Apple
  Developer account (Adam's decision; not needed for his own Mac).

Checked on Linux in the build container (2026-12-14, under Xvfb against a lane's dev stack):
the setup page and its address check, the restart onto the server, Sign in through the mock
provider in the window and back, the map (MapLibre on WebKitGTK, software GL), the account's
pages, and the watched folder end to end (a synthetic export listed, `notes.txt` left out,
Import read it through the app and the server imported it, then it was no longer offered).

Checks to make on each new platform (they can't be tested in the build container): the Sign in
round trip through Authentik, a link to another site opening the normal browser,
`window.confirm` dialogs (deleting a note asks first), the map, the watched folder's
notification, and the shortcut.
