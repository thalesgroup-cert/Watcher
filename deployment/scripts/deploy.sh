#!/usr/bin/env bash
set -Eeuo pipefail

echo "🚀 Deploying full stack..."

docker compose pull
docker compose build
docker compose down --remove-orphans
# The application does not migrate by itself: before it starts, never after
docker compose run --rm watcher python manage.py migrate
docker compose up -d

echo "✅ Deployment done."
