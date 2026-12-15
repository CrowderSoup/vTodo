"""The MCP server's traces and logs: a tool call is one trace, and the API
calls it makes (in a worker thread) belong to it."""

import logging
import pytest
import sentry_sdk

from starlette.testclient import TestClient

import observability
from config.asgi import make_mcp_app
from mcp_server import server
from mcp_server.client import VtodoAPIError
from observability.testing import MemoryTransport

HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "Mcp-Protocol-Version": "2025-06-18",
    # Any token: the fixture fakes whoami to accept it.
    "Authorization": "Bearer caller-token",
}


@pytest.fixture
def sent():
    transport = MemoryTransport()
    observability.init("mcp", dsn="https://key@errors.example.test/1", transport=transport)
    yield transport
    sentry_sdk.get_client().flush()
    # Off, as when there's no DSN. sentry_sdk.init() with no DSN would still
    # count as initialized, so UserMiddleware would go on adding a processor
    # to the shared scope on every later test's request, and each request's
    # scope (forked from that one) would name those tests' users.
    sentry_sdk.get_global_scope().set_client(None)


def test_a_tool_call_is_one_trace_with_the_api_call_in_it(monkeypatch, sent):
    seen = {}

    def list_workspaces(self):
        # What the outgoing API request would carry as its sentry-trace header.
        seen["traceparent"] = sentry_sdk.get_traceparent()
        return [{"id": 1, "name": "Personal"}]

    monkeypatch.setattr(server.VtodoClient, "list_workspaces", list_workspaces)
    monkeypatch.setattr(server, "_token_is_valid", lambda token: True)
    server._whoami_cache.clear()
    server._vtodo_clients.clear()
    with TestClient(make_mcp_app(), base_url="http://localhost") as http:
        r = http.post("/mcp", headers=HEADERS, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "list_workspaces", "arguments": {}},
        })
    assert r.status_code == 200
    sentry_sdk.get_client().flush()

    (txn,) = sent.items("transaction")
    assert txn["tags"]["component"] == "mcp"
    assert seen["traceparent"].split("-")[0] == txn["contexts"]["trace"]["trace_id"]
    (tool,) = [s for s in txn["spans"] if s["op"] == "mcp.tool"]
    assert tool["description"] == "list_workspaces"
    # The API call happened inside the tool's span.
    assert seen["traceparent"].split("-")[1] == tool["span_id"]


def test_a_bug_in_a_tool_is_reported(monkeypatch, sent):
    def broken(self):
        raise RuntimeError("list_workspaces broke")

    monkeypatch.setattr(server.VtodoClient, "list_workspaces", broken)
    monkeypatch.setattr(server, "_token_is_valid", lambda token: True)
    server._whoami_cache.clear()
    server._vtodo_clients.clear()
    with TestClient(make_mcp_app(), base_url="http://localhost") as http:
        r = http.post("/mcp", headers=HEADERS, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "list_workspaces", "arguments": {}},
        })
    assert r.json()["result"]["isError"]
    sentry_sdk.get_client().flush()
    # Once: MCPServer logs it (logger.exception), and the tool wrapper
    # doesn't report it again. The bug is the logged error's cause.
    (event,) = [e for e in sent.items("event") if e.get("exception")]
    assert "list_workspaces broke" in [v["value"] for v in event["exception"]["values"]]


@pytest.mark.parametrize(("status", "level"), [(401, logging.WARNING), (500, logging.WARNING), (404, logging.INFO)])
def test_api_errors_returned_to_the_caller_are_logged(caplog, status, level):
    caplog.set_level(logging.INFO, logger="vtodo.mcp")
    assert server._err(VtodoAPIError(status, "nope")) == f"Error {status}: nope"
    (record,) = [r for r in caplog.records if r.name == "vtodo.mcp"]
    assert record.levelno == level
