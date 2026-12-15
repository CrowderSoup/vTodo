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
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402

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
    return mcp.streamable_http_app(
        streamable_http_path="/mcp",
        # No per-client sessions. Every tool call here is a separate request
        # to the API, and nothing is pushed back to the client, so a session
        # has nothing to hold. Stateful sessions lived in this process's
        # memory. They ended after 30 idle minutes and on every deploy (each
        # merge to main), and after that the client's session id got a 404
        # and the connector broke mid-conversation. A deploy is also when new
        # tools show up.
        stateless_http=True,
        # Each tool result is one JSON response instead of an SSE stream, so
        # kamal-proxy has no long-lived stream to buffer or time out.
        json_response=True,
        # DNS-rebinding protection is for servers on localhost. This one is
        # public behind kamal-proxy, which only routes vtodo's own hostnames
        # here, and every request needs an OAuth token.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


def _host(scope) -> str:
    for name, value in scope.get("headers", []):
        if name == b"host":
            # Without its port. An IPv6 literal never matches the MCP host.
            return value.decode("latin-1").lower().split(":")[0]
    return ""


def _is_mcp_path(path: str) -> bool:
    return path in MCP_PATHS or path.startswith(MCP_PREFIXES)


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
