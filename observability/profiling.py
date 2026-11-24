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

import base64
import logging
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager

log = logging.getLogger(__name__)

SERVICE = "vtodo"

_started = False
# The labels start() gave the agent, for the wall-clock profiles.
_tags: dict[str, str] = {}


def start(component: str) -> bool:
    """Start the profiler in this process. Once per process; a forked child
    (a Celery pool worker) starts its own."""
    global _started
    server = os.environ.get("PYROSCOPE_SERVER", "").strip()
    password = os.environ.get("PYROSCOPE_PASSWORD", "").strip()
    if _started or not server or not password:
        return False
    tags = {
        "component": component,
        "release": os.environ.get("SENTRY_RELEASE", "") or "unknown",
        "environment": os.environ.get("SENTRY_ENVIRONMENT", "production"),
    }
    try:
        import pyroscope

        pyroscope.configure(
            application_name=SERVICE,
            server_address=server,
            basic_auth_username=os.environ.get("PYROSCOPE_USER", "vsuite"),
            basic_auth_password=password,
            tags=tags,
            # Allocations too: what fills memory on a crowded droplet.
            mem_enabled=True,
        )
    except Exception:
        # A profiler that won't start must never take the app down with it.
        log.exception("pyroscope didn't start")
        return False
    _started = True
    _tags.update(tags)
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


# Wall-clock sampling for a few endpoints.
#
# The agent samples CPU, so a request that spends its time blocked (on a row
# lock, a pool slot, the network) hardly shows up in it. The endpoints below
# are also sampled by wall clock, one request at a time: a thread here reads
# the request thread's stack every WALL_CLOCK_INTERVAL and, when the request
# ends, sends what it saw as Pyroscope's "wall" profile type for this service
# (same labels, plus `endpoint`). The agent can't do this itself: its
# oncpu=False is process-wide and would turn every CPU profile into wall time.
WALL_CLOCK_ENDPOINTS = frozenset({"/o/token/"})
WALL_CLOCK_INTERVAL = 0.01


@contextmanager
def wall_clock(name: str | None) -> Iterator[None]:
    """Sample this thread's wall-clock time while the block runs, if `name`
    is one of WALL_CLOCK_ENDPOINTS."""
    if not _started or name not in WALL_CLOCK_ENDPOINTS:
        yield
        return
    sampler = _WallSampler(threading.get_ident(), name)
    sampler.start()
    try:
        yield
    finally:
        sampler.done.set()


class _WallSampler(threading.Thread):
    def __init__(self, target: int, name: str):
        super().__init__(name="wall-clock-sampler", daemon=True)
        self.target = target
        self.endpoint = name
        self.done = threading.Event()
        # Folded stack -> seconds seen there.
        self.stacks: Counter[str] = Counter()

    def run(self) -> None:
        start = last = time.time()
        while not self.done.wait(WALL_CLOCK_INTERVAL):
            now = time.time()
            frame = sys._current_frames().get(self.target)
            if frame is not None:
                self.stacks[fold(frame)] += now - last
            last = now
        try:
            send_wall(self.endpoint, self.stacks, start, time.time())
        except Exception:
            log.warning("wall-clock profile not sent", exc_info=True)


def fold(frame) -> str:
    """A stack in Pyroscope's folded format, outermost first, with the
    function names the agent uses."""
    names = []
    while frame is not None:
        names.append(frame.f_code.co_qualname)
        frame = frame.f_back
    return ";".join(reversed(names))


def send_wall(name: str, stacks: Counter[str], start: float, end: float) -> None:
    lines = [f"{stack} {round(seconds * 1000)}" for stack, seconds in stacks.items()]
    lines = [line for line in lines if not line.endswith(" 0")]
    if not lines:
        return
    labels = ",".join(f"{k}={v}" for k, v in sorted({**_tags, "endpoint": name}.items()))
    query = urllib.parse.urlencode(
        {
            "name": f"{SERVICE}.wall{{{labels}}}",
            "from": int(start),
            "until": max(int(end), int(start) + 1),
            "format": "folded",
            # Each count is milliseconds: a sample's weight is the time since
            # the last one, so a late wake-up doesn't undercount.
            "sampleRate": 1000,
            "units": "samples",
            "aggregationType": "sum",
            "spyName": "pyspy",
        }
    )
    server = os.environ["PYROSCOPE_SERVER"].strip().rstrip("/")
    request = urllib.request.Request(
        f"{server}/ingest?{query}", data="\n".join(lines).encode(), method="POST"
    )
    user = os.environ.get("PYROSCOPE_USER", "vsuite")
    secret = base64.b64encode(f"{user}:{os.environ['PYROSCOPE_PASSWORD'].strip()}".encode())
    request.add_header("Authorization", f"Basic {secret.decode()}")
    request.add_header("Content-Type", "text/plain")
    with urllib.request.urlopen(request, timeout=5) as response:
        response.read()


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
    """Labels each request's profile samples with its route (route_name),
    and samples WALL_CLOCK_ENDPOINTS by wall clock too."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not _started:
            return self.get_response(request)
        name = route_name(request)
        with endpoint(name), wall_clock(name):
            return self.get_response(request)
