#!/bin/bash
# Runs the application locally in development mode (hot reload). Requires Docker Desktop running.
# For normal use, run the Docker setup instead: ./jf up (see README.md).
cd "$(dirname "$0")" || exit 1
export PATH="/Applications/Docker.app/Contents/Resources/bin:$PATH"
docker compose -f docker-compose.dev.yml up -d db || exit 1
until docker compose -f docker-compose.dev.yml exec -T db pg_isready -U jobfinder >/dev/null 2>&1; do sleep 1; done
# the application's PostgreSQL role (no special rights): required for data isolation (row-level security)
docker compose -f docker-compose.dev.yml exec -T db psql -q -U jobfinder -d jobfinder < scripts/create_app_role.sql >/dev/null || exit 1
[ -d .venv-dev ] || { python3 -m venv .venv-dev && .venv-dev/bin/pip install -r requirements-dev.txt; }
export APP_ENV=dev
.venv-dev/bin/alembic upgrade head || exit 1
# The worker runs the searches in the background (separate process, like on the server).
.venv-dev/bin/python -m jobfinder.worker &
WORKER_PID=$!
trap 'kill $WORKER_PID 2>/dev/null' EXIT
.venv-dev/bin/uvicorn asgi:app --host 127.0.0.1 --port 8000 --reload
