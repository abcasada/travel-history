#!/usr/bin/env bash
# North America Valhalla on a Docker Desktop (WSL2) machine, serving the production app over the
# home LAN (docs/valhalla-desktop.md, D-520). Needs only Docker and this repository: no .env, no
# app stack. Run it as `./dev valhalla desktop <command>` or `valhalla/desktop.sh <command>`.
#
#   go        build North America in the background, then serve it on port 8002 (the one command)
#   progress  where the build is: stage, last log lines, disk, memory, service health
#   logs      follow the build log (Ctrl+C stops following, not the build)
#   smoke     /status plus four routes across the continent
#   up        (re)start the service on the current build
#   down      stop the service (the build directory stays)
#   stop-build  stop a running build (its directory is removed on the next go)
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p data

# Tuned for a 24-core machine with a 26 GB WSL2 VM (the decision in D-520 and the guide):
# 8 threads keeps the estimated peak near 20 GB inside a 24 GB container limit; swap is the
# insurance. Every value can be overridden from the environment.
export VALHALLA_PBF_URL="${VALHALLA_PBF_URL:-https://download.geofabrik.de/north-america-latest.osm.pbf}"
export VALHALLA_BUILD_THREADS="${VALHALLA_BUILD_THREADS:-8}"
export VALHALLA_BUILD_MEM_LIMIT="${VALHALLA_BUILD_MEM_LIMIT:-24g}"
export VALHALLA_SERVER_THREADS="${VALHALLA_SERVER_THREADS:-4}"
export VALHALLA_MEM_LIMIT="${VALHALLA_MEM_LIMIT:-4g}"
export VALHALLA_SKIP_DOWNLOAD="${VALHALLA_SKIP_DOWNLOAD:-0}"
export VALHALLA_UID="${VALHALLA_UID:-$(id -u)}" VALHALLA_GID="${VALHALLA_GID:-$(id -g)}"
# Overridable only so the scripts can be tested on the server without touching its Valhalla.
export VALHALLA_PUBLISH="${VALHALLA_PUBLISH:-8002}"
project="${VALHALLA_PROJECT:-valhalla}"
builder="$project-na-build"
port="${VALHALLA_PUBLISH##*:}"

vc() { docker compose -p "$project" -f compose.yaml -f compose.desktop.yaml "$@"; }
die() { echo "error: $*" >&2; exit 1; }
build_state() {
  local s
  s=$(docker inspect -f '{{.State.Status}}' "$builder" 2>/dev/null) || s=none
  echo "${s:-none}"
}

