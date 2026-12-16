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
# The containers come from compose_tools.yaml: Docker Compose gives them the proxy of deployment/.env
TOOLS=(docker compose -f compose_tools.yaml)
# The files written in the sources belong to you
export DEV_UID DEV_GID
DEV_UID="$(id -u)"
DEV_GID="$(id -g)"
WEB_CONTAINER="$(sed -n 's/^WEB_CONTAINER=//p' .env 2>/dev/null | tail -n 1)"
export WEB_CONTAINER="${WEB_CONTAINER:-watcher}"
WATCHER_SRC="$(cd ../Watcher && pwd)"
# The account some specs sign in with (expose.testCredentials of cypress.config.js); the CI creates it
TEST_USER="Watcher"

case "${1:-}" in
    build)
        "${TOOLS[@]}" run --rm node npm run build
        echo "✅ Frontend built: type check and production bundle (Watcher/Watcher/frontend/static/frontend)"
        ;;
    lint)
        "${TOOLS[@]}" run --rm node npm run lint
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
        "${TOOLS[@]}" run --rm node true
        CYPRESS_VERSION="$(sed -n '/"node_modules\/cypress": {/,/"version"/s/.*"version": "\(.*\)".*/\1/p' "${WATCHER_SRC}/package-lock.json")"
        export CYPRESS_VERSION
        CONFIG="baseUrl=http://localhost:9002"
        if [ -n "${TIMEOUT:-}" ]; then
            CONFIG="${CONFIG},defaultCommandTimeout=${TIMEOUT}"
        fi
        SPEC_ARGS=()
        if [ -n "${2:-}" ]; then
            SPEC_ARGS=(--spec "$2")
        fi
        echo "🧪 Cypress ${CYPRESS_VERSION} against the '${WEB_CONTAINER}' container..."
        "${TOOLS[@]}" run --rm cypress --config "$CONFIG" "${SPEC_ARGS[@]}"
        ;;
    *)
        echo "Usage: $0 build | lint | test [SPEC]"
        exit 2
        ;;
esac
