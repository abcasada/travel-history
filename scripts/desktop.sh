#!/usr/bin/env bash
# ./dev desktop …: build and test the desktop wrapper (desktop/, D-470) in a pinned Rust +
# WebKitGTK container with the Tauri CLI. Nothing is installed on the host (rule 9).
#
# The image is tagged with a hash of its Dockerfile, so lanes share it. Cargo's registry and
# the build output live in var/desktop/ (git-ignored, per checkout). Memory: one container
# capped at DESKTOP_BUILD_MEMORY (default 3072m, no swap) and DESKTOP_JOBS parallel compiler
# jobs (default 2). Each run prints the container's peak memory and its time.
set -euo pipefail
# shellcheck source=scripts/stack.sh
source "$(dirname "$0")/stack.sh"
cd "$REPO_ROOT"

dockerfile=desktop/docker/Dockerfile
tag="travel-history-desktop:$(sha256sum "$dockerfile" | cut -c1-12)"
cache="${DESKTOP_CACHE_DIR:-$REPO_ROOT/var/desktop}"
memory="${DESKTOP_BUILD_MEMORY:-3072m}"
jobs="${DESKTOP_JOBS:-2}"
bundle_dir=var/desktop/target/release/bundle

usage() {
  cat <<'HELP'
./dev desktop build      the Linux package (.deb) in var/desktop/target/release/bundle/deb/
./dev desktop test       unit tests of desktop/core (origin, navigation, watched-folder scope),
                         clippy over it and rustfmt over desktop/
./dev desktop check      clippy over the Tauri app (compiles it without bundling)
./dev desktop smoke [server-url]  start the built app under Xvfb: the setup page, then the
                         server (default: this checkout's Vite dev server); screenshots in e2e/out/
./dev desktop fmt        format desktop/ with rustfmt
./dev desktop cargo <args>  any cargo command in desktop/
./dev desktop image      build the image only
./dev desktop clean      delete the build output (keeps the crate cache)
HELP
}

ensure_image() {
  docker image inspect "$tag" >/dev/null 2>&1 && return 0
  echo "building $tag (once per Dockerfile change; compiles the Tauri CLI, ~15 min)"
  docker build -t "$tag" -f "$dockerfile" desktop/docker
}

# Runs a command in desktop/ inside the container; extra docker options before `--`.
run() {
  local opts=()
  while [ $# -gt 0 ] && [ "$1" != -- ]; do opts+=("$1"); shift; done
  [ "${1:-}" = -- ] && shift
  ensure_image
  mkdir -p "$cache/cargo" "$cache/target" "$cache/home"
  # Files on tmpfs count against the container's memory (item 44's lesson).
  [ "$(findmnt -n -o FSTYPE --target "$cache" 2>/dev/null)" = tmpfs ] \
    && die "DESKTOP_CACHE_DIR $cache is on tmpfs; use a directory on disk (e.g. under var/)"
  docker run --rm --init --user "$(id -u):$(id -g)" \
    --memory "$memory" --memory-swap "$memory" \
    -e HOME=/cache/home -e CARGO_HOME=/cache/cargo -e CARGO_TARGET_DIR=/cache/target \
    -e CARGO_BUILD_JOBS="$jobs" -e CARGO_TERM_COLOR=never -e CI=true \
    -v "$REPO_ROOT/desktop:/src" -v "$cache:/cache" -w /src "${opts[@]}" "$tag" \
    bash -c 'start=$SECONDS; status=0
      ( max=0; while :; do a=$(awk "/^anon /{print \$2}" /sys/fs/cgroup/memory.stat 2>/dev/null || echo 0)
          [ "${a:-0}" -gt "$max" ] && max=$a && echo "$max" >/tmp/anon-peak; sleep 1; done ) &
      sampler=$!
      "$@" || status=$?
      kill "$sampler" 2>/dev/null || true
      anon=$(cat /tmp/anon-peak 2>/dev/null || echo 0)
      echo "desktop: $((SECONDS - start)) s, peak anon memory $((anon / 1048576)) MiB (cap '"$memory"', '"$jobs"' jobs)"
      kills=$(awk "/^oom_kill /{print \$2}" /sys/fs/cgroup/memory.events 2>/dev/null || echo 0)
      [ "${kills:-0}" -gt 0 ] && echo "desktop: the memory cap killed $kills process(es); lower DESKTOP_JOBS or raise DESKTOP_BUILD_MEMORY"
      exit $status' desktop "$@"
}

cmd="${1:-help}"; shift || true
case "$cmd" in
  build)
    run -w /src/app -- cargo tauri build --ci --bundles deb "$@"
    ls -1 "$bundle_dir"/deb/*.deb 2>/dev/null | sed 's/^/package: /'
    ;;
  test)
    run -- bash -c 'cargo test --locked -p travel-desktop-core \
      && cargo clippy --locked -p travel-desktop-core --all-targets -- -D warnings \
      && cargo fmt --all --check'
    ;;
  check)  run -- cargo clippy --locked -p travel-desktop "$@" -- -D warnings ;;
  smoke)
    binary="$cache/target/release/travel-history"
    [ -x "$binary" ] || die "no build yet: ./dev desktop build"
    vite="$(env_file_value .env TRAVEL_VITE_PORT)"
    server="${1:-http://127.0.0.1:${vite:-5173}}"
    mkdir -p e2e/out
    ensure_image
    # Root in a throwaway container: it installs Xvfb there. Host network: the dev stack's
    # ports are on 127.0.0.1.
    docker run --rm --network host --memory 2g -e SERVER="$server" -e OWNER="$(id -u):$(id -g)" \
      -v "$cache/target/release:/app:ro" -v "$REPO_ROOT/desktop/smoke:/smoke:ro" \
      -v "$REPO_ROOT/e2e/out:/out" "$tag" bash /smoke/run.sh
    ;;
  fmt)    run -- cargo fmt --all ;;
  cargo)  run -- cargo "$@" ;;
  image)  ensure_image ;;
  clean)  rm -rf "$cache/target" desktop/app/gen ;;
  help|*) usage ;;
esac
