#!/usr/bin/env bash
# Builds the documentation site (Zensical) in a Python container: nothing to install on the host.
#   ./scripts/docs.sh          -> ../Watcher/docs/site/
#   ./scripts/docs.sh serve    -> http://localhost:8000, rebuilt when a page changes
#                                 (run it again after a change of the README: the pages are cut from it once)
set -Eeuo pipefail

cd "$(dirname "$0")/.."
WATCHER_SRC="$(cd ../Watcher && pwd)"
DOCS_PORT="${DOCS_PORT:-8000}"

if [ "${1:-build}" = "serve" ]; then
    ZENSICAL="zensical serve --dev-addr 0.0.0.0:8000"
    PUBLISH=(--name watcher-docs -p "127.0.0.1:${DOCS_PORT}:8000")
    echo "📚 Documentation on http://localhost:${DOCS_PORT} (Ctrl+C to stop)"
else
    ZENSICAL="zensical build"
    PUBLISH=()
fi

# From a terminal: -it, so that Ctrl+C reaches the container; --init passes the signal on to zensical
TTY_FLAGS=()
[ -t 0 ] && TTY_FLAGS=(-it)

docker run --rm --init "${TTY_FLAGS[@]}" "${PUBLISH[@]}" \
    --user "$(id -u):$(id -g)" \
    -e HOME=/tmp \
    -e HTTP_PROXY="${HTTP_PROXY:-}" -e HTTPS_PROXY="${HTTPS_PROXY:-}" -e NO_PROXY="${NO_PROXY:-}" \
    -v "${WATCHER_SRC}:/src" -w /src/docs \
    python:3.12-slim \
    sh -c "pip install --quiet --user --no-warn-script-location --disable-pip-version-check -r ../requirements-docs.txt \
           && python build_pages.py && exec /tmp/.local/bin/${ZENSICAL}"

[ "${1:-build}" = "serve" ] || echo "✅ Documentation built in Watcher/docs/site/ (open Watcher/docs/site/index.html)"
