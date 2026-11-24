"""Error tracking, request tracing, and logs, sent to GlitchTip.

GlitchTip (self-hosted, Sentry SDK compatible) gets:
- errors, with the signed-in user's id, username, and kind;
- a transaction per web request, Celery task, and MCP request, with spans for
  SQL, Redis, outgoing HTTP (the MCP server's API calls, vUpload) and
  templates. Trace headers go only to our own services (SENTRY_TRACE_TARGETS),
  so an MCP call and the API requests it makes share one trace id;
- Python log records at INFO and above, linked to the trace they ran in;
- a heartbeat ping from each scheduled task that finishes (heartbeat()), so
  GlitchTip alerts when one stops running.

Requests no route matches (scanners after /backup.zip and the like) are not
sent as transactions: thousands of one-off URLs buried the real endpoints.
Their errors still are.

Profiles go to Pyroscope (profiling.py), labelled with the same endpoint
names.

Everything is off unless SENTRY_DSN is set, so tests, local runs, and forks
send nothing. `init(component)` is called once per process: from settings for
web and the Celery worker, and from mcp_server's main().

stdout logs (`kamal app logs`) carry the same trace id through TraceIdFilter,
so a log line can be found in GlitchTip and the other way round.
"""
from __future__ import annotations

import logging
import os
from typing import Any

import requests
import sentry_sdk
from sentry_sdk.integrations.mcp import MCPIntegration

from observability import profiling

log = logging.getLogger(__name__)

# Health checks are polled every few seconds by kamal-proxy and GlitchTip's
# uptime monitor. Tracing them would bury the requests that matter.
_UNTRACED_PATHS = frozenset({"/up", "/up/", "/favicon.ico"})

# Our own services; trace headers are never sent anywhere else (Google, Skylight).
_DEFAULT_TRACE_TARGETS = [
    r"^https://(mcp\.)?vtodo\.crowdersoup\.com",
    r"^http://vupload(:\d+)?/",
    r"^http://(localhost|127\.0\.0\.1)(:\d+)?/",
]


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def traces_sampler(ctx: dict[str, Any]) -> float:
    """Trace everything except health checks, and keep a parent's decision."""
    if ctx.get("parent_sampled") is not None:
        return float(ctx["parent_sampled"])
    path = (ctx.get("wsgi_environ") or {}).get("PATH_INFO") or (ctx.get("asgi_scope") or {}).get("path")
    if path in _UNTRACED_PATHS:
        return 0.0
    return _env_float("SENTRY_TRACES_SAMPLE_RATE", 1.0)


def before_send_transaction(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
    """Drop server transactions for paths no route matched. The SDK names
    those by their raw URL (source "url"), so each scanner probe became its
    own transaction group."""
    source = (event.get("transaction_info") or {}).get("source")
    op = ((event.get("contexts") or {}).get("trace") or {}).get("op")
    if op == "http.server" and source == "url":
        return None
    return event


def init(component: str, **overrides: Any) -> bool:
    """Start the SDK for this process, and the profiler (profiling.py).
    Returns False (and sends nothing to GlitchTip) without a DSN.

    The Celery worker's main process doesn't profile: the pool's forked
    children do the work, and each starts its own profiler
    (config/celery.py)."""
    if component != "worker":
        profiling.start(component)
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn and "dsn" not in overrides:
        return False
    targets = [t.strip() for t in os.environ.get("SENTRY_TRACE_TARGETS", "").split(",") if t.strip()]
    options: dict[str, Any] = {
        "dsn": dsn,
        "environment": os.environ.get("SENTRY_ENVIRONMENT", "production"),
        "release": os.environ.get("SENTRY_RELEASE") or None,
        "server_name": component,
        "traces_sampler": traces_sampler,
        "before_send_transaction": before_send_transaction,
        "trace_propagation_targets": targets or _DEFAULT_TRACE_TARGETS,
        # GlitchTip reads transactions, not the streamed span format, and has
        # no sessions.
        "trace_lifecycle": "static",
        "auto_session_tracking": False,
        "enable_logs": True,
        # send_default_pii stays at its default (off): no cookies, auth
        # headers or IPs. UserMiddleware adds who the user was (user_info).
        "max_request_body_size": "never",
        # The SDK's MCP integration patches FastMCP at init, but mcp_server
        # registers its tools at import, before init runs, so it would
        # record nothing. mcp_server's _tool makes the tool spans itself.
        "disabled_integrations": [MCPIntegration()],
    }
    options.update(overrides)
    sentry_sdk.init(**options)
    sentry_sdk.set_tag("component", component)
    return True


def user_info(user: Any) -> dict[str, str] | None:
    """Who a signed-in user is, and nothing more: id, username, and kind
    (a person or an agent account). No email, which would cost a query."""
    if not getattr(user, "is_authenticated", False):
        return None
    info = {"id": str(user.pk)}
    for field in ("username", "kind"):
        if getattr(user, field, ""):
            info[field] = str(getattr(user, field))
    return info


class UserMiddleware:
    """Tags this request's events with the signed-in user (user_info).

    The user is read when an event is sent, not when the request comes in:
    the API authenticates its OAuth bearer tokens inside the DRF view, so at
    middleware time an API caller still looks anonymous. DRF writes the user
    it found back onto the Django request, and that's what this reads."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not sentry_sdk.is_initialized():
            return self.get_response(request)

        def add_user(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any]:
            info = user_info(getattr(request, "user", None))
            if info and not event.get("user"):
                event["user"] = info
            return event

        sentry_sdk.get_isolation_scope().add_event_processor(add_user)
        return self.get_response(request)


def heartbeat(url: str | None) -> None:
    """Tell a GlitchTip heartbeat monitor its scheduled job ran. GlitchTip
    alerts when a ping doesn't arrive in time. Failures are logged, never
    raised: a missed ping is what the monitor is for."""
    if not url:
        return
    try:
        requests.post(url, timeout=5).raise_for_status()
    except requests.RequestException as exc:
        log.warning("heartbeat ping failed: %s", exc)


class TraceIdFilter(logging.Filter):
    """Adds `trace_id` to every record ("-" outside a trace), for the stdout format."""

    def filter(self, record: logging.LogRecord) -> bool:
        span = sentry_sdk.get_current_span()
        record.trace_id = span.trace_id if span is not None else "-"
        return True


def browser_context(request) -> dict[str, Any]:
    """Template context for templates/base.html: the browser SDK's settings
    (static/telemetry.js, built from assets/telemetry), and this request's
    trace so the page load joins it. Empty, so no script, unless
    SENTRY_BROWSER_DSN is set."""
    dsn = os.environ.get("SENTRY_BROWSER_DSN", "").strip()
    if not dsn:
        return {}
    return {
        "telemetry": {
            "dsn": dsn,
            "release": os.environ.get("SENTRY_RELEASE", ""),
            "environment": os.environ.get("SENTRY_ENVIRONMENT", "production"),
            "traceparent": sentry_sdk.get_traceparent() or "",
            "baggage": sentry_sdk.get_baggage() or "",
        }
    }
