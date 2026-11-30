#!/bin/sh
set -eu

mkdir -p /app/media "${SQLITE_DIR:-/app/data}"
chown -R appuser:appuser /app/media "${SQLITE_DIR:-/app/data}"

gosu appuser python manage.py migrate --noinput

if [ -n "${DATABASE_URL:-}" ]; then
  workers="${WEB_CONCURRENCY:-2}"
else
  workers="${WEB_CONCURRENCY:-1}"
fi

exec gosu appuser gunicorn config.wsgi:application \
  --bind "0.0.0.0:${PORT:-8000}" \
  --workers "$workers" \
  --access-logfile - \
  --error-logfile -
