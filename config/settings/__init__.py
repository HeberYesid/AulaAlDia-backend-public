import os

env = os.getenv("DJANGO_ENV", "local")

if os.getenv("DJANGO_SETTINGS_MODULE") != "config.settings.ci":
    if env == "production":
        from .production import *
    else:
        from .local import *
