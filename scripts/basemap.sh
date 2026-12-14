#!/usr/bin/env bash
# The self-hosted regional basemap's fetch command (work-order item 46c, D-480, docs/basemap.md):
#   ./dev basemap fetch <region|W,S,E,N> [--maxzoom N] [--minzoom N] [--build YYYYMMDD]
#                       [--max-mb N] [--allow-large] [--dry-run]
#   ./dev basemap status | assets | remove [region|world|all]
# and the same in production: ./dev prod basemap …
#
# Everything runs in containers: the pinned `pmtiles` CLI cuts an extract straight out of a dated
# Protomaps build over HTTP range requests, so nothing planet-sized ever lands on disk; the
# size guard, the record and the asset download run in the backend image's `tools` container.
# Output goes to <bulk>/reference/basemap (the dev stack's var/bulk, a lane's own, or production's).
set -euo pipefail
# shellcheck source=scripts/stack.sh
source "$(dirname "$0")/stack.sh"

stack="${1:-}"
shift || true
case "$stack" in dev | prod) ;; *) die "usage: scripts/basemap.sh dev|prod <command> (use ./dev basemap …)" ;; esac
cmd="${1:-help}"
shift || true

# go-pmtiles 1.31.2 (2026-07-22), pinned by digest; a static Go binary, no AVX needed (checked on
# this host 2026-12-14).
PMTILES_IMAGE="protomaps/go-pmtiles:v1.31.2@sha256:06574f01f55a78f78f887bc7ebf729a5c093c0d6e17d9876300cfcb0758b59d3"
NODE_IMAGE="node:24.22.0-trixie-slim@sha256:a6155384446670e9719bdc4fd0ebe4d4b29fb32a8d6aa523da3547a6cfbcf22c"
BUILDS_URL="https://build-metadata.protomaps.dev/builds.json"
BUILD_BASE="https://build.protomaps.com"
PMTILES_MEM="${BASEMAP_PMTILES_MEM:-3g}"

if [ "$stack" = dev ]; then
  manage() { dev_compose run --rm --no-deps -T -e LOG_LEVEL=WARNING tools python manage.py "$@"; }
  bulk="$(bulk_dir_of "$REPO_ROOT")"
  bulk="${bulk:-$REPO_ROOT/var/bulk}"
else
  refuse_in_worktree "./dev prod basemap"
  manage() { prod_compose --profile tools run --rm --no-deps -T -e LOG_LEVEL=WARNING tools python manage.py "$@"; }
  prod_check_env_file
  bulk="$(prod_env_value TRAVEL_BULK_DIR)"
  [ -n "$bulk" ] || die "TRAVEL_BULK_DIR isn't set in $PROD_ENV_FILE"
fi
dir="$bulk/reference/basemap"

usage() {
  cat <<'HELP'
./dev basemap fetch <region|W,S,E,N> [options]   cut an extract from the newest Protomaps build
    regions (default --maxzoom): kansas (15), lower48 (13), northamerica (12), world (6)
    or a bounding box "west,south,east,north" in degrees (15)
    --maxzoom N / --minzoom N   zoom range of the extract
    --build YYYYMMDD            a dated build instead of the newest
    --max-mb N                  refuse above N megabytes (default 1000, BASEMAP_MAX_MB)
    --allow-large               accept an extract above that limit (Adam's call; the free-space
                                check still applies)
    --dry-run                   only report the size
./dev basemap status             what is installed and whether the map uses it
./dev basemap assets             fonts and sprites (also fetched by `fetch`)
./dev basemap remove [region|world|all]   delete installed archives
Turn it on with TRAVEL_BASEMAP=on in the stack's env file (docs/basemap.md).
HELP
}

# name -> "bbox default-maxzoom slot"
region_spec() {
  case "$1" in
    kansas) echo "-102.05,36.99,-94.59,40.00 15 region" ;;
    lower48) echo "-125,24.4,-66.9,49.4 13 region" ;;
    northamerica) echo "-170,5,-50,84 12 region" ;;
    world) echo "- 6 world" ;;
    *,*,*,*) echo "$1 15 region" ;;
    *) return 1 ;;
  esac
}

valid_bbox() { [[ "$1" =~ ^-?[0-9]+(\.[0-9]+)?,-?[0-9]+(\.[0-9]+)?,-?[0-9]+(\.[0-9]+)?,-?[0-9]+(\.[0-9]+)?$ ]]; }

latest_build() {
  docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp "$NODE_IMAGE" node -e '
    fetch(process.argv[1], { headers: { "User-Agent": "travel-history-basemap-loader/1.0" } })
      .then((r) => r.json())
      .then((list) => console.log(list.at(-1).key.replace(".pmtiles", "")))
      .catch((e) => { console.error(e.message); process.exit(1); });' "$BUILDS_URL"
}

