#!/usr/bin/env bash
set -Eeuo pipefail
source .env

# Simple log function
log() {
    echo "[create-superuser] $1"
}

log "Using container name: $WEB_CONTAINER"

# Ensure the container is running
if [ "$(docker inspect -f '{{.State.Running}}' "$WEB_CONTAINER" 2>/dev/null)" != "true" ]; then
    log "Error: Watcher container '$WEB_CONTAINER' is not running."
    log "Start the stack first:"
    echo "  docker compose up -d"
    exit 1
fi

# Create Watcher superuser interactively
log "Launching Watcher superuser creation..."
docker compose exec "$WEB_CONTAINER" python manage.py createsuperuser

log "Superuser creation completed successfully."
