"""One ASGI app for everything: Django, plus the MCP server.

MCP has its own hostname, mcp.vtodo.crowdersoup.com, the host of
VTODO_MCP_PUBLIC_URL. kamal-proxy sends it to this same container, and
requests for it go to the MCP app (mcp_server/server.py): /mcp, its OAuth
protected-resource metadata (RFC 9728), and /up. Every other request goes to
Django, including the OAuth authorization server at /o that issues the MCP
tokens. Keeping the hostname keeps the tokens' audience, so connectors that
are already signed in carry on. With no VTODO_MCP_PUBLIC_URL (local runs),
/mcp is served on any host.

Lifespan events go to the MCP app, which needs them to start its session
manager; Django doesn't take them.

Videos under /static/ (the landing page's) are streamed from disk here rather
than by WhiteNoise: under ASGI, Django reads a whole static file into memory
for each response, which is fine for a stylesheet and not for a video.

The scheduled jobs (Google Calendar sync, the vUpload delete retry) run on a
thread in this process when RUN_PERIODIC_JOBS is on (config/periodic.py).

Run with: uvicorn config.asgi:application
"""

import os
from urllib.parse import urlsplit

from asgiref.sync import SyncToAsync, ThreadSensitiveContext
from django.core.asgi import get_asgi_application
from django.db import connections

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django_app = get_asgi_application()

from django.conf import settings  # noqa: E402
from starlette.exceptions import HTTPException  # noqa: E402
from starlette.staticfiles import StaticFiles  # noqa: E402

from mcp_server.server import mcp  # noqa: E402

MCP_PATHS = ("/mcp", "/mcp/")
MCP_PREFIXES = ("/.well-known/oauth-protected-resource",)
HEALTH_PATHS = ("/up", "/up/")

_CORS_HEADERS = [
    (b"access-control-allow-origin", b"*"),
    (b"access-control-allow-methods", b"GET, POST, DELETE, OPTIONS"),
    (
        b"access-control-allow-headers",
        b"Authorization, Content-Type, Accept, Mcp-Protocol-Version, Mcp-Session-Id, Last-Event-ID",
    ),
    # A browser client must be able to read the 401's WWW-Authenticate (it
    # points at the OAuth metadata) to start or redo sign-in.
    (b"access-control-expose-headers", b"WWW-Authenticate, Mcp-Session-Id, Mcp-Protocol-Version"),
]


def mcp_host() -> str:
    """The MCP hostname, lowercased, or "" when none is configured."""
    return (urlsplit(settings.VTODO_MCP_RESOURCE_URL).hostname or "").lower()


def make_mcp_app():
    """A fresh MCP app. Its session manager starts once per instance, so
    tests build their own."""
    mcp._session_manager = None
    return mcp.streamable_http_app()


def _host(scope) -> str:
    for name, value in scope.get("headers", []):
        if name == b"host":
            # Without its port. An IPv6 literal never matches the MCP host.
            return value.decode("latin-1").lower().split(":")[0]
    return ""


def _is_mcp_path(path: str) -> bool:
    return path in MCP_PATHS or path.startswith(MCP_PREFIXES)


def _is_video(path: str) -> bool:
    return path.startswith(settings.STATIC_URL) and path.endswith(".mp4")


async def _serve_video(scope, receive, send):
    """A video from STATIC_ROOT, in chunks, with Range support (Safari won't
    play one without it). Its name has a content hash, so it caches for good."""

    async def send_cached(message):
        if message["type"] == "http.response.start" and message["status"] in (200, 206, 304):
            headers = [*message.get("headers", []), (b"cache-control", b"public, max-age=31536000, immutable")]
            message = {**message, "headers": headers}
        await send(message)

    files = StaticFiles(directory=settings.STATIC_ROOT, check_dir=False)
    path = scope["path"].removeprefix(settings.STATIC_URL.rstrip("/"))
    try:
        await files({**scope, "path": path, "root_path": ""}, receive, send_cached)
    except HTTPException as exc:
        await _plain(send, exc.status_code, exc.detail.encode())


def build(mcp_app, mcp_hostname: str | None = None):
    """The app. mcp_hostname defaults to VTODO_MCP_PUBLIC_URL's host."""
    hostname = mcp_host() if mcp_hostname is None else mcp_hostname.lower()

    async def application(scope, receive, send):
        if scope["type"] == "lifespan":
            await mcp_app(scope, receive, send)
            return
        if scope["type"] != "http":
            await django_app(scope, receive, send)
            return
        path = scope.get("path", "")
        if hostname and _host(scope) == hostname:
            if _is_mcp_path(path):
                await _serve_mcp(mcp_app, scope, receive, send)
            elif path in HEALTH_PATHS:
                await _plain(send, 200, b"OK")
            else:
                await _plain(send, 404, b"Not Found")
            return
        if not hostname and _is_mcp_path(path):
            await _serve_mcp(mcp_app, scope, receive, send)
            return
        if _is_video(path):
            await _serve_video(scope, receive, send)
            return
        await _serve_django(scope, receive, send)

    return application


async def _serve_mcp(mcp_app, scope, receive, send):
    """The MCP app with CORS headers on every response, so browser-based
    clients can call it. Preflights are answered before auth."""

    async def send_with_cors(message):
        if message["type"] == "http.response.start":
            message = {**message, "headers": [*message.get("headers", []), *_CORS_HEADERS]}
        await send(message)

    if scope.get("method") == "OPTIONS":
        await send_with_cors({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"0")]})
        await send({"type": "http.response.body", "body": b""})
        return
    await mcp_app(scope, receive, send_with_cors)


async def _serve_django(scope, receive, send):
    """Run Django's ASGI handler inside an outer ThreadSensitiveContext so
    abnormal exits (CancelledError, client disconnects or errors in
    send_response that bypass Django's response.close() / request_finished)
    still return any pooled DB connection on the request's worker thread
    before ThreadSensitiveContext shuts that thread down."""
    async with ThreadSensitiveContext() as ctx:
        try:
            await django_app(scope, receive, send)
        except BaseException:
            executor = SyncToAsync.context_to_thread_executor.get(ctx)
            if executor is not None:
                executor.submit(connections.close_all)
            raise


async def _plain(send, status: int, body: bytes):
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"text/plain"), (b"content-length", str(len(body)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": body})


application = build(make_mcp_app())

from config import periodic  # noqa: E402

periodic.start()
