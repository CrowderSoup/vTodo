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
    yield transport
    sentry_sdk.get_client().flush()
    sentry_sdk.init()  # no DSN: back to sending nothing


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