preflight() {
  docker info >/dev/null 2>&1 || die "Docker isn't reachable from this shell. Start Docker Desktop and turn on
  Settings > Resources > WSL integration > Ubuntu, then open a new Ubuntu window."
  case "$PWD" in
    /mnt/*) die "the repository is on the Windows drive ($PWD), which makes the build many times
  slower. Clone it into your Linux home instead: cd ~ && git clone <repo url>" ;;
  esac
  mkdir -p data
  local avail_gb mem_gb
  avail_gb=$(df -BG --output=avail data | tail -1 | tr -dc 0-9)
  if [ "${avail_gb:-0}" -lt "${VALHALLA_MIN_FREE_GB:-150}" ]; then
    die "only ${avail_gb} GB free for valhalla/data; North America needs about 150 GB during the build"
  fi
  mem_gb=$(awk '/^MemTotal:/{printf "%d", $2/1048576}' /proc/meminfo)
  if [ "${mem_gb:-0}" -lt 24 ]; then
    echo "warning: this WSL VM has ${mem_gb} GB of memory; the build is tuned for 26 GB (.wslconfig memory=26GB)."
    echo "         With less, set fewer threads: VALHALLA_BUILD_THREADS=4 ./dev valhalla desktop go"
  fi
}

case "${1:-help}" in
  go)
    preflight
    [ "$(build_state)" = running ] && die "a build is already running: ./dev valhalla desktop progress"
    docker rm -f "$builder" >/dev/null 2>&1 || true
    # The service starts first and waits for the build (valhalla/serve.sh); it picks up every
    # later build by itself.
    vc up -d valhalla
    # Detached and owned by Docker, not this terminal: closing the window doesn't stop it.
    vc run -d --name "$builder" build >/dev/null
    cat <<EOF

Build started in the background ($VALHALLA_BUILD_THREADS threads, ${VALHALLA_BUILD_MEM_LIMIT} limit), from
$VALHALLA_PBF_URL
You can close this window. Check on it any time with:
  ./dev valhalla desktop progress
When it finishes, the service loads it by itself within a minute; then run:
  ./dev valhalla desktop smoke
Following the log now (Ctrl+C stops following, not the build):

EOF
    docker logs -f "$builder"
    ;;
  progress|status)
    state=$(build_state)
    echo "== build: $state"
    if [ "$state" != none ]; then
      docker inspect -f 'started {{.State.StartedAt}}  finished {{.State.FinishedAt}}  exit code {{.State.ExitCode}}  out of memory: {{.State.OOMKilled}}' "$builder"
      echo "-- current stage (the last '==' line) and the newest log lines:"
      docker logs "$builder" 2>&1 | grep '^== ' | tail -1 || true
      docker logs --tail 12 "$builder" 2>&1
      if [ "$state" = exited ] && [ "$(docker inspect -f '{{.State.ExitCode}}' "$builder")" != 0 ]; then
        echo "!! the build failed: see docs/valhalla-desktop.md 'If the build fails'"
      fi
    fi
    if [ "$state" = running ]; then
      echo "-- memory and CPU now:"
      docker stats --no-stream --format '{{.Name}}  mem {{.MemUsage}}  cpu {{.CPUPerc}}' "$builder" || true
    fi
    echo "== disk"
    du -sh data/pbf data/builds/* 2>/dev/null || true
    df -h data | tail -1
    echo "== memory (whole WSL VM)"
    free -g | head -3
    echo "== service"
    vc ps valhalla
    cat data/current/BUILD_INFO.json 2>/dev/null || echo "no finished build yet"
    curl -fsS -m 5 "http://localhost:$port/status" 2>/dev/null && echo || echo "not answering on port $port yet"
    ;;
  logs)  docker logs -f --tail 50 "$builder" ;;
  smoke)
    curl -fsS -m 10 "http://localhost:$port/status" >/dev/null || die "nothing answers on localhost:$port (./dev valhalla desktop progress)"
    echo "status: $(curl -fsS -m 10 "http://localhost:$port/status")"
    fail=0
    # Public city centres only (no personal places): lower 48, Quebec, Alaska, Mexico.
    while read -r name a_lat a_lon b_lat b_lon; do
      body="{\"locations\":[{\"lat\":$a_lat,\"lon\":$a_lon},{\"lat\":$b_lat,\"lon\":$b_lon}],\"costing\":\"auto\",\"units\":\"kilometers\"}"
      t0=$(date +%s%N)
      out=$(curl -sS -m 60 -H 'Content-Type: application/json' -d "$body" "http://localhost:$port/route" || true)
      ms=$(( ($(date +%s%N) - t0) / 1000000 ))
      km=$(printf '%s' "$out" | grep -o '"length":[0-9.]*' | tail -1 | cut -d: -f2 || true)
      if [ -n "$km" ]; then printf 'ok    %-28s %8s km  %6s ms\n' "$name" "$km" "$ms"
      else printf 'FAIL  %-28s %s\n' "$name" "$(printf '%s' "$out" | head -c 200)"; fail=1; fi
    done <<'ROUTES'
Wichita->Salina 37.6872 -97.3301 38.8403 -97.6114
Montreal->Quebec_City 45.5017 -73.5673 46.8139 -71.2080
Anchorage->Fairbanks 61.2181 -149.9003 64.8378 -147.7164
Mexico_City->Puebla 19.4326 -99.1332 19.0414 -98.2063
ROUTES
    exit "$fail"
    ;;
  up)    vc up -d --force-recreate valhalla && vc ps valhalla ;;
  down)  vc stop valhalla ;;
  stop-build) docker rm -f "$builder" >/dev/null && echo "build stopped; its directory is removed on the next go" ;;
  *)     sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//' ;;
esac
