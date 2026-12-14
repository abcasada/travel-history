#!/usr/bin/env bash
# The desktop app's start-up smoke (scripts/desktop.sh smoke): runs the built binary under Xvfb
# in a throwaway container, first with no settings (the setup page), then on SERVER (its Sign
# in page). Screenshots go to /out; fails if the app exits early. Not for signing in: that
# needs clicks at screen positions, which depend on the account's state (docs/desktop.md).
set -euo pipefail
# The screenshots and logs belong to the caller, not root.
trap 'chown "$OWNER" /out/desktop-* 2>/dev/null || true' EXIT
apt-get update -qq >/dev/null
apt-get install -y -qq --no-install-recommends xvfb x11-apps imagemagick dbus-x11 \
  libgl1-mesa-dri >/dev/null 2>&1
Xvfb :99 -screen 0 1400x900x24 >/dev/null 2>&1 &
export DISPLAY=:99
# Containers have no user namespaces for WebKit's sandbox; this throwaway run only loads the
# bundled page and the given server.
export WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS=1 LIBGL_ALWAYS_SOFTWARE=1
sleep 2
config=/tmp/home/.config/com.adamcasada.travel.desktop
status=0

start() { # name, settings JSON or ""
  rm -rf /tmp/home && mkdir -p "$config"
  [ -n "$2" ] && printf '%s' "$2" >"$config/settings.json"
  HOME=/tmp/home XDG_CONFIG_HOME=/tmp/home/.config XDG_DATA_HOME=/tmp/home/.local/share \
    dbus-launch --exit-with-session /app/travel-history >"/out/desktop-$1.log" 2>&1 &
  local pid=$!
  sleep 15
  xwd -root -silent | convert xwd:- "/out/desktop-$1.png"
  if pgrep -x travel-history >/dev/null; then
    echo "desktop smoke: $1 ok (screenshot e2e/out/desktop-$1.png)"
  else
    echo "desktop smoke: $1 FAILED: the app exited (e2e/out/desktop-$1.log)"; status=1
  fi
  pkill -x travel-history 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
}

start setup ""
start server "{\"server\":\"$SERVER\"}"
exit $status
