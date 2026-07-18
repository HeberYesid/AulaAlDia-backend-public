"""
Base settings shared across all environments.
Do not use this file directly — import via local.py or production.py.
"""

from pathlib import Path
import os
import sys
from datetime import timedelta
from django.core.exceptions import ImproperlyConfigured
from corsheaders.defaults import default_headers
from dotenv import load_dotenv

# PyMySQL compatibility (only loaded when USE_MYSQL=True)
if os.getenv("USE_MYSQL") == "True":
    import pymysql

    pymysql.install_as_MySQLdb()

# base.py lives at config/settings/base.py — three levels up is the backend root
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# Load the single authoritative .env
load_dotenv(BASE_DIR / ".env")

# --- Security ---
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY")
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID")

# --- Applications ---
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    "csp",
    "drf_spectacular",
    "storages",
    "accounts",
    "courses.apps.CoursesConfig",
    "notifications.apps.NotificationsConfig",
    "messaging.apps.MessagingConfig",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "csp.middleware.CSPMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "accounts.middleware.TenantOperationAuditMiddleware",
    "accounts.middleware.ApiRequestObservabilityMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# --- Password Validation ---
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --- Internationalization ---
LANGUAGE_CODE = "es"
LANGUAGES = [("es", "Español")]
TIME_ZONE = "America/Bogota"
USE_I18N = True
USE_TZ = True

# --- Static & Media ---
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "mediafiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Custom User Model ---
AUTH_USER_MODEL = "accounts.User"

# --- API pagination defaults ---
API_DEFAULT_PAGE_SIZE = int(os.getenv("API_DEFAULT_PAGE_SIZE", "100"))
API_MAX_PAGE_SIZE = int(os.getenv("API_MAX_PAGE_SIZE", "100"))

# --- CSV upload safety limits ---
CSV_UPLOAD_MAX_FILE_SIZE_BYTES = int(
    os.getenv("CSV_UPLOAD_MAX_FILE_SIZE_BYTES", str(2 * 1024 * 1024))
)
CSV_UPLOAD_MAX_ROWS = int(os.getenv("CSV_UPLOAD_MAX_ROWS", "5000"))

# --- DRF & JWT ---
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "config.exceptions.custom_exception_handler",
    "DEFAULT_PAGINATION_CLASS": "config.pagination.CompatLimitOffsetPagination",
    "PAGE_SIZE": API_DEFAULT_PAGE_SIZE,
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=60),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
}

# --- API Schema ---
SPECTACULAR_SETTINGS = {
    "TITLE": "AulaAlDía API",
    "DESCRIPTION": "API para gestión académica, notas y reportes",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

# --- Email (defaults; override per environment) ---
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "True") == "True"
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "AulaAlDía <no-reply@aulaaldia.local>")

# --- Transactional Email Delivery Providers ---
EMAIL_PROVIDER_ORDER = os.getenv("EMAIL_PROVIDER_ORDER", "brevo,resend,mailersend,mailtrap,django")
EMAIL_PROVIDER_REQUEST_TIMEOUT_SECONDS = float(
    os.getenv("EMAIL_PROVIDER_REQUEST_TIMEOUT_SECONDS", "8")
)
EMAIL_PROVIDER_COOLDOWN_SECONDS = int(os.getenv("EMAIL_PROVIDER_COOLDOWN_SECONDS", "300"))

BREVO_API_KEY = os.getenv("BREVO_API_KEY", "")
BREVO_MONTHLY_QUOTA = int(os.getenv("BREVO_MONTHLY_QUOTA", "300"))

RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
RESEND_MONTHLY_QUOTA = int(os.getenv("RESEND_MONTHLY_QUOTA", "100"))

MAILERSEND_API_KEY = os.getenv("MAILERSEND_API_KEY", "")
MAILERSEND_MONTHLY_QUOTA = int(os.getenv("MAILERSEND_MONTHLY_QUOTA", "3000"))

MAILTRAP_API_TOKEN = os.getenv("MAILTRAP_API_TOKEN", "")
MAILTRAP_MONTHLY_QUOTA = int(os.getenv("MAILTRAP_MONTHLY_QUOTA", "1000"))

# Frontend/API base urls (for email links)
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173")
API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")

# --- Cache (Redis in distributed envs, LocMem fallback for local/dev) ---
REDIS_URL = os.getenv("REDIS_URL", "").strip()
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": REDIS_URL,
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "IGNORE_EXCEPTIONS": True,
            },
            "KEY_PREFIX": "aulaaldia-default",
        },
        "ratelimit": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": REDIS_URL,
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "IGNORE_EXCEPTIONS": True,
            },
            "KEY_PREFIX": "aulaaldia-ratelimit",
        },
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "aulaaldia-default",
        },
        "ratelimit": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "aulaaldia-ratelimit",
        },
    }

