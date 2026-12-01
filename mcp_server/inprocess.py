"""Calls the vtodo API inside this process, with no network in between.

The MCP server runs in the web process (config/asgi.py). Its tools still
speak to the API over `requests`, as a remote client would, so every check
the API makes (OAuth scope and audience, workspace roles, act-as, the
"mcp" source in the activity log) stays in one place. This adapter hands
each request straight to Django's WSGI handler on the calling thread instead
of opening a connection back to vtodo.crowdersoup.com.

Tools run in worker threads (server.py:_tool), never on the event loop, so
Django's sync code is safe to run here. Closing the response fires
request_finished, which gives the thread's database connection back to the
pool.
"""
from __future__ import annotations

import io
import sys
from urllib.parse import unquote, urlsplit

import requests
import sentry_sdk
from requests.adapters import BaseAdapter
from requests.structures import CaseInsensitiveDict
from requests.utils import get_encoding_from_headers

_handler = None

# Request headers not passed on. Content-Type and Content-Length have their
# own WSGI keys. requests asks for gzip, but nothing here would unzip it.
_SKIPPED_HEADERS = {"content-type", "content-length", "accept-encoding", "connection"}


def _wsgi_handler():
    global _handler
    if _handler is None:
        from django.core.handlers.wsgi import WSGIHandler

        _handler = WSGIHandler()
    return _handler


def _environ(request: requests.PreparedRequest) -> dict:
    url = urlsplit(request.url)
    body = request.body or b""
    if isinstance(body, str):
        body = body.encode()
    scheme = url.scheme or "http"
    environ = {
        "REQUEST_METHOD": request.method,
        "SCRIPT_NAME": "",
        "PATH_INFO": unquote(url.path) or "/",
        "QUERY_STRING": url.query,
        "SERVER_NAME": url.hostname or "localhost",
        "SERVER_PORT": str(url.port or (443 if scheme == "https" else 80)),
        "SERVER_PROTOCOL": "HTTP/1.1",
        "REMOTE_ADDR": "127.0.0.1",
        "HTTP_HOST": url.netloc,
        "CONTENT_LENGTH": str(len(body)),
        "wsgi.version": (1, 0),
        "wsgi.url_scheme": scheme,
        "wsgi.input": io.BytesIO(body),
        "wsgi.errors": sys.stderr,
        "wsgi.multithread": True,
        "wsgi.multiprocess": False,
        "wsgi.run_once": False,
    }
    for name, value in request.headers.items():
        key = name.lower()
        if key == "content-type":
            environ["CONTENT_TYPE"] = value
        elif key not in _SKIPPED_HEADERS:
            environ["HTTP_" + name.upper().replace("-", "_")] = value
    # The API's side of the call joins the tool call's trace, as it did when
    # the request went over the network with these headers.
    traceparent = sentry_sdk.get_traceparent()
    if traceparent and "HTTP_SENTRY_TRACE" not in environ:
        environ["HTTP_SENTRY_TRACE"] = traceparent
        baggage = sentry_sdk.get_baggage()
        if baggage:
            environ["HTTP_BAGGAGE"] = baggage
    return environ


class DjangoAdapter(BaseAdapter):
    """A requests transport adapter that answers from Django in-process."""

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        started: dict = {}

        def start_response(status, headers, exc_info=None):
            started["status"] = status
            started["headers"] = headers

        result = _wsgi_handler()(_environ(request), start_response)
        try:
            content = b"".join(result)
        finally:
            # Fires request_finished: the connection goes back to the pool.
            close = getattr(result, "close", None)
            if close is not None:
                close()

        response = requests.Response()
        code, _, reason = started["status"].partition(" ")
        response.status_code = int(code)
        response.reason = reason
        response.headers = CaseInsensitiveDict(started["headers"])
        response.encoding = get_encoding_from_headers(response.headers)
        response._content = content
        response.raw = io.BytesIO(content)
        response.url = request.url
        response.request = request
        response.connection = self
        return response

    def close(self):
        pass


def session() -> requests.Session:
    """A requests.Session whose every request is answered in-process."""
    s = requests.Session()
    adapter = DjangoAdapter()
    s.mount("http://", adapter)
    s.mount("https://", adapter)
    return s
