"""Django settings for the comparison harness only.

Same as config.settings, except template rendering does not require the
production staticfiles manifest (the local tree has no collected copy of
oauth2_provider's CSS, which made Django's own consent/device pages 500
outside production).
"""
from config.settings import *  # noqa: F401,F403

STORAGES = {
    **STORAGES,  # noqa: F405
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
