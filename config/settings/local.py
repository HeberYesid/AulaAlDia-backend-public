"""
Local development settings.
Active when DJANGO_ENV is unset or set to 'local'.
"""

from .base import *

# --- Debug ---
DEBUG = os.getenv("DJANGO_DEBUG", "True") == "True"

# --- Hosts ---
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]

# --- Database: SQLite (default) or MySQL if USE_MYSQL=True ---
if os.getenv("USE_MYSQL") == "True":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": os.getenv("DB_NAME", "aulaaldia"),
            "USER": os.getenv("DB_USER", "root"),
            "PASSWORD": os.getenv("DB_PASSWORD", ""),
            "HOST": os.getenv("DB_HOST", "127.0.0.1"),
            "PORT": os.getenv("DB_PORT", "3306"),
            "OPTIONS": {
                "charset": "utf8mb4",
            },
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

# --- File Storage: local filesystem ---
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

# --- CORS: permissive for local frontend ---
CORS_ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]
CORS_ALLOW_CREDENTIALS = True

# --- CSRF: empty (relaxed for local dev) ---
CSRF_TRUSTED_ORIGINS = []

# --- Email: print to console ---
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
