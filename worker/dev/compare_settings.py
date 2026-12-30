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

# A local stand-in for Google's signing certificates: no comparison may contact a real
# server. Everything else google-auth would fetch is refused.
import json as _json  # noqa: E402

from google.auth.transport import requests as _google_requests  # noqa: E402


class _NoCerts:
    status = 200
    headers = {}
    data = _json.dumps({}).encode()


def _google_stand_in(self, url, method="GET", **kwargs):
    if url.startswith("https://www.googleapis.com/oauth2/"):
        return _NoCerts()
    raise RuntimeError(f"a comparison run may not contact {url}")


_google_requests.Request.__call__ = _google_stand_in
