"""config/asgi.py: one process serves Django and, on the MCP host, the MCP
server, whose tools call the API in-process (mcp_server/inprocess.py)."""

import asyncio
import json
from datetime import timedelta

import httpx
import pytest
from django.utils import timezone
from oauth2_provider.models import get_access_token_model, get_application_model

from apps.tasks.models import Task, TaskActivity
from apps.users.models import User

MCP_HOST = "mcp.vtodo.example.test"
RESOURCE = f"https://{MCP_HOST}/mcp"
MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "Mcp-Protocol-Version": "2025-06-18",
}


@pytest.fixture(autouse=True)
def mcp_resource(settings):
    settings.VTODO_MCP_RESOURCE_URL = RESOURCE


@pytest.fixture(autouse=True)
def fresh_caches():
    from mcp_server import server

    server._whoami_cache.clear()
    server._vtodo_clients.clear()
    yield
    server._whoami_cache.clear()
    server._vtodo_clients.clear()


def token_for(user, scope="tasks"):
    """An OAuth access token minted for the MCP resource, as Claude gets."""
    application = get_application_model().objects.create(
        user=user,
        name="Claude",
        client_type="public",
        authorization_grant_type="authorization-code",
    )
    return get_access_token_model().objects.create(
        user=user,
        application=application,
        token=f"mcp-token-{user.pk}-{scope}",
        expires=timezone.now() + timedelta(hours=1),
        scope=scope,
        resource=[RESOURCE],
    ).token


def request(method, path, host=MCP_HOST, mcp_hostname=MCP_HOST, **kwargs):
    from config.asgi import build, make_mcp_app

    async def go():
        mcp_app = make_mcp_app()
        async with mcp_app.router.lifespan_context(mcp_app):
            transport = httpx.ASGITransport(app=build(mcp_app, mcp_hostname))
            async with httpx.AsyncClient(transport=transport, base_url=f"https://{host}") as http:
                return await http.request(method, path, **kwargs)

    return asyncio.run(go())


def call_tool(token, name, arguments=None, **kwargs):
    return request(
        "POST",
        "/mcp",
        headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}},
        **kwargs,
    )


def tool_text(response):
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert not result.get("isError"), result
    return result["content"][0]["text"]


@pytest.fixture
def aaron(transactional_db):
    return User.objects.create_user(username="aaron")


def test_a_tool_call_reaches_the_api_in_process_as_the_caller(aaron):
    workspaces = json.loads(tool_text(call_tool(token_for(aaron), "list_workspaces")))

    assert [w["name"] for w in workspaces] == ["Personal"]


def test_changes_made_through_mcp_are_recorded_as_mcp(aaron):
    tool_text(call_tool(token_for(aaron), "create_task", {"title": "Fold MCP into web"}))

    task = Task.objects.get(title="Fold MCP into web")
    assert TaskActivity.objects.filter(task=task, action=TaskActivity.CREATED).get().source == TaskActivity.SOURCE_MCP


def test_no_token_gets_the_oauth_challenge(transactional_db):
    response = request("POST", "/mcp", headers=MCP_HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})

    assert response.status_code == 401
    assert "resource_metadata" in response.headers["www-authenticate"]
    # Browser clients have to be able to read that challenge.
    assert "WWW-Authenticate" in response.headers["access-control-expose-headers"]


def test_a_token_vtodo_doesnt_know_is_refused(transactional_db):
    response = call_tool("not-a-real-token", "list_workspaces")

    assert response.status_code == 401


def test_a_token_without_the_tasks_scope_is_refused(aaron):
    response = call_tool(token_for(aaron, scope="read"), "list_workspaces")

    assert response.status_code == 401


def test_cors_preflight_is_answered_without_a_token():
    response = request("OPTIONS", "/mcp")

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"
    assert "Authorization" in response.headers["access-control-allow-headers"]


def test_protected_resource_metadata_is_on_the_mcp_host():
    response = request("GET", "/.well-known/oauth-protected-resource/mcp")

    assert response.status_code == 200
    assert response.json()["authorization_servers"]


def test_the_mcp_host_answers_its_health_check():
    assert request("GET", "/up").status_code == 200


def test_the_mcp_host_serves_nothing_else():
    # Not the board, and not Django's OAuth server: that's on the web host.
    assert request("GET", "/").status_code == 404
    assert request("GET", "/o/authorize/").status_code == 404


@pytest.mark.django_db
def test_the_web_host_is_django():
    assert request("GET", "/up/", host="localhost").status_code == 200
    assert request("POST", "/mcp", host="localhost").status_code == 404


def test_with_no_mcp_host_mcp_is_served_on_any_host(aaron):
    response = call_tool(token_for(aaron), "list_workspaces", host="localhost", mcp_hostname="")

    assert "Personal" in tool_text(response)
