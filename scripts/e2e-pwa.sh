#!/usr/bin/env bash
# The PWA part of ./dev e2e (work-order item 32a, D-130). The dev server (Vite) has no service
# worker, so this builds the SPA and serves the build from a one-off copy of the dev `web`
# container (SPA_ROOT, as the production image does: WhiteNoise, the login wall, D-107's
# headers) on 127.0.0.1:<TRAVEL_WEB_PORT + 6>, then runs e2e/pwa.mjs in the browser ./dev e2e
# started. Uses the stack's database and mock provider; the container is removed afterwards.
#
#   scripts/e2e-pwa.sh <cdp-port> <oidc-port>
set -euo pipefail
# shellcheck source=scripts/stack.sh
source "$(dirname "$0")/stack.sh"
cd "$REPO_ROOT"

cdp="$1" oidc_port="$2"
web="$(env_file_value .env TRAVEL_WEB_PORT)"
port=$((${web:-8780} + 6))
name="travel-e2e-spa${LANE_ITEM:+-$LANE_ITEM}"
node_image=node:24.22.0-trixie-slim@sha256:a6155384446670e9719bdc4fd0ebe4d4b29fb32a8d6aa523da3547a6cfbcf22c

echo "PWA check: building the SPA"
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e npm_config_update_notifier=false \
  -v "$REPO_ROOT/frontend:/src" -w /src "$node_image" npm run build >/dev/null

docker rm -f "$name" >/dev/null 2>&1 || true
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
dev_compose run -d --rm --no-deps --name "$name" -p "127.0.0.1:$port:8000" \
  -v "$REPO_ROOT/frontend/dist:/spa/app:ro" -e SPA_ROOT=/spa \
  web python manage.py runserver --noreload 0.0.0.0:8000 >/dev/null

echo "PWA check: http://localhost:$port/app/"
# localhost, not 127.0.0.1: the session cookie and the mock provider's issuer use that name.
# In the browser's network namespace when ./dev e2e isolated it (E2E_RUNNER_NET, item 43f).
docker run --rm --network "${E2E_RUNNER_NET:-host}" --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -e CDP_PORT="$cdp" -e OIDC_PORT="$oidc_port" \
  -v "$REPO_ROOT/e2e:/w" -w /w "$node_image" node pwa.mjs "http://localhost:$port"
