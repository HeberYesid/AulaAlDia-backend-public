"""Perfil explícito para PostgreSQL desechable en CI y E2E local."""

import os
import re

from django.core.exceptions import ImproperlyConfigured


def required(name):
    value = os.environ.get(name)
    if not value:
        raise ImproperlyConfigured(f"Falta {name} para el perfil PostgreSQL de CI.")
    return value


db_name = required("CI_POSTGRES_DB")
db_port = required("CI_POSTGRES_PORT")
db_password = required("CI_POSTGRES_PASSWORD")
secret = required("CI_DJANGO_SECRET_KEY")
if not re.fullmatch(r"aula_ci_[a-z0-9_]{1,32}", db_name):
    raise ImproperlyConfigured("CI_POSTGRES_DB debe identificar una base desechable aula_ci_*.")
if not (db_port.isascii() and db_port.isdecimal() and 1024 <= int(db_port) <= 65535):
    raise ImproperlyConfigured("CI_POSTGRES_PORT debe ser un puerto TCP local válido.")
if len(secret) < 32:
    raise ImproperlyConfigured("CI_DJANGO_SECRET_KEY debe tener al menos 32 caracteres.")

# base.py no debe cargar credenciales ni destinos de desarrollo.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
os.environ["USE_MYSQL"] = "False"
os.environ["REDIS_URL"] = ""

from .local import *  # noqa: E402, F403

SECRET_KEY = secret
SIMPLE_JWT = {**SIMPLE_JWT, "SIGNING_KEY": SECRET_KEY}  # noqa: F405
DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "testserver"]
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": "127.0.0.1",
        "PORT": db_port,
        "NAME": db_name,
        "USER": "aula_ci",
        "PASSWORD": db_password,
        "OPTIONS": {"connect_timeout": 5, "sslmode": "disable"},
    }
}
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
EMAIL_PROVIDER_ORDER = ["django"]
GOOGLE_CLIENT_ID = ""
