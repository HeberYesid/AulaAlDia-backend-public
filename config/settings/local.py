"""
Local development settings.
Active when DJANGO_ENV is unset or set to 'local'.
"""

from .base import *

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-secret-key-change-in-production")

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
CORS_ALLOW_ALL_ORIGINS = True
CORS_ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
]
CORS_ALLOWED_ORIGIN_REGEXES = [
    r"^http://localhost:\d+$",
    r"^http://127\.0\.0\.1:\d+$",
]
CORS_ALLOW_CREDENTIALS = True

_local_connect_src = list(CONTENT_SECURITY_POLICY["DIRECTIVES"]["connect-src"])
for local_origin in ("http://localhost:*", "http://127.0.0.1:*"):
    if local_origin not in _local_connect_src:
        _local_connect_src.append(local_origin)

CONTENT_SECURITY_POLICY["DIRECTIVES"]["connect-src"] = tuple(_local_connect_src)

# --- CSRF: empty (relaxed for local dev) ---
CSRF_TRUSTED_ORIGINS = []

# --- Email: print to console ---
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