# --- Rate Limiting ---
IS_PYTEST_RUN = "pytest" in Path(sys.argv[0]).name.lower() or "PYTEST_CURRENT_TEST" in os.environ
ratelimit_default = "False" if IS_PYTEST_RUN else "True"
RATELIMIT_ENABLE = os.getenv("RATELIMIT_ENABLE", ratelimit_default) == "True"
RATELIMIT_USE_CACHE = os.getenv("RATELIMIT_USE_CACHE", "ratelimit")
SUPPORT_ACCESS_MAX_MINUTES = int(os.getenv("SUPPORT_ACCESS_MAX_MINUTES", "120"))
SUPPORT_CONTACT_EMAIL = os.getenv("SUPPORT_CONTACT_EMAIL", "support@aulaaldia.com")
LEGAL_CONSENT_VERSION = os.getenv("LEGAL_CONSENT_VERSION", "2026-03-30")

# --- API Observability ---
API_REQUEST_LOGGING_ENABLED = (
    os.getenv(
        "API_REQUEST_LOGGING_ENABLED",
        "False" if IS_PYTEST_RUN else "True",
    )
    .strip()
    .lower()
    == "true"
)
API_SLOW_REQUEST_THRESHOLD_MS = int(os.getenv("API_SLOW_REQUEST_THRESHOLD_MS", "800"))

# --- Cookie & Session Security ---
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"

# --- CORS Headers ---
CORS_ALLOW_HEADERS = (*default_headers, "x-tenant-id")

# --- Security Headers ---
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_BROWSER_XSS_FILTER = True
X_FRAME_OPTIONS = "DENY"

# --- Content Security Policy ---
_DEFAULT_SRC = ("'self'",)
_DJANGO_ENV = os.getenv("DJANGO_ENV", "local").strip().lower()
_IS_PRODUCTION_ENV = _DJANGO_ENV == "production"
if _IS_PRODUCTION_ENV and not SECRET_KEY:
    raise ImproperlyConfigured("DJANGO_SECRET_KEY environment variable is required in production.")
_ALLOW_UNSAFE_INLINE_SCRIPTS = (
    os.getenv(
        "CSP_ALLOW_UNSAFE_INLINE_SCRIPTS",
        "False" if _IS_PRODUCTION_ENV else "True",
    )
    .strip()
    .lower()
    == "true"
)
_SCRIPT_SRC = (
    "'self'",
    "https://accounts.google.com",
    "https://cdn.jsdelivr.net",
)
if _ALLOW_UNSAFE_INLINE_SCRIPTS:
    _SCRIPT_SRC = ("'unsafe-inline'", *_SCRIPT_SRC)

_STYLE_SRC = (
    "'self'",
    "'unsafe-inline'",
    "https://fonts.googleapis.com",
    "https://cdn.jsdelivr.net",
)
_IMG_SRC = ("'self'", "data:", "https://*", "https://cdn.jsdelivr.net")
_FONT_SRC = ("'self'", "https://fonts.gstatic.com", "data:")
_CONNECT_SRC = (
    "'self'",
    "https://accounts.google.com",
)
if API_BASE_URL.startswith("https://"):
    _CONNECT_SRC = (*_CONNECT_SRC, API_BASE_URL)
_FRAME_SRC = ("'self'", "https://accounts.google.com")
_WORKER_SRC = ("'self'", "blob:")

CONTENT_SECURITY_POLICY = {
    "DIRECTIVES": {
        "default-src": _DEFAULT_SRC,
        "script-src": _SCRIPT_SRC,
        "style-src": _STYLE_SRC,
        "img-src": _IMG_SRC,
        "font-src": _FONT_SRC,
        "connect-src": _CONNECT_SRC,
        "frame-src": _FRAME_SRC,
        "worker-src": _WORKER_SRC,
    }
}

# --- Logging / Observability ---
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
AUDIT_LOG_LEVEL = os.getenv("AUDIT_LOG_LEVEL", "INFO")
API_LOG_LEVEL = os.getenv("API_LOG_LEVEL", LOG_LEVEL)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {"format": "%(asctime)s %(levelname)s %(name)s event=%(event)s %(message)s"},
        "standard": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
        },
        "audit_console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": LOG_LEVEL,
            "propagate": True,
        },
        "aulaaldia.audit": {
            "handlers": ["audit_console"],
            "level": AUDIT_LOG_LEVEL,
            "propagate": False,
        },
        "aulaaldia.api": {
            "handlers": ["audit_console"],
            "level": API_LOG_LEVEL,
            "propagate": False,
        },
    },
}
