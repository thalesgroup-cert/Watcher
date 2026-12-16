#!/usr/bin/env bash
# The frontend checks, in containers: nothing to install on the host (no Node.js, no Cypress).
#   ./scripts/frontend.sh build          type check + production build (npm run build), as the CI
#   ./scripts/frontend.sh lint           ESLint (npm run lint)
#   ./scripts/frontend.sh test [SPEC]    Cypress e2e tests against the running watcher container (make up or make dev);
#                                        one file: ./scripts/frontend.sh test cypress/e2e/Overview.cy.js
#                                        a slow machine: TIMEOUT=15000 ./scripts/frontend.sh test (ms, Cypress waits 4000)
# build and lint work with or without the stack. The npm dependencies are shared with make dev: same node_modules,
# installed again only when package-lock.json changed (same stamp as the frontend service of compose.dev.yaml).
set -Eeuo pipefail

cd "$(dirname "$0")/.."
if [ -f .env ]; then
    # shellcheck source=/dev/null
    source .env
fi
WEB_CONTAINER="${WEB_CONTAINER:-watcher}"
WATCHER_SRC="$(cd ../Watcher && pwd)"
# The account some specs sign in with (expose.testCredentials of cypress.config.js); the CI creates it
TEST_USER="Watcher"

# From a terminal: -it, so that Ctrl+C reaches the container; --init passes the signal on
TTY_FLAGS=()
[ -t 0 ] && TTY_FLAGS=(-it)

# Runs a command in a Node.js container as the host user, after installing the npm dependencies if needed
node_run() {
    docker run --rm --init "${TTY_FLAGS[@]}" \
        --user "$(id -u):$(id -g)" \
        -e HOME=/tmp \
        -e CYPRESS_INSTALL_BINARY=0 \
        -e HTTP_PROXY="${HTTP_PROXY:-}" -e HTTPS_PROXY="${HTTPS_PROXY:-}" -e NO_PROXY="${NO_PROXY:-}" \
        -v "${WATCHER_SRC}:/src" -w /src \
        node:22-bookworm-slim \
        sh -c "{ cmp -s package-lock.json node_modules/.watcher-dev-install \
                 || { npm ci --no-audit --no-fund && cp package-lock.json node_modules/.watcher-dev-install; }; } \
               && $1"
}

case "${1:-}" in
    build)
        node_run "npm run build"
        echo "✅ Frontend built: type check and production bundle (Watcher/Watcher/frontend/static/frontend)"
        ;;
    lint)
        node_run "npm run lint"
        echo "✅ Frontend lint passed"
        ;;
    test)
        if [ "$(docker inspect -f '{{.State.Running}}' "$WEB_CONTAINER" 2>/dev/null)" != "true" ]; then
            echo "[frontend] Error: the '${WEB_CONTAINER}' container is not running. Start the stack first: make dev (or make up)"
            exit 1
        fi
        # Most specs mock the API; a few sign in for real with the test account: warn when the database lacks it
        USERS="$(docker compose exec -T db_watcher sh -c \
            "mysql -uroot -p\"\$MYSQL_ROOT_PASSWORD\" -N -e \"SELECT COUNT(*) FROM \\\`\$MYSQL_DATABASE\\\`.auth_user WHERE username='${TEST_USER}'\"" \
            2>/dev/null || true)"
        if [ "${USERS//[[:space:]]/}" = "0" ]; then
            echo "[frontend] Warning: no '${TEST_USER}' account in this database: the specs that sign in for real will fail"
            echo "           (Connectors, Errors, Profile). On a development instance only, create it as the CI does:"
            echo "           see 'The test account' in the Unit Testing guide."
        fi
        # cypress.config.js needs the npm dependencies (its esbuild preprocessor); Cypress itself comes with its image
        node_run "true"
        CYPRESS_VERSION="$(sed -n '/"node_modules\/cypress": {/,/"version"/s/.*"version": "\(.*\)".*/\1/p' "${WATCHER_SRC}/package-lock.json")"
        CONFIG="baseUrl=http://localhost:9002"
        if [ -n "${TIMEOUT:-}" ]; then
            CONFIG="${CONFIG},defaultCommandTimeout=${TIMEOUT}"
        fi
        SPEC_ARGS=()
        if [ -n "${2:-}" ]; then
            SPEC_ARGS=(--spec "$2")
        fi
        echo "🧪 Cypress ${CYPRESS_VERSION} against the '${WEB_CONTAINER}' container..."
        # In the network of the watcher container: Cypress reaches Gunicorn on localhost:9002, a host Django always
        # allows. Cypress runs as root in its image: the screenshots it writes are given back to you.
        docker run --rm --init "${TTY_FLAGS[@]}" \
            --network "container:${WEB_CONTAINER}" \
            -v "${WATCHER_SRC}:/e2e" -w /e2e \
            -e OWNER="$(id -u):$(id -g)" \
            --entrypoint sh \
            "cypress/included:${CYPRESS_VERSION}" \
            -c 'cypress run --e2e --config "$0" "$@"; status=$?
                chown -R "$OWNER" cypress/screenshots cypress/videos cypress/downloads 2>/dev/null
                exit $status' \
            "$CONFIG" "${SPEC_ARGS[@]}"
        ;;
    *)
        echo "Usage: $0 build | lint | test [SPEC]"
        exit 2
        ;;
esac
