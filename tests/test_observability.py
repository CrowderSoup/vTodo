"""observability/: what reaches GlitchTip, and what doesn't.

The SDK is started with an in-memory transport, so nothing leaves the process.
"""
import logging

import pytest
import sentry_sdk
from django.http import HttpResponse
from django.urls import path
from rest_framework.authentication import BaseAuthentication
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

import observability
from observability.testing import MemoryTransport
from apps.users.models import User


@pytest.fixture
def sent():
    transport = MemoryTransport()
    assert observability.init("web", dsn="https://key@errors.example.test/1", transport=transport)
    # A real request gets an isolation scope of its own from the SDK's WSGI
    # and ASGI wrappers, but the test client skips those, so UserMiddleware's
    # event processors would pile up on one scope from test to test, and an
    # earlier test's user would be the one an event names. (SQLite hid this:
    # it hands a rolled-back user's id to the next test's user.)
    with sentry_sdk.isolation_scope():
        yield transport
    sentry_sdk.get_client().flush()
    # Off, as when there's no DSN. sentry_sdk.init() with no DSN would still
    # count as initialized, so UserMiddleware would go on adding a processor
    # to the shared scope on every later test's request, and each request's
    # scope (forked from that one) would name those tests' users.
    sentry_sdk.get_global_scope().set_client(None)


# --- a tiny urlconf: a page that fails, an API view, and the health check ----

def boom(request):
    raise RuntimeError("kaboom")


class HeaderUserAuth(BaseAuthentication):
    """Stands in for the OAuth bearer check, which also runs inside the view."""

    def authenticate(self, request):
        pk = request.headers.get("X-Test-User")
        return (User.objects.get(pk=pk), None) if pk else None


class FailingApi(APIView):
    authentication_classes = [HeaderUserAuth]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        raise ValueError("api broke")


class OkApi(FailingApi):
    def get(self, request):
        logging.getLogger("apps.test").info("listed things")
        return Response({"ok": True})


urlpatterns = [
    path("boom/", boom),
    path("api/fail/", FailingApi.as_view()),
    path("api/ok/", OkApi.as_view()),
    path("up/", lambda request: HttpResponse("OK")),
]


@pytest.fixture
def urls(settings):
    settings.ROOT_URLCONF = __name__


# --- tests ---------------------------------------------------------------------


def test_nothing_starts_without_a_dsn(monkeypatch):
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert observability.init("web") is False


def test_health_checks_are_not_traced_and_parents_decide():
    assert observability.traces_sampler({"wsgi_environ": {"PATH_INFO": "/up/"}}) == 0.0
    assert observability.traces_sampler({"asgi_scope": {"path": "/up"}}) == 0.0
    assert observability.traces_sampler({"wsgi_environ": {"PATH_INFO": "/board/"}}) == 1.0
    assert observability.traces_sampler({"parent_sampled": False, "wsgi_environ": {"PATH_INFO": "/x"}}) == 0.0


@pytest.mark.django_db
def test_a_page_error_is_sent_with_the_user_and_component(client, urls, sent):
    user = User.objects.create_user(username="aaron")
    client.force_login(user)
    client.raise_request_exception = False
    assert client.get("/boom/").status_code == 500
    sentry_sdk.get_client().flush()

    (event,) = [e for e in sent.items("event") if e.get("exception")]
    assert event["exception"]["values"][-1]["value"] == "kaboom"
    assert event["user"] == {"id": str(user.pk), "username": "aaron", "kind": user.kind}
    assert event["tags"]["component"] == "web"
    # No cookies or headers: send_default_pii is off.
    assert "cookies" not in event.get("request", {})


@pytest.mark.django_db
def test_an_api_error_names_the_user_the_api_authenticated(client, urls, sent):
    """The API's caller is only known inside the view; the event still has them."""
    user = User.objects.create_user(username="claude-agent")
    client.raise_request_exception = False
    assert client.get("/api/fail/", HTTP_X_TEST_USER=str(user.pk)).status_code == 500
    sentry_sdk.get_client().flush()

    (event,) = [e for e in sent.items("event") if e.get("exception")]
    assert event["exception"]["values"][-1]["value"] == "api broke"
    assert event["user"]["id"] == str(user.pk)


