#!/usr/bin/env bash
# Startup script for Render - ejecuta migraciones y luego inicia el servidor

set -o errexit

echo "Running database migrations..."
uv run python manage.py migrate --noinput

if [[ -n "${DJANGO_SUPERUSER_EMAIL:-}" && -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]]; then
  if [[ -z "${DJANGO_SUPERUSER_EMAIL:-}" || -z "${DJANGO_SUPERUSER_PASSWORD:-}" ]]; then
    echo "Both DJANGO_SUPERUSER_EMAIL and DJANGO_SUPERUSER_PASSWORD are required."
    exit 1
  fi

  echo "Bootstrapping configured superuser..."
  uv run python manage.py create_admin
fi
echo "Starting Gunicorn server..."
exec uv run gunicorn config.wsgi:application --bind 0.0.0.0:$PORT
