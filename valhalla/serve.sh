#!/bin/sh
# The desktop's Valhalla service (valhalla/compose.desktop.yaml, docs/valhalla-desktop.md):
# waits for the first build, serves `current`, and exits when a rebuild moves `current` so
# Docker's restart policy starts it again on the new tiles. The old build stays on disk (the
# newest two are kept), so the running process never loses its tiles.
threads="${1:-4}"
while [ ! -e /data/current/valhalla.json ]; do sleep 30; done
serving="$(readlink /data/current)"
echo "serving $serving with $threads threads"
valhalla_service /data/current/valhalla.json "$threads" &
pid=$!
# valhalla_service ignores SIGTERM; it only reads tiles, so killing it outright is safe.
trap 'kill -KILL "$pid" 2>/dev/null; exit 0' TERM INT
while kill -0 "$pid" 2>/dev/null; do
  sleep 60 & wait $!   # interruptible, so `docker stop` is quick
  if [ "$(readlink /data/current)" != "$serving" ]; then
    echo "current moved to $(readlink /data/current): restarting on the new build"
    kill -KILL "$pid"; exit 0
  fi
done
wait "$pid"
