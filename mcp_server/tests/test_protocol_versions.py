"""Clients on either side of MCP's 2026-07-28 revision can use the server.

2026-07-28 drops the initialize handshake (each POST carries its protocol
version, client info and capabilities in params._meta) and makes ttlMs and
cacheScope required on list results: OpenCode's client rejects a tools/list
without them. Clients on 2025-06-18 or 2025-11-25 still initialize first."""

import pytest
from starlette.testclient import TestClient

from config.asgi import make_mcp_app
from mcp_server import server

HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    # Any token: the fixture fakes whoami to accept it.
    "Authorization": "Bearer caller-token",
}
MODERN = "2026-07-28"


@pytest.fixture
def http(monkeypatch):
    monkeypatch.setattr(server.VtodoClient, "list_workspaces", lambda self: [{"id": 1, "name": "Personal"}])
    monkeypatch.setattr(server, "_token_is_valid", lambda token: True)
    server._whoami_cache.clear()
    server._vtodo_clients.clear()
    with TestClient(make_mcp_app(), base_url="http://localhost") as client:
        yield client
    server._vtodo_clients.clear()


def _modern(http, method, params=None):
    meta = {
        "io.modelcontextprotocol/protocolVersion": MODERN,
        "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    headers = {**HEADERS, "Mcp-Protocol-Version": MODERN, "Mcp-Method": method}
    if params and "name" in params:
        headers["Mcp-Name"] = params["name"]
    return http.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": {**(params or {}), "_meta": meta}},
    )


def test_a_modern_tools_list_says_how_long_it_may_be_cached(http):
    response = _modern(http, "tools/list")

    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["ttlMs"] == 0
    assert result["cacheScope"] == "private"
    assert "list_workspaces" in {t["name"] for t in result["tools"]}


def test_a_modern_resources_list_says_how_long_it_may_be_cached(http):
    result = _modern(http, "resources/list").json()["result"]

    assert {"ttlMs", "cacheScope"} <= result.keys()
    assert "vtodo://statuses" in {r["uri"] for r in result["resources"]}


def test_a_modern_tool_call(http):
    response = _modern(http, "tools/call", {"name": "list_workspaces", "arguments": {}})

    assert response.status_code == 200, response.text
    assert "Personal" in response.json()["result"]["content"][0]["text"]


@pytest.mark.parametrize("version", ["2025-06-18", "2025-11-25"])
def test_a_client_on_an_older_revision_initializes_and_calls_tools(http, version):
    initialized = http.post(
        "/mcp",
        headers=HEADERS,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": version,
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        },
    )
    assert initialized.status_code == 200, initialized.text
    result = initialized.json()["result"]
    assert result["protocolVersion"] == version
    assert result["serverInfo"]["name"] == "vtodo"

    headers = {**HEADERS, "Mcp-Protocol-Version": version}
    listed = http.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert listed.status_code == 200, listed.text
    assert "list_workspaces" in {t["name"] for t in listed.json()["result"]["tools"]}

    called = http.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "list_workspaces", "arguments": {}},
        },
    )
    assert called.status_code == 200, called.text
    assert "Personal" in called.json()["result"]["content"][0]["text"]


def test_a_modern_request_without_a_token_is_sent_to_sign_in(http):
    headers = {k: v for k, v in HEADERS.items() if k != "Authorization"}
    response = http.post(
        "/mcp",
        headers={**headers, "Mcp-Protocol-Version": MODERN, "Mcp-Method": "tools/list"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )

    assert response.status_code == 401
    assert "oauth-protected-resource" in response.headers["www-authenticate"]
