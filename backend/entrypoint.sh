#!/bin/sh
set -e

DB_HOST=""
DB_PORT=""
DB_USER=""

if [ -n "${DATABASE_URL:-}" ]; then
  eval "$(
    python - <<'PY'
import os
from urllib.parse import urlparse

url = os.environ.get("DATABASE_URL", "")
try:
    parsed = urlparse(url)
except Exception:
    parsed = None

if parsed:
    host = parsed.hostname or ""
    port = parsed.port or 5432
    user = parsed.username or ""
    if host:
        print(f"DB_HOST={host}")
    print(f"DB_PORT={port}")
    if user:
        print(f"DB_USER={user}")
PY
  )"
fi

DB_HOST="${DB_HOST:-${POSTGRES_HOST:-postgres}}"
DB_PORT="${DB_PORT:-${POSTGRES_PORT:-5432}}"
DB_USER="${DB_USER:-${POSTGRES_USER:-}}"

echo "Waiting for Postgres at ${DB_HOST}:${DB_PORT}..."
if [ -n "$DB_USER" ]; then
  until pg_isready -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER"; do
    sleep 2
  done
else
  until pg_isready -h "$DB_HOST" -p "$DB_PORT"; do
    sleep 2
  done
fi

echo "Postgres is ready"

echo "Running Alembic migrations..."
alembic -c /app/database/alembic.ini upgrade head

echo "Starting backend services..."
exec "$@"
