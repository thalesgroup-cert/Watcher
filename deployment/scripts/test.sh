#!/usr/bin/env bash
# Runs the Django unit tests in the running watcher container (make up or make dev), against the MySQL of the stack.
#   ./scripts/test.sh                 -> every app
#   ./scripts/test.sh dns_finder      -> one app (any argument of `manage.py test`)
set -Eeuo pipefail
cd "$(dirname "$0")/.."
source .env

if [ "$(docker inspect -f '{{.State.Running}}' "$WEB_CONTAINER" 2>/dev/null)" != "true" ]; then
    echo "[test] Error: the '${WEB_CONTAINER}' container is not running. Start the stack first: make up (or make dev)"
    exit 1
fi

# Django creates its own test database, test_<DB_NAME>: the Watcher MySQL user may only use DB_NAME, so allow it
# that one too (once, as root, inside the database container: the root password stays out of the command line).
docker compose exec -T db_watcher sh -c \
    'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e "GRANT ALL PRIVILEGES ON \`test_$MYSQL_DATABASE\`.* TO \`$MYSQL_USER\`@\`%\`;" 2>&1 | grep -v "Using a password" || true'

echo "🧪 Running the Django tests..."
docker compose exec -T "${WEB_CONTAINER}" python manage.py test --noinput "$@"
