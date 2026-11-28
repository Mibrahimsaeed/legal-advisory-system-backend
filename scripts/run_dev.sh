#!/usr/bin/env bash
# Run the API locally with auto-reload. Assumes .env is present and
# PostgreSQL is reachable (e.g. via `docker compose -f docker/docker-compose.yml up postgres -d`).
set -euo pipefail

uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
