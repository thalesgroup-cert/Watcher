#!/usr/bin/env bash
# Builds the documentation site (Zensical) in a Python container: nothing to install on the host.
#   ./scripts/docs.sh          -> ../Watcher/docs/site/
#   ./scripts/docs.sh serve    -> http://localhost:8000, rebuilt when a page changes
#                                 (run it again after a change of the README: the pages are cut from it once)
set -Eeuo pipefail

cd "$(dirname "$0")/.."
# The container comes from compose_tools.yaml: Docker Compose gives it the proxy of deployment/.env
TOOLS=(docker compose -f compose_tools.yaml)
# The site written in the sources belongs to you
export DEV_UID DEV_GID
DEV_UID="$(id -u)"
DEV_GID="$(id -g)"

if [ "${1:-build}" = "serve" ]; then
    echo "📚 Documentation on http://localhost:${DOCS_PORT:-8000} (Ctrl+C to stop)"
    exec "${TOOLS[@]}" run --rm --service-ports --name watcher-docs docs zensical serve --dev-addr 0.0.0.0:8000
fi

"${TOOLS[@]}" run --rm docs
echo "✅ Documentation built in Watcher/docs/site/ (open Watcher/docs/site/index.html)"
