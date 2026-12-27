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


def list_tools(token):
    return request(
        "POST",
        "/mcp",
        headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )


@pytest.fixture
def api_requests(monkeypatch):
    """Every request mcp_server makes to the API, in-process or over the
    network."""
    import requests

    from mcp_server import inprocess

    seen = []
    in_process_send = inprocess.DjangoAdapter.send
    network_send = requests.adapters.HTTPAdapter.send

    def record_in_process(self, request, *a, **kw):
        seen.append(request.url)
        return in_process_send(self, request, *a, **kw)

    def record_network(self, request, *a, **kw):
        seen.append(request.url)
        return network_send(self, request, *a, **kw)

    monkeypatch.setattr(inprocess.DjangoAdapter, "send", record_in_process)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", record_network)
    return seen


def test_checking_a_token_makes_no_request_to_whoami(aaron, api_requests):
    """The token check calls django-oauth-toolkit directly, not the whoami
    endpoint through Django's middleware (in-process or over the network)."""
    response = list_tools(token_for(aaron))

    assert response.status_code == 200, response.text
    assert api_requests == []


def test_a_tool_call_requests_only_the_api_it_uses(aaron, api_requests):
    tool_text(call_tool(token_for(aaron), "list_workspaces"))

    assert [url for url in api_requests if "/mcp/whoami/" in url] == []
    assert len(api_requests) == 1


def test_an_expired_token_is_refused(aaron):
    token = token_for(aaron)
    get_access_token_model().objects.filter(token=token).update(expires=timezone.now() - timedelta(seconds=1))

    assert list_tools(token).status_code == 401


def test_a_token_for_another_resource_is_refused(aaron):
    token = token_for(aaron)
    get_access_token_model().objects.filter(token=token).update(resource=["https://elsewhere.example.test/"])

    assert list_tools(token).status_code == 401


def test_a_revoked_token_stops_working_on_its_next_tool_call(aaron):
    """The check is cached for a few seconds, but every tool call's API
    request checks the token again. A 401 there drops it from the cache, so
    the request after that is refused outright and the client re-auths."""
    from mcp_server import server

    token = token_for(aaron)
    tool_text(call_tool(token, "list_workspaces"))
    assert server._token_key(token) in server._whoami_cache

    get_access_token_model().objects.get(token=token).revoke()

    result = call_tool(token, "list_workspaces").json()["result"]
    assert result["content"][0]["text"].startswith("Error 401")
    assert server._token_key(token) not in server._whoami_cache
    assert list_tools(token).status_code == 401


def test_a_revoked_token_is_refused_once_its_check_expires(aaron, monkeypatch):
    from mcp_server import server

    now = [1000.0]
    monkeypatch.setattr(server.time, "monotonic", lambda: now[0])
    token = token_for(aaron)
    assert list_tools(token).status_code == 200

    get_access_token_model().objects.get(token=token).revoke()
    assert list_tools(token).status_code == 200  # still within the TTL

    now[0] += server._WHOAMI_CACHE_TTL_SECONDS + 1
    assert list_tools(token).status_code == 401


@pytest.fixture
def video(settings, tmp_path):
    (tmp_path / "landing").mkdir()
    (tmp_path / "landing" / "film.mp4").write_bytes(bytes(range(256)) * 4)
    settings.STATIC_ROOT = tmp_path
    return "/static/landing/film.mp4"


def test_videos_are_streamed_with_ranges(video):
    whole = request("GET", video, host="vtodo.example.test")
    assert whole.status_code == 200
    assert whole.headers["content-type"] == "video/mp4"
    assert "immutable" in whole.headers["cache-control"]
    assert len(whole.content) == 1024

    part = request("GET", video, host="vtodo.example.test", headers={"Range": "bytes=2-5"})
    assert part.status_code == 206
    assert part.headers["content-range"] == "bytes 2-5/1024"
    assert part.content == bytes([2, 3, 4, 5])


@pytest.mark.parametrize("path", ["/static/landing/nope.mp4", "/static/%2e%2e/%2e%2e/secret.mp4"])
def test_a_missing_video_is_a_404(video, path):
    response = request("GET", path, host="vtodo.example.test")
    assert response.status_code == 404
    assert "cache-control" not in response.headers
