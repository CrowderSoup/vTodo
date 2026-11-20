import json
import os

import pytest

os.environ.setdefault("VTODO_API_TOKEN", "test-token")

from mcp_server import server  # noqa: E402
from mcp_server.client import VtodoClient  # noqa: E402

FIELDS = [{"id": 1, "name": "Priority", "kind": "select", "options": [{"label": "Critical", "color": "rose"}],
           "ask_reason": False, "order": 0}]


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        pass


@pytest.fixture
def calls(monkeypatch):
    calls = []
    client = VtodoClient("http://vtodo.test", "tok")

    def fake_request(method, url, headers=None, **kwargs):
        calls.append({"method": method, "url": url, **kwargs})
        if url.endswith("/fields/"):
            return FakeResponse(FIELDS)
        if url.endswith("/statuses/"):
            return FakeResponse([])
        return FakeResponse([] if method == "GET" else {"id": 3})

    monkeypatch.setattr(client._session, "request", fake_request)
    monkeypatch.setattr(server, "_current_client", lambda: client)
    return calls


def test_list_fields(calls):
    assert json.loads(server.list_fields())[0]["name"] == "Priority"


def test_create_task_sends_fields_and_reasons(calls):
    server.create_task(
        "Book flights",
        custom_fields={"Priority": "Critical", "Waiting on": "Aaron"},
        field_reasons={"Waiting on": "Drive or fly?"},
    )

    assert calls[-1]["json"]["custom_fields"] == {"Priority": "Critical", "Waiting on": "Aaron"}
    assert calls[-1]["json"]["field_reasons"] == {"Waiting on": "Drive or fly?"}


def test_update_task_can_send_only_a_reason(calls):
    server.update_task(3, field_reasons={"Waiting on": "And which hotel?"})

    assert calls[-1]["method"] == "PATCH"
    assert calls[-1]["json"] == {"field_reasons": {"Waiting on": "And which hotel?"}}


def test_list_tasks_filters_by_field(calls):
    server.list_tasks(custom_fields={"Priority": "Critical", "Waiting on": None})

    task_call = next(c for c in calls if c["url"].endswith("/tasks/"))
    assert task_call["params"]["field"] == ["Priority=Critical", "Waiting on="]
