#!/usr/bin/env bash
# Build script for Render deployment

set -o errexit

echo "Python version:"
python --version

echo "Installing Python dependencies..."
python -m pip install --upgrade uv
uv sync --frozen --no-dev

echo "Verifying database adapters..."
uv run python -m pip list | grep psyc

# Try to import and log detail if it fails
uv run python -c "import psycopg2; print('psycopg2 OK')" || \
uv run python -c "import psycopg; print('psycopg (v3) OK')" || \
{ echo "ERROR: Database adapters not found in PYTHONPATH"; uv run python -c "import sys; print(sys.path)"; uv run python -m pip show psycopg2-binary psycopg psycopg-binary; exit 1; }

echo "Collecting static files..."
uv run python manage.py collectstatic --noinput

echo "Build completed successfully!"
# NOTE: Migrations run automatically via Pre-Deploy Command in Render