pmtiles() {  # args...  (the output directory is mounted at /out)
  docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp --memory "$PMTILES_MEM" \
    -v "$dir:/out" "$PMTILES_IMAGE" "$@"
}

fetch() {
  local region="${1:-}" maxzoom="" minzoom="" build="" max_mb="${BASEMAP_MAX_MB:-1000}"
  local allow_large="" dry_run="" spec bbox default_zoom slot name url
  [ -n "$region" ] || { usage; exit 1; }
  shift
  while [ $# -gt 0 ]; do
    case "$1" in
      --maxzoom) maxzoom="${2:?--maxzoom needs a number}"; shift 2 ;;
      --minzoom) minzoom="${2:?--minzoom needs a number}"; shift 2 ;;
      --build) build="${2:?--build needs a date}"; shift 2 ;;
      --max-mb) max_mb="${2:?--max-mb needs a number}"; shift 2 ;;
      --allow-large) allow_large=--allow-large; shift ;;
      --dry-run) dry_run=1; shift ;;
      *) die "unknown option $1 (./dev basemap help)" ;;
    esac
  done
  spec="$(region_spec "$region")" || die "unknown region '$region' (kansas, lower48, northamerica, world, or W,S,E,N)"
  read -r bbox default_zoom slot <<<"$spec"
  if [ "$bbox" != - ]; then valid_bbox "$bbox" || die "bad bounding box '$bbox' (west,south,east,north)"; fi
  maxzoom="${maxzoom:-$default_zoom}"
  [[ "$maxzoom" =~ ^[0-9]+$ ]] && [ "$maxzoom" -le 15 ] || die "--maxzoom must be 0 to 15 (Protomaps builds stop at 15)"
  [ -z "$minzoom" ] || [[ "$minzoom" =~ ^[0-9]+$ ]] || die "--minzoom must be a number"
  [[ "$max_mb" =~ ^[0-9]+$ ]] || die "--max-mb must be a number"
  name="$region"
  [[ "$region" == *,* ]] && name=custom
  mkdir -p "$dir"

  [ -n "$build" ] || { echo "looking up the newest Protomaps build"; build="$(latest_build)"; }
  [[ "$build" =~ ^[0-9]{8}$ ]] || die "unexpected build name '$build'"
  url="$BUILD_BASE/$build.pmtiles"

  local args=(extract "$url")
  local out="/out/.$slot.pmtiles.part"
  [ "$bbox" = - ] || args+=("--bbox=$bbox")
  args+=("--maxzoom=$maxzoom")
  [ -z "$minzoom" ] || args+=("--minzoom=$minzoom")

  echo "estimating $name zoom ${minzoom:-0}-$maxzoom from build $build (reads only the archive's directories)"
  local report estimate free
  report="$(pmtiles "${args[@]}" "$out" --dry-run 2>&1)" || { echo "$report" >&2; die "the dry run failed"; }
  free="$(df -B1 --output=avail "$dir" | tail -1 | tr -d ' ')"
  # The guard prints the estimate in bytes; exit code 3 means refused.
  set +e
  estimate="$(printf '%s\n' "$report" | manage basemap guard --max-mb "$max_mb" --free-bytes "$free" $allow_large)"
  local code=$?
  set -e
  [ "$code" = 0 ] || exit "$code"
  echo "extract size: $((estimate / 1000000)) MB; $((free / 1000000)) MB free here"
  [ -z "$dry_run" ] || { echo "dry run only: nothing downloaded"; return 0; }

  rm -f "$dir/.$slot.pmtiles.part"
  echo "extracting (several minutes for large regions)"
  pmtiles -q "${args[@]}" "$out"  # -q: no progress bar in a log
  pmtiles show "$out" >/dev/null || { rm -f "$dir/.$slot.pmtiles.part"; die "the extract isn't a valid PMTiles archive"; }
  mv -f "$dir/.$slot.pmtiles.part" "$dir/$slot.pmtiles"
  manage basemap record "$slot" --name "$name" --build "$build" --source "$url"
  manage basemap assets
  manage basemap status
  echo
  echo "installed. Turn it on with TRAVEL_BASEMAP=on in the env file, then restart the web service (docs/basemap.md)"
}

case "$cmd" in
  fetch) fetch "$@" ;;
  status) manage basemap status ;;
  assets) mkdir -p "$dir" && manage basemap assets ;;
  remove)
    what="${1:-all}"
    case "$what" in
      region | world) rm -f "$dir/$what.pmtiles" "$dir/$what.json" ;;
      all) rm -f "$dir"/region.pmtiles "$dir"/region.json "$dir"/world.pmtiles "$dir"/world.json ;;
      *) die "remove region, world or all" ;;
    esac
    echo "removed $what"
    ;;
  help | *) usage ;;
esac
