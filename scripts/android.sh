#!/usr/bin/env bash
# ./dev android …: build and test the Android companion (android/, D-310) in a pinned JDK +
# Android SDK container. Nothing is installed on the host (rule 9).
#
# The image is tagged with a hash of its Dockerfile, so lanes share it and never retag
# anything. Gradle's caches and the debug signing key live in var/android/ (git-ignored, per
# checkout). Memory: one container capped at ANDROID_BUILD_MEMORY (default 2560m, no swap), a
# Gradle JVM heap of 1280 MiB, one worker, no daemon left running, Kotlin compiled in-process
# (android/gradle.properties). Each run prints the container's peak memory and its time.
set -euo pipefail
# shellcheck source=scripts/stack.sh
source "$(dirname "$0")/stack.sh"
cd "$REPO_ROOT"

dockerfile=android/docker/Dockerfile
tag="travel-history-android:$(sha256sum "$dockerfile" | cut -c1-12)"
# ANDROID_CACHE_DIR (absolute, on disk) swaps in another Gradle cache + debug key directory, e.g.
# an empty one to prove the build and the verification metadata work from nothing.
cache="${ANDROID_CACHE_DIR:-$REPO_ROOT/var/android}"
memory="${ANDROID_BUILD_MEMORY:-2560m}"
apk=android/app/build/outputs/apk/debug/app-debug.apk

usage() {
  cat <<'HELP'
./dev android build        debug APK (android/app/build/outputs/apk/debug/app-debug.apk),
                           signed with the checkout's debug key (var/android/user/.android/debug.keystore)
./dev android test         JVM unit tests (:core, :app); reports in android/*/build/reports/tests/
./dev android release      release APK signed with Adam's key (ANDROID_SIGNING_DIR, default
                           ~/apps/travel-history-prod/android-signing: release.jks + signing.properties)
./dev android verify-deps  rewrite gradle/verification-metadata.xml after a dependency change
./dev android gradle <args>  any Gradle task in the container
./dev android image        build the image only
./dev android clean        delete the build outputs (keeps the Gradle cache)
HELP
}

ensure_image() {
  docker image inspect "$tag" >/dev/null 2>&1 && return 0
  echo "building $tag (once per Dockerfile change)"
  docker build -t "$tag" -f "$dockerfile" android/docker
}

# Runs Gradle in the container; extra docker options before `--`.
gradle_run() {
  local opts=()
  while [ $# -gt 0 ] && [ "$1" != -- ]; do opts+=("$1"); shift; done
  [ "${1:-}" = -- ] && shift
  ensure_image
  mkdir -p "$cache/gradle" "$cache/user"
  # Files on tmpfs are charged to the container's memory as shmem: a cache there fills the cap
  # with downloads and the memory cap kills Gradle (item 44's lesson).
  [ "$(findmnt -n -o FSTYPE --target "$cache" 2>/dev/null)" = tmpfs ] \
    && die "ANDROID_CACHE_DIR $cache is on tmpfs; use a directory on disk (e.g. under var/)"
  # Memory report: memory.peak is the container cgroup's high-water mark including page cache
  # (reclaimable, so it reaches the cap on long builds without harm); the sampled "anon" peak is
  # what the processes really held, which is what squeezes the host.
  docker run --rm --init --user "$(id -u):$(id -g)" \
    --memory "$memory" --memory-swap "$memory" \
    -e HOME=/cache/user -e GRADLE_USER_HOME=/cache/gradle -e ANDROID_USER_HOME=/cache/user/.android \
    -e GRADLE_OPTS="-Xmx128m -Dorg.gradle.welcome=never" \
    -v "$REPO_ROOT/android:/src" -v "$cache:/cache" -w /src "${opts[@]}" "$tag" \
    bash -c 'start=$SECONDS; status=0
      ( max=0; while :; do a=$(awk "/^anon /{print \$2}" /sys/fs/cgroup/memory.stat 2>/dev/null || echo 0)
          [ "${a:-0}" -gt "$max" ] && max=$a && echo "$max" >/tmp/anon-peak; sleep 1; done ) &
      sampler=$!
      gradle --no-daemon --console=plain "$@" || status=$?
      kill "$sampler" 2>/dev/null || true
      peak=$(cat /sys/fs/cgroup/memory.peak 2>/dev/null || echo 0); anon=$(cat /tmp/anon-peak 2>/dev/null || echo 0)
      echo "android: $((SECONDS - start)) s, peak anon memory $((anon / 1048576)) MiB, cgroup peak incl. cache $((peak / 1048576)) MiB (cap '"$memory"')"
      kills=$(awk "/^oom_kill /{print \$2}" /sys/fs/cgroup/memory.events 2>/dev/null || echo 0)
      [ "${kills:-0}" -gt 0 ] && echo "android: the memory cap killed $kills process(es); see docs/design/resource-budget.md §21.11"
      exit $status' gradle "$@"
}

cmd="${1:-help}"; shift || true
case "$cmd" in
  build)
    gradle_run -- :app:assembleDebug "$@"
    echo "APK: $apk"
    ;;
  test)
    gradle_run -- :core:test :app:testDebugUnitTest "$@"
    ;;
  release)
    dir="${ANDROID_SIGNING_DIR:-$HOME/apps/travel-history-prod/android-signing}"
    [ -f "$dir/release.jks" ] && [ -f "$dir/signing.properties" ] \
      || die "no release key in $dir (release.jks + signing.properties; docs/android.md \"Release signing\")"
    gradle_run -v "$dir:/signing:ro" -e TRAVEL_SIGNING_DIR=/signing -- :app:assembleRelease "$@"
    echo "APK: android/app/build/outputs/apk/release/app-release.apk"
    ;;
  verify-deps)
    # Every artifact the build and the tests resolve, with its SHA-256 (Gradle dependency
    # verification): a changed or substituted download then fails the build.
    # Run it with an empty cache (ANDROID_CACHE_DIR): with a warm one, Gradle leaves out BOMs and
    # parent POMs it doesn't fetch again, and a fresh checkout then fails verification.
    # Two Gradle runs, so each JVM holds one build type; the second adds to the file the first
    # wrote.
    gradle_run -- --write-verification-metadata sha256 :app:assembleDebug :core:test \
      :app:testDebugUnitTest "$@"
    gradle_run -- --write-verification-metadata sha256 :app:assembleRelease "$@"
    ;;
  gradle) gradle_run -- "$@" ;;
  image)  ensure_image ;;
  clean)  rm -rf android/build android/app/build android/core/build android/.gradle ;;
  help|*) usage ;;
esac
