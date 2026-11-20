import json
import os

import pytest

os.environ.setdefault("VTODO_API_TOKEN", "test-token")

from mcp_server import server  # noqa: E402
from mcp_server.client import VtodoClient  # noqa: E402

AGENTS = [
    {"id": 5, "name": "Spotter", "kind": "agent", "parent": 1},
    {"id": 6, "name": "Brush", "kind": "agent", "parent": 1},
    {"id": 7, "name": "brush", "kind": "agent", "parent": 1},
]
WORKSPACES = [{"id": 4, "name": "CPU", "kind": "shared", "role": "member"}]


class FakeResponse:
    def __init__(self, payload):
        self.status_code = 200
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
        calls.append({"method": method, "url": url, "headers": dict(headers or {}), **kwargs})
        if url.endswith("/agents/"):
            return FakeResponse(AGENTS)
        if url.endswith("/workspaces/"):
            return FakeResponse(WORKSPACES)
        return FakeResponse([] if method == "GET" else {"id": 3})

    monkeypatch.setattr(client._session, "request", fake_request)
    monkeypatch.setattr(server, "_current_client", lambda: client)
    return calls


def test_act_as_by_name_sends_the_agents_id(calls):
    server.add_comment(3, "Shipped", act_as="spotter")

    assert calls[-1]["url"].endswith("/comments/")
    assert calls[-1]["headers"] == {"X-Vtodo-Act-As": "5"}


def test_act_as_by_id_skips_the_lookup(calls):
    server.claim_next_task(act_as=6)

    assert [c["url"] for c in calls] == ["http://vtodo.test/api/v1/tasks/claim-next/"]
    assert calls[0]["headers"] == {"X-Vtodo-Act-As": "6"}


def test_act_as_and_workspace_together(calls):
    server.create_task("Vacuum", workspace="CPU", act_as="Spotter")

    workspace_lookup = next(c for c in calls if c["url"].endswith("/workspaces/"))
    assert workspace_lookup["headers"] == {"X-Vtodo-Act-As": "5"}
    assert calls[-1]["headers"] == {"X-Vtodo-Act-As": "5", "X-Workspace-Id": "4"}


def test_without_act_as_no_header(calls):
    server.list_tasks()

    assert calls[-1]["headers"] == {}


def test_unknown_agent_name(calls):
    result = server.add_comment(3, "Hi", act_as="Coach")

    assert result.startswith("Error 404")
    assert "list_agents" in result
    assert not any(c["method"] == "POST" for c in calls)


def test_ambiguous_agent_name(calls):
    assert server.add_comment(3, "Hi", act_as="Brush").startswith("Error 400")


def test_every_tool_with_a_workspace_takes_act_as():
    import inspect

    for name, fn in vars(server).items():
        if not callable(fn) or name.startswith("_"):
            continue
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            continue
        if "workspace" in params:
            assert "act_as" in params, name


def test_list_agents(calls):
    assert json.loads(server.list_agents())[0]["name"] == "Spotter"