def wsgi_get(path, **headers):
    """A request through the real WSGI app; the test client skips the WSGI
    layer, which is where the SDK starts a request's transaction."""
    from wsgiref.util import setup_testing_defaults

    from django.core.wsgi import get_wsgi_application

    environ = {"PATH_INFO": path, "HTTP_HOST": "localhost", **headers}
    setup_testing_defaults(environ)
    status = []
    body = b"".join(get_wsgi_application()(environ, lambda s, h, *a: status.append(s)))
    return int(status[0].split()[0]), body


@pytest.mark.django_db(transaction=True)
def test_each_request_names_only_its_own_user(urls, sent):
    """UserMiddleware adds its event processor to the isolation scope, which
    the SDK forks for every real request: one request's user never ends up
    on the next request's errors."""
    first, second = User.objects.create_user(username="first"), User.objects.create_user(username="second")
    assert wsgi_get("/api/fail/", HTTP_X_TEST_USER=str(first.pk))[0] == 500
    assert wsgi_get("/api/fail/", HTTP_X_TEST_USER=str(second.pk))[0] == 500
    sentry_sdk.get_client().flush()

    events = [e for e in sent.items("event") if e.get("exception")]
    assert [e["user"]["id"] for e in events] == [str(first.pk), str(second.pk)]


@pytest.mark.django_db(transaction=True)
def test_requests_are_traced_and_logs_share_the_trace(urls, sent):
    user = User.objects.create_user()
    assert wsgi_get("/api/ok/", HTTP_X_TEST_USER=str(user.pk))[0] == 200
    assert wsgi_get("/up/")[0] == 200
    sentry_sdk.get_client().flush()

    transactions = sent.items("transaction")
    assert [t["transaction"] for t in transactions] == ["/api/ok/"]  # /up/ isn't traced
    trace_id = transactions[0]["contexts"]["trace"]["trace_id"]
    assert any(span["op"] == "db" for span in transactions[0]["spans"])  # SQL is a span

    logs = [log for batch in sent.items("log") for log in batch["items"]]
    (line,) = [log for log in logs if log["body"] == "listed things"]
    assert line["trace_id"] == trace_id


def test_stdout_log_lines_carry_the_trace_id(sent):
    record = logging.LogRecord("apps.x", logging.INFO, __file__, 1, "hi", None, None)
    observability.TraceIdFilter().filter(record)
    assert record.trace_id == "-"

    with sentry_sdk.start_transaction(name="t") as txn:
        observability.TraceIdFilter().filter(record)
        assert record.trace_id == txn.trace_id


def test_trace_headers_only_go_to_our_services(sent):
    from sentry_sdk.tracing_utils import should_propagate_trace

    c = sentry_sdk.get_client()
    assert should_propagate_trace(c, "https://vtodo.crowdersoup.com/api/v1/tasks/")
    assert should_propagate_trace(c, "http://vupload:8080/v1/uploads")
    assert not should_propagate_trace(c, "https://www.googleapis.com/calendar/v3")
    assert not should_propagate_trace(c, "https://app.ourskylight.com/api")


# --- scanner noise, profile labels, heartbeats --------------------------------

def test_unmatched_paths_are_not_transactions():
    """The SDK names a request no route matched by its URL (source "url")."""
    keep = observability.before_send_transaction

    def txn(name, source, op="http.server"):
        return {"transaction": name, "transaction_info": {"source": source}, "contexts": {"trace": {"op": op}}}

    assert keep(txn("/backup.tar", "url"), {}) is None
    assert keep(txn("/api/tasks/{pk}/", "route"), {}) is not None
    assert keep(txn("apps.attachments.tasks.purge_vupload_deletions", "task", op="task"), {}) is not None


def test_a_request_samples_carry_its_route(client, monkeypatch):
    import sys
    import types
    from contextlib import contextmanager

    from observability import profiling

    seen = []

    @contextmanager
    def tag_wrapper(tags):
        seen.append(dict(tags))
        yield

    monkeypatch.setitem(sys.modules, "pyroscope", types.SimpleNamespace(tag_wrapper=tag_wrapper))
    monkeypatch.setattr(profiling, "_started", True)
    client.get("/up/")
    client.get("/no/such/page/")
    assert seen == [{"endpoint": "/up/"}, {"endpoint": "unmatched"}]


