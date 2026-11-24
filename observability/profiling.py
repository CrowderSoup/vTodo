"""Continuous profiling, sent to Pyroscope (pyroscope.home on the home server).

GlitchTip shows which request or task was slow and where its time went
between SQL, HTTP and templates. Pyroscope shows the Python underneath: CPU
time by function, and allocations, sampled all the time at low cost.

Every profile carries `service_name` (vtodo), `component` (web, worker, mcp),
`release` and `environment`. While a request, Celery task or MCP tool runs,
its samples also carry `endpoint`: the same name GlitchTip gives the
transaction (`/api/tasks/{pk}/`, a task's dotted name, `tool create_task`).
To look into a slow transaction, filter Pyroscope on that endpoint.

Off unless PYROSCOPE_SERVER and PYROSCOPE_PASSWORD are set, so tests, local
runs, and forks send nothing.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager

log = logging.getLogger(__name__)

SERVICE = "vtodo"

_started = False


def start(component: str) -> bool:
    """Start the profiler in this process. Once per process; a forked child
    (a Celery pool worker) starts its own."""
    global _started
    server = os.environ.get("PYROSCOPE_SERVER", "").strip()
    password = os.environ.get("PYROSCOPE_PASSWORD", "").strip()
    if _started or not server or not password:
        return False
    try:
        import pyroscope

        pyroscope.configure(
            application_name=SERVICE,
            server_address=server,
            basic_auth_username=os.environ.get("PYROSCOPE_USER", "vsuite"),
            basic_auth_password=password,
            tags={
                "component": component,
                "release": os.environ.get("SENTRY_RELEASE", "") or "unknown",
                "environment": os.environ.get("SENTRY_ENVIRONMENT", "production"),
            },
            # Allocations too: what fills memory on a crowded droplet.
            mem_enabled=True,
        )
    except Exception:
        # A profiler that won't start must never take the app down with it.
        log.exception("pyroscope didn't start")
        return False
    _started = True
    return True


def started() -> bool:
    return _started


@contextmanager
def endpoint(name: str | None) -> Iterator[None]:
    """Label this thread's samples with `endpoint` while the block runs."""
    if not _started or not name:
        yield
        return
    import pyroscope

    with pyroscope.tag_wrapper({"endpoint": name}):
        yield


def route_name(request) -> str:
    """The route a request matched, named as GlitchTip names its transaction.
    Paths no route matches (mostly scanners) share one label, so their
    endless URLs don't each become a series."""
    from sentry_sdk.integrations.django.transactions import LEGACY_RESOLVER

    try:
        route = LEGACY_RESOLVER.resolve(request.path_info, urlconf=getattr(request, "urlconf", None))
    except Exception:
        route = None
    return route or "unmatched"


class ProfileMiddleware:
    """Labels each request's profile samples with its route (route_name)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not _started:
            return self.get_response(request)
        with endpoint(route_name(request)):
            return self.get_response(request)
