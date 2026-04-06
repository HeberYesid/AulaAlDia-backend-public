#!/usr/bin/env bash
# Startup script for Render - ejecuta migraciones y luego inicia el servidor

set -o errexit

echo "Checking for pending migrations..."
uv run python manage.py check_pending_migrations --warn-only

echo "Running database migrations..."
uv run python manage.py migrate --noinput

echo "Creating superuser if it doesn't exist..."
uv run python -c "
import os
import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from accounts.models import User

email = os.environ.get('DJANGO_SUPERUSER_EMAIL', 'admin@aulaaldia.com')
password = os.environ.get('DJANGO_SUPERUSER_PASSWORD', 'admin123')

if not User.objects.filter(email=email).exists():
    user = User.objects.create(
        username=email,
        email=email,
        first_name='Admin',
        last_name='AulaAlDía',
        role='ADMIN',
        is_staff=True,
        is_superuser=True,
        is_email_verified=True
    )
    user.set_password(password)
    user.save()
    print(f'✅ Superuser created: {email} / {password}')
    print('⚠️  IMPORTANT: Change password after first login!')
else:
    print(f'✅ Superuser already exists: {email}')
" || echo "⚠️ Superuser creation skipped"

echo "Starting Gunicorn server..."
exec uv run gunicorn config.wsgi:application --bind 0.0.0.0:$PORT
