#!/usr/bin/env bash
set -Eeuo pipefail
source .env

echo "📦 Running Django migrations..."

# Stack started (make up or make dev): migrate in the running watcher, so that make dev applies the
# migrations of the local sources. Stack stopped: a one-off container of the image (before make up).
if [ "$(docker inspect -f '{{.State.Running}}' "$WEB_CONTAINER" 2>/dev/null)" = "true" ]; then
    docker compose exec -T "${WEB_CONTAINER}" python manage.py migrate
else
    docker compose run --rm "${WEB_CONTAINER}" python manage.py migrate
fi

echo "✅ Migrations complete."