def test_the_profiler_stays_off_without_its_settings(monkeypatch):
    from observability import profiling

    monkeypatch.delenv("PYROSCOPE_SERVER", raising=False)
    monkeypatch.setattr(profiling, "_started", False)
    assert profiling.start("web") is False


def test_a_scheduled_job_pings_its_heartbeat(settings, monkeypatch):
    from config.periodic import Job

    pinged = []
    monkeypatch.setattr(observability.requests, "post", lambda url, timeout: pinged.append(url) or _Ok())
    settings.HEARTBEATS = {"tests.test_observability.types_ns": "https://hb.example.test/x/"}
    Job("tests.test_observability.types_ns", 600).run(lock=False)
    Job("tests.test_observability._Ok", 600).run(lock=False)
    assert pinged == ["https://hb.example.test/x/"]


def test_a_failed_ping_is_only_logged(monkeypatch, caplog):
    import requests

    def down(url, timeout):
        raise requests.ConnectionError("no route")

    monkeypatch.setattr(observability.requests, "post", down)
    observability.heartbeat("https://hb.example.test/x/")  # doesn't raise
    assert "heartbeat ping failed" in caplog.text


class _Ok:
    def raise_for_status(self):
        pass


def types_ns(**kw):
    import types

    return types.SimpleNamespace(**kw)


def _blocked_on_a_lock(seconds):
    import time

    time.sleep(seconds)


def test_wall_clock_endpoints_record_where_the_time_went(monkeypatch):
    """CPU samples miss a request that waits; the wall-clock sampler sees the
    frame it waited in, weighted by how long."""
    from observability import profiling

    sent = []
    monkeypatch.setattr(profiling, "_started", True)
    monkeypatch.setattr(profiling, "send_wall", lambda *args: sent.append(args))
    with profiling.wall_clock("/o/token/"):
        _blocked_on_a_lock(0.2)
    for thread in __import__("threading").enumerate():
        if thread.name == "wall-clock-sampler":
            thread.join(2)
    [(name, stacks, start, end)] = sent
    assert name == "/o/token/"
    waited = sum(s for stack, s in stacks.items() if stack.endswith("_blocked_on_a_lock"))
    assert 0.12 < waited < 0.35
    assert 0.19 < end - start < 1


def test_other_endpoints_are_not_wall_clock_sampled(monkeypatch):
    from observability import profiling

    monkeypatch.setattr(profiling, "_started", True)
    monkeypatch.setattr(profiling, "send_wall", lambda *args: pytest.fail("sampled"))
    with profiling.wall_clock("/somewhere/else/"):
        pass
    with profiling.wall_clock(None):
        pass


def test_wall_clock_profiles_go_to_pyroscope_as_the_wall_type(monkeypatch):
    import urllib.parse
    from collections import Counter

    from observability import profiling

    requests = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b""

    def urlopen(request, timeout):
        requests.append(request)
        return Response()

    monkeypatch.setenv("PYROSCOPE_SERVER", "https://pyro.example/pyroscope/")
    monkeypatch.setenv("PYROSCOPE_PASSWORD", "pw")
    monkeypatch.setattr(profiling, "_tags", {"component": "web", "release": "r1"})
    monkeypatch.setattr(profiling.urllib.request, "urlopen", urlopen)
    profiling.send_wall("/o/token/", Counter({"a;b": 1.25, "a;c": 0.0001}), 100.0, 101.3)
    [request] = requests
    url = urllib.parse.urlsplit(request.full_url)
    query = dict(urllib.parse.parse_qsl(url.query))
    assert url.path == "/pyroscope/ingest"
    assert query["name"] == f"{profiling.SERVICE}.wall{{component=web,endpoint=/o/token/,release=r1}}"
    assert (query["from"], query["until"], query["sampleRate"]) == ("100", "101", "1000")
    assert request.data == b"a;b 1250"  # under a millisecond is dropped
    assert request.get_header("Authorization").startswith("Basic ")
