"""End-to-end tests for RFC 8628 Device Authorization Grant (vChat / native apps)."""

import asyncio
import json
import re
from datetime import timedelta
from importlib import import_module
from urllib.parse import urlencode

import httpx
import pytest
from django.apps import apps
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from oauth2_provider.models import AccessToken, Application, DeviceGrant, RefreshToken
from rest_framework.test import APIClient

from apps.api.device_oauth import INVALID_CODE_ERROR
from apps.api.tasks import purge_expired_device_grants
from apps.tasks.models import Project, Task, TaskActivity
from apps.users.agents import create_agent
from apps.users.models import User

DEVICE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
FORM_CT = "application/x-www-form-urlencoded"
FORM_CT_UTF8 = "application/x-www-form-urlencoded; charset=utf-8"

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


def _post_form(client, url, data, content_type=FORM_CT, **extra):
    return client.post(url, urlencode(data), content_type=content_type, **extra)


def _start_device_flow(client, client_id="vchat", scope="tasks", content_type=FORM_CT, **extra):
    data = {"client_id": client_id}
    if scope is not None:
        data["scope"] = scope
    return _post_form(client, "/o/device-authorization/", data, content_type=content_type, **extra)


def _poll_token(client, device_code, client_id="vchat"):
    return _post_form(
        client,
        "/o/token/",
        {
            "grant_type": DEVICE_GRANT_TYPE,
            "device_code": device_code,
            "client_id": client_id,
        },
    )


def _bearer_client(access_token, **headers):
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}", **headers)
    return api


def _complete_device_flow(client, user, client_id="vchat"):
    auth_data = _start_device_flow(client, client_id=client_id).json()
    client.force_login(user)
    resp = client.post("/o/device/", {"user_code": auth_data["user_code"], "action": "approve"})
    assert resp.status_code == 200
    token_resp = _poll_token(client, auth_data["device_code"], client_id=client_id)
    assert token_resp.status_code == 200
    return auth_data, token_resp.json()


def test_vchat_migration_repairs_existing_row_and_reverses():
    mig = import_module("apps.api.migrations.0002_vchat_oauth_application")

    app = Application.objects.get(client_id="vchat")
    assert app.name == "vChat"
    assert app.client_type == Application.CLIENT_PUBLIC
    assert app.authorization_grant_type == Application.GRANT_DEVICE_CODE
    assert app.client_secret == ""

    # Corrupt the row and verify update_or_create repairs it cleanly.
    Application.objects.filter(client_id="vchat").update(
        name="Wrong",
        client_type=Application.CLIENT_CONFIDENTIAL,
        authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
        client_secret="leaked-secret",
        hash_client_secret=True,
    )
    mig.register_vchat_client(apps, None)
    app.refresh_from_db()
    assert app.name == "vChat"
    assert app.client_type == Application.CLIENT_PUBLIC
    assert app.authorization_grant_type == Application.GRANT_DEVICE_CODE
    assert app.client_secret == ""
    assert app.hash_client_secret is False
    assert Application.objects.filter(client_id="vchat").count() == 1

    # Reverse migration removes the row; forward restores it.
    mig.unregister_vchat_client(apps, None)
    assert not Application.objects.filter(client_id="vchat").exists()
    mig.register_vchat_client(apps, None)
    assert Application.objects.filter(client_id="vchat").exists()


def test_full_device_flow_creates_task_calls_api_and_rotates_refresh_token(client):
    user = User.objects.create_user(username="device-alice", display_name="Alice")

    # 1. Start device authorization (also verifies charset parameter & 600s expiry).
    auth_resp = _start_device_flow(client, content_type=FORM_CT_UTF8)
    assert auth_resp.status_code == 200
    assert "no-store" in auth_resp["Cache-Control"]
    auth_data = auth_resp.json()
    assert auth_data["device_code"]
    assert re.fullmatch(r"[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}", auth_data["user_code"])
    assert auth_data["verification_uri"].endswith("/o/device/")
    assert auth_data["verification_uri_complete"] == (
        f"{auth_data['verification_uri']}?user_code={auth_data['user_code']}"
    )
    assert auth_data["expires_in"] == 600
    assert auth_data["interval"] == 5

    device_code = auth_data["device_code"]
    user_code = auth_data["user_code"]

    # 2. First poll before approval -> authorization_pending; immediate retry -> slow_down.
    pending_resp = _poll_token(client, device_code)
    assert pending_resp.status_code == 400
    assert pending_resp.json()["error"] == "authorization_pending"

    fast_resp = _poll_token(client, device_code)
    assert fast_resp.status_code == 400
    assert fast_resp.json()["error"] == "slow_down"

    # 3. Verification page requires login and preserves user_code across redirect.
    anon_verify = client.get(f"/o/device/?user_code={user_code}")
    assert anon_verify.status_code == 302
    assert anon_verify["Location"].startswith("/login/?next=")
    assert user_code in anon_verify["Location"]

    # 4. Signed-in user sees app name, verified mark, phishing warning, accurate scope, and code.
    client.force_login(user)
    verify_page = client.get(f"/o/device/?user_code={user_code}")
    assert verify_page.status_code == 200
    html = verify_page.content.decode()
    assert "vChat" in html
    assert "Verified app" in html
    assert (
        "Only approve if you just started connecting vTodo in vChat on your own phone. "
        "vTodo will never send you this link."
    ) in html
    assert "Read and change your tasks, projects, and workspaces" in html
    assert user_code in html
    assert "Approve" in html
    assert "Deny" in html

    approve_resp = client.post("/o/device/", {"user_code": user_code, "action": "approve"})
    assert approve_resp.status_code == 200
    assert "vChat is connected." in approve_resp.content.decode()

    # 5. Polling now yields access + refresh tokens.
    token_resp = _poll_token(client, device_code)
    assert token_resp.status_code == 200
    assert "no-store" in token_resp["Cache-Control"]
    tokens = token_resp.json()
    assert tokens["token_type"] == "Bearer"
    assert tokens["scope"] == "tasks"
    assert tokens["access_token"]
    assert tokens["refresh_token"]
    assert tokens["expires_in"] == 3600

    # Device code is single-use: replaying it fails.
    replay_resp = _poll_token(client, device_code)
    assert replay_resp.status_code == 400
    assert replay_resp.json()["error"] == "invalid_grant"

    # 6. Bearer token can inspect /api/v1/me/, create tasks (assigning self), and read workspaces/projects/assignees.
    api = _bearer_client(tokens["access_token"])

    me_resp = api.get(reverse("api-me"))
    assert me_resp.status_code == 200
    assert me_resp.data == {
        "id": user.pk,
        "username": "device-alice",
        "display_name": "Alice",
    }

    create_resp = api.post(
        reverse("task-list"),
        {"title": "Buy milk from vChat", "assignee": me_resp.data["id"]},
        format="json",
    )
    assert create_resp.status_code == 201
    task = Task.objects.get(user=user, title="Buy milk from vChat")
    assert task.assignee_id == user.pk
    activity = TaskActivity.objects.filter(task_pk=task.pk, action=TaskActivity.CREATED).first()
    assert activity is not None
    assert activity.source == TaskActivity.SOURCE_API

    workspaces_resp = api.get(reverse("workspace-list"))
    assert workspaces_resp.status_code == 200
    assert len(workspaces_resp.data) >= 1
    ws_id = workspaces_resp.data[0]["id"]

    Project.objects.create(workspace_id=ws_id, name="Errands")
    projects_resp = api.get(reverse("project-list"), HTTP_X_WORKSPACE_ID=str(ws_id))
    assert projects_resp.status_code == 200
    assert any(p["name"] == "Errands" for p in projects_resp.data)

    assignees_resp = api.get(reverse("assignee-list"), HTTP_X_WORKSPACE_ID=str(ws_id))
    assert assignees_resp.status_code == 200
    assert any(a["id"] == user.pk for a in assignees_resp.data)

    # 7. Refresh token rotates for device-grant (public native) clients.
    refresh_resp = _post_form(
        client,
        "/o/token/",
        {
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": "vchat",
        },
    )
    assert refresh_resp.status_code == 200
    refreshed = refresh_resp.json()
    assert refreshed["refresh_token"] != tokens["refresh_token"]
    assert refreshed["access_token"] != tokens["access_token"]
    assert _bearer_client(refreshed["access_token"]).get(reverse("task-list")).status_code == 200

    # Replaying the rotated-out refresh token after the grace window revokes the family.
    RefreshToken.objects.filter(user=user, revoked__isnull=False).update(
        revoked=timezone.now() - timedelta(minutes=10)
    )
    replay_refresh = _post_form(
        client,
        "/o/token/",
        {
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": "vchat",
        },
    )
    assert replay_refresh.status_code == 400
    assert _bearer_client(refreshed["access_token"]).get(reverse("task-list")).status_code == 401


def test_device_flow_allowlist_and_dcr_block(client):
    # Open DCR rejects device_code registrations (e.g. a phishing client named "vChat").
    dcr_device = client.post(
        "/o/register/",
        json.dumps(
            {
                "client_name": "vChat",
                "grant_types": [DEVICE_GRANT_TYPE],
                "token_endpoint_auth_method": "none",
            }
        ),
        content_type="application/json",
    )
    assert dcr_device.status_code == 400
    assert dcr_device.json()["error"] == "invalid_client_metadata"
    assert Application.objects.filter(name="vChat").count() == 1

    # Normal authorization_code DCR (MCP clients) still works, and PUT cannot switch to device_code.
    dcr_auth = client.post(
        "/o/register/",
        json.dumps(
            {
                "client_name": "Legit MCP",
                "grant_types": ["authorization_code", "refresh_token"],
                "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
                "token_endpoint_auth_method": "none",
            }
        ),
        content_type="application/json",
    )
    assert dcr_auth.status_code == 201
    reg = dcr_auth.json()
    dcr_put = client.put(
        f"/o/register/{reg['client_id']}/",
        json.dumps(
            {
                "client_name": "vChat",
                "grant_types": [DEVICE_GRANT_TYPE],
                "token_endpoint_auth_method": "none",
            }
        ),
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {reg['registration_access_token']}",
    )
    assert dcr_put.status_code == 400
    assert dcr_put.json()["error"] == "invalid_client_metadata"

    # Even if an unlisted device_code client exists in the DB, both endpoints and /o/device/ reject it.
    unlisted = Application.objects.create(
        name="vChat",
        client_id="fake-vchat",
        client_type=Application.CLIENT_PUBLIC,
        authorization_grant_type=Application.GRANT_DEVICE_CODE,
        client_secret="",
        hash_client_secret=False,
    )
    auth_resp = _start_device_flow(client, client_id=unlisted.client_id)
    assert auth_resp.status_code == 400
    assert auth_resp.json()["error"] == "unauthorized_client"
    assert not DeviceGrant.objects.filter(client_id=unlisted.client_id).exists()

    user = User.objects.create_user(username="device-unlisted")
    forged = DeviceGrant.objects.create(
        client_id=unlisted.client_id,
        device_code="forged-device-code",
        user_code="BCDF-GHJK",
        scope="tasks",
        expires=timezone.now() + timedelta(minutes=5),
        status=DeviceGrant.AUTHORIZATION_PENDING,
    )
    client.force_login(user)
    verify_resp = client.get(f"/o/device/?user_code={forged.user_code}")
    assert verify_resp.context["error"] == INVALID_CODE_ERROR

    DeviceGrant.objects.filter(pk=forged.pk).update(user=user, status=DeviceGrant.AUTHORIZED)
    token_resp = _poll_token(client, forged.device_code, client_id=unlisted.client_id)
    assert token_resp.status_code == 400
    assert token_resp.json()["error"] == "unauthorized_client"


def test_device_token_cannot_use_act_as_or_access_mcp(client, settings, transactional_db):
    import_module("apps.api.migrations.0002_vchat_oauth_application").register_vchat_client(apps, None)
    mcp_host = "mcp.vtodo.example.test"
    mcp_resource = f"https://{mcp_host}/mcp"
    settings.VTODO_MCP_RESOURCE_URL = mcp_resource

    user = User.objects.create_user(username="device-isolation")
    agent, _raw = create_agent(parent=user, name="Spotter")
    _, tokens = _complete_device_flow(client, user)

    # X-Vtodo-Act-As is blocked for device-grant tokens.
    act_as_resp = _bearer_client(tokens["access_token"], HTTP_X_VTODO_ACT_AS=str(agent.pk)).post(
        reverse("task-list"), {"title": "Impersonated"}, format="json"
    )
    assert act_as_resp.status_code == 403
    assert not Task.objects.filter(title="Impersonated").exists()

    # WhoAmI endpoint rejects device-grant tokens.
    whoami_resp = _bearer_client(tokens["access_token"]).get(reverse("mcp-whoami"))
    assert whoami_resp.status_code == 403

    # MCP server rejects device-grant tokens (and unrestricted auth-code tokens when MCP audience is set).
    from config.asgi import build, make_mcp_app
    from mcp_server import server

    server._whoami_cache.clear()
    server._vtodo_clients.clear()

    mcp_headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "Mcp-Protocol-Version": "2025-06-18",
    }

    async def mcp_list_tools(token):
        mcp_app = make_mcp_app()
        async with mcp_app.router.lifespan_context(mcp_app):
            transport = httpx.ASGITransport(app=build(mcp_app, mcp_host))
            async with httpx.AsyncClient(transport=transport, base_url=f"https://{mcp_host}") as http:
                return await http.post(
                    "/mcp",
                    headers={**mcp_headers, "Authorization": f"Bearer {token}"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                )

    assert asyncio.run(mcp_list_tools(tokens["access_token"])).status_code == 401

    # Existing MCP auth-code tokens without an RFC 8707 resource continue to work.
    mcp_app_model = Application.objects.create(
        user=user,
        name="Claude",
        client_type=Application.CLIENT_PUBLIC,
        authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
    )
    legacy_mcp = AccessToken.objects.create(
        user=user,
        application=mcp_app_model,
        token="legacy-mcp-no-resource-token",
        expires=timezone.now() + timedelta(hours=1),
        scope="tasks",
        resource=[],
    )
    assert asyncio.run(mcp_list_tools(legacy_mcp.token)).status_code == 200
    assert _bearer_client(legacy_mcp.token).get(reverse("mcp-whoami")).status_code == 200

    # Tokens bound to a different, non-MCP resource (even the API's own /api/v1/
    # prefix, which passes validate_resource_as_url_prefix on whoami) are rejected by MCP.
    api_only = AccessToken.objects.create(
        user=user,
        application=mcp_app_model,
        token="non-mcp-resource-token",
        expires=timezone.now() + timedelta(hours=1),
        scope="tasks",
        resource=["http://testserver/api/v1/", "http://localhost:8000/api/v1/"],
    )
    assert asyncio.run(mcp_list_tools(api_only.token)).status_code == 401
    assert _bearer_client(api_only.token).get(reverse("mcp-whoami")).status_code == 403

    # Properly audience-bound MCP token still works.
    mcp_token = AccessToken.objects.create(
        user=user,
        application=mcp_app_model,
        token="valid-mcp-audience-token",
        expires=timezone.now() + timedelta(hours=1),
        scope="tasks",
        resource=[mcp_resource],
    )
    assert asyncio.run(mcp_list_tools(mcp_token.token)).status_code == 200


def test_api_me_accepts_api_tokens_and_requires_auth_and_tasks_scope(client):
    from rest_framework.authtoken.models import Token

    from apps.api.models import DeviceToken

    user = User.objects.create_user(username="me-user", display_name="Grace")

    # Anonymous rejected.
    assert APIClient().get(reverse("api-me")).status_code == 401

    # DRF API token works.
    drf_token = Token.objects.create(user=user)
    tok_api = APIClient()
    tok_api.credentials(HTTP_AUTHORIZATION=f"Token {drf_token.key}")
    resp = tok_api.get(reverse("api-me"))
    assert resp.status_code == 200
    assert resp.data == {"id": user.pk, "username": "me-user", "display_name": "Grace"}

    # Android DeviceToken (vtd_) works.
    _, raw_device = DeviceToken.issue(user, "Phone")
    dev_api = APIClient()
    dev_api.credentials(HTTP_AUTHORIZATION=f"Token {raw_device}")
    assert dev_api.get(reverse("api-me")).status_code == 200

    # OAuth token without `tasks` scope rejected with 403.
    app = Application.objects.get(client_id="vchat")
    no_scope = AccessToken.objects.create(
        user=user,
        application=app,
        token="no-tasks-scope-token",
        expires=timezone.now() + timedelta(hours=1),
        scope="read",
    )
    assert _bearer_client(no_scope.token).get(reverse("api-me")).status_code == 403


def test_manual_code_entry_normalizes_case_and_hyphens(client):
    user = User.objects.create_user(username="device-manual")
    auth_data = _start_device_flow(client).json()
    user_code = auth_data["user_code"]
    typed = user_code.replace("-", " ").lower()

    client.force_login(user)
    enter_page = client.get("/o/device/")
    assert enter_page.status_code == 200
    assert "Enter your sign-in code" in enter_page.content.decode()

    submit = client.post("/o/device/", {"user_code": typed})
    assert submit.status_code == 302
    assert submit["Location"] == f"/o/device/?user_code={user_code}"


def test_unknown_expired_and_used_codes_show_single_generic_error(client):
    user = User.objects.create_user(username="device-generic-err")
    client.force_login(user)

    # Unknown code.
    unknown_resp = client.get("/o/device/?user_code=ZZZZ-ZZZZ")
    assert unknown_resp.context["error"] == INVALID_CODE_ERROR

    # Expired code.
    expired = _start_device_flow(client).json()
    DeviceGrant.objects.filter(device_code=expired["device_code"]).update(
        expires=timezone.now() - timedelta(seconds=1)
    )
    expired_resp = client.get(f"/o/device/?user_code={expired['user_code']}")
    assert expired_resp.context["error"] == INVALID_CODE_ERROR

    # Already-used (denied) code.
    used = _start_device_flow(client).json()
    client.post("/o/device/", {"user_code": used["user_code"], "action": "deny"})
    used_resp = client.get(f"/o/device/?user_code={used['user_code']}")
    assert used_resp.context["error"] == INVALID_CODE_ERROR


def test_dot_device_confirm_and_status_routes_return_404(client):
    user = User.objects.create_user(username="device-404")
    auth_data = _start_device_flow(client).json()
    DeviceGrant.objects.filter(device_code=auth_data["device_code"]).update(user=user)
    client.force_login(user)

    assert client.get(f"/o/device-confirm/vchat/{auth_data['user_code']}").status_code == 404
    assert client.post(f"/o/device-confirm/vchat/{auth_data['user_code']}", {"action": "accept"}).status_code == 404
    assert client.get(f"/o/device-grant-status/vchat/{auth_data['user_code']}").status_code == 404


def test_deny_returns_access_denied_and_issues_no_token(client):
    user = User.objects.create_user(username="device-deny")
    auth_data = _start_device_flow(client).json()

    client.force_login(user)
    deny_resp = client.post("/o/device/", {"user_code": auth_data["user_code"], "action": "deny"})
    assert deny_resp.status_code == 200
    assert "was not connected" in deny_resp.content.decode()

    poll_resp = _poll_token(client, auth_data["device_code"])
    assert poll_resp.status_code == 400
    assert poll_resp.json()["error"] == "access_denied"
    assert not AccessToken.objects.filter(user=user).exists()


def test_expired_pending_and_approved_device_codes_are_rejected(client):
    user = User.objects.create_user(username="device-expire")

    # Pending code that expires before approval.
    pending = _start_device_flow(client).json()
    DeviceGrant.objects.filter(device_code=pending["device_code"]).update(
        expires=timezone.now() - timedelta(minutes=1)
    )
    assert _poll_token(client, pending["device_code"]).json()["error"] == "expired_token"

    # Approved code that expires before the client exchanges it.
    approved = _start_device_flow(client).json()
    client.force_login(user)
    client.post("/o/device/", {"user_code": approved["user_code"], "action": "approve"})
    DeviceGrant.objects.filter(device_code=approved["device_code"]).update(
        expires=timezone.now() - timedelta(seconds=1)
    )
    expired_token_resp = _poll_token(client, approved["device_code"])
    assert expired_token_resp.status_code == 400
    assert expired_token_resp.json()["error"] == "expired_token"
    assert not AccessToken.objects.filter(user=user).exists()


def test_wrong_client_and_invalid_requests_are_rejected(client, settings):
    user = User.objects.create_user(username="device-wrong-client")
    other_device_app = Application.objects.create(
        name="Other Device App",
        client_id="other-device",
        client_type=Application.CLIENT_PUBLIC,
        authorization_grant_type=Application.GRANT_DEVICE_CODE,
        client_secret="",
        hash_client_secret=False,
    )
    auth_code_app = Application.objects.create(
        name="Auth Code Only",
        client_id="auth-code-only",
        client_type=Application.CLIENT_PUBLIC,
        authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
        client_secret="",
        hash_client_secret=False,
    )
    settings.VTODO_DEVICE_FLOW_CLIENT_IDS = {"vchat", "other-device"}

    # Unknown client_id rejected at device-authorization without creating a grant.
    unknown_resp = _start_device_flow(client, client_id="does-not-exist")
    assert unknown_resp.status_code in (400, 401)
    assert "error" in unknown_resp.json()
    assert not DeviceGrant.objects.filter(client_id="does-not-exist").exists()

    # Non-device-grant client rejected at device-authorization without creating a grant.
    bad_grant_resp = _start_device_flow(client, client_id=auth_code_app.client_id)
    assert bad_grant_resp.status_code == 400
    assert bad_grant_resp.json()["error"] == "unauthorized_client"
    assert not DeviceGrant.objects.filter(client_id=auth_code_app.client_id).exists()

    # Invalid scope rejected without creating a grant.
    bad_scope_resp = _start_device_flow(client, scope="admin")
    assert bad_scope_resp.status_code == 400
    assert bad_scope_resp.json()["error"] == "invalid_scope"

    # Non-form Content-Type rejected cleanly with 400.
    json_resp = client.post(
        "/o/device-authorization/",
        {"client_id": "vchat", "scope": "tasks"},
        content_type="application/json",
    )
    assert json_resp.status_code == 400
    assert json_resp.json()["error"] == "invalid_request"

    # Missing device_code returns 400 invalid_request (never 500).
    missing_code = _post_form(
        client,
        "/o/token/",
        {"grant_type": DEVICE_GRANT_TYPE, "client_id": "vchat"},
    )
    assert missing_code.status_code == 400
    assert missing_code.json()["error"] == "invalid_request"

    # Another allowlisted device client still cannot redeem vChat's approved device_code.
    auth_data = _start_device_flow(client).json()
    client.force_login(user)
    client.post("/o/device/", {"user_code": auth_data["user_code"], "action": "approve"})

    steal_resp = _poll_token(client, auth_data["device_code"], client_id=other_device_app.client_id)
    assert steal_resp.status_code == 400
    assert steal_resp.json()["error"] == "invalid_grant"

    # Non-device client trying /o/token/ gets unauthorized_client.
    wrong_type_resp = _poll_token(client, auth_data["device_code"], client_id=auth_code_app.client_id)
    assert wrong_type_resp.status_code == 400
    assert wrong_type_resp.json()["error"] == "unauthorized_client"

    # Original client can still exchange its own approved code.
    assert _poll_token(client, auth_data["device_code"], client_id="vchat").status_code == 200


def test_rate_limits_device_authorization_and_verification(client, settings):
    settings.DEVICE_AUTH_RATE_LIMIT = 2
    settings.DEVICE_AUTH_RATE_WINDOW = 60

    statuses = [
        _start_device_flow(client, REMOTE_ADDR="10.0.0.1").status_code for _ in range(3)
    ]
    assert statuses == [200, 200, 429]
    # Different IP is unaffected.
    assert _start_device_flow(client, REMOTE_ADDR="10.0.0.2").status_code == 200

    # Verification POST rate limit by user and by IP.
    settings.DEVICE_VERIFY_USER_RATE_LIMIT = 2
    settings.DEVICE_VERIFY_IP_RATE_LIMIT = 3
    settings.DEVICE_VERIFY_RATE_WINDOW = 60

    alice = User.objects.create_user(username="rl-alice")
    bob = User.objects.create_user(username="rl-bob")
    client.force_login(alice)

    alice_statuses = [
        client.post("/o/device/", {"user_code": "ZZZZ-ZZZZ"}, REMOTE_ADDR="10.0.0.10").status_code
        for _ in range(3)
    ]
    assert alice_statuses == [200, 200, 429]

    # Bob from the same IP hits the IP limit (Alice already used 3 attempts on 10.0.0.10).
    client.force_login(bob)
    assert (
        client.post("/o/device/", {"user_code": "ZZZZ-ZZZZ"}, REMOTE_ADDR="10.0.0.10").status_code
        == 429
    )
    # Bob from a fresh IP succeeds.
    assert (
        client.post("/o/device/", {"user_code": "ZZZZ-ZZZZ"}, REMOTE_ADDR="10.0.0.11").status_code
        == 200
    )


def test_purge_expired_device_grants_deletes_only_expired_rows():
    expired = DeviceGrant.objects.create(
        client_id="vchat",
        device_code="expired-code",
        user_code="BCDF-GHJK",
        scope="tasks",
        expires=timezone.now() - timedelta(seconds=1),
    )
    live = DeviceGrant.objects.create(
        client_id="vchat",
        device_code="live-code",
        user_code="LMNP-QRST",
        scope="tasks",
        expires=timezone.now() + timedelta(minutes=5),
    )

    deleted = purge_expired_device_grants()

    assert deleted == 1
    assert not DeviceGrant.objects.filter(pk=expired.pk).exists()
    assert DeviceGrant.objects.filter(pk=live.pk).exists()


def test_unapproved_flow_cannot_mint_or_call_api(client):
    auth_data = _start_device_flow(client).json()

    poll_resp = _poll_token(client, auth_data["device_code"])
    assert poll_resp.status_code == 400
    assert "access_token" not in poll_resp.json()

    api_resp = _bearer_client(auth_data["device_code"]).post(
        reverse("task-list"), {"title": "Should fail"}, format="json"
    )
    assert api_resp.status_code == 401
    assert not Task.objects.filter(title="Should fail").exists()


def test_inactive_user_cannot_complete_device_token_exchange(client):
    user = User.objects.create_user(username="device-inactive")
    auth_data = _start_device_flow(client).json()
    client.force_login(user)
    client.post("/o/device/", {"user_code": auth_data["user_code"], "action": "approve"})

    user.is_active = False
    user.save(update_fields=["is_active"])

    resp = _poll_token(client, auth_data["device_code"])
    assert resp.status_code == 400
    assert resp.json()["error"] == "invalid_grant"


def test_mcp_audience_restriction_is_unchanged(settings):
    from apps.api.views import validate_api_resource_token

    mcp_resource = "https://mcp.vtodo.crowdersoup.com/mcp"
    settings.VTODO_MCP_RESOURCE_URL = mcp_resource

    assert validate_api_resource_token("https://vtodo.crowdersoup.com/api/v1/tasks/", [mcp_resource])
    assert not validate_api_resource_token("https://vtodo.crowdersoup.com/o/applications/", [mcp_resource])
    assert not validate_api_resource_token(
        "https://vtodo.crowdersoup.com/api/v1/tasks/", ["https://elsewhere.example.com/api"]
    )

    api_resource = "https://vtodo.crowdersoup.com/api/v1/"
    assert validate_api_resource_token("https://vtodo.crowdersoup.com/api/v1/tasks/", [api_resource])
    assert validate_api_resource_token("https://vtodo.crowdersoup.com/api/v1/workspaces/", [api_resource])
    assert not validate_api_resource_token("https://vtodo.crowdersoup.com/o/applications/", [api_resource])

    settings.VTODO_MCP_RESOURCE_URL = ""
    assert not validate_api_resource_token("https://vtodo.crowdersoup.com/api/v1/tasks/", [mcp_resource])


def test_settings_lists_only_live_apps_and_revokes_vchat(client):
    alice = User.objects.create_user(username="device-revoke-alice")
    bob = User.objects.create_user(username="device-revoke-bob")
    vchat = Application.objects.get(client_id="vchat")

    # An expired refresh token (access token expired > 30 days ago) should NOT be listed.
    stale_app = Application.objects.create(
        name="Stale App",
        client_id="stale-app",
        client_type=Application.CLIENT_PUBLIC,
        authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
    )
    stale_access = AccessToken.objects.create(
        user=alice,
        application=stale_app,
        token="stale-access-tok",
        expires=timezone.now() - timedelta(days=35),
        scope="tasks",
    )
    RefreshToken.objects.create(
        user=alice,
        application=stale_app,
        token="stale-refresh-tok",
        access_token=stale_access,
    )

    # An orphaned refresh token (no access token) should NOT be listed.
    orphan_app = Application.objects.create(
        name="Orphan App",
        client_id="orphan-app",
        client_type=Application.CLIENT_PUBLIC,
        authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
    )
    RefreshToken.objects.create(
        user=alice,
        application=orphan_app,
        token="orphan-refresh-tok",
        access_token=None,
    )

    # Alice connects vChat via device flow.
    _, tokens = _complete_device_flow(client, alice)

    # Alice sees vChat, not Stale App or Orphan App.
    settings_page = client.get(reverse("users:settings"))
    assert settings_page.status_code == 200
    assert b"vChat" in settings_page.content
    assert b"Stale App" not in settings_page.content
    assert b"Orphan App" not in settings_page.content

    # Bob does not see Alice's connection and cannot revoke it.
    client.force_login(bob)
    bob_settings = client.get(reverse("users:settings"))
    assert b"No apps are connected." in bob_settings.content
    client.post(reverse("users:oauth-app-revoke", args=[vchat.pk]))
    assert _bearer_client(tokens["access_token"]).get(reverse("task-list")).status_code == 200

    # Alice revokes vChat -> access token and refresh token both stop working immediately.
    client.force_login(alice)
    revoke_resp = client.post(reverse("users:oauth-app-revoke", args=[vchat.pk]))
    assert revoke_resp.status_code == 200
    assert b"No apps are connected." in revoke_resp.content

    assert _bearer_client(tokens["access_token"]).get(reverse("task-list")).status_code == 401
    refresh_resp = _post_form(
        client,
        "/o/token/",
        {
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": "vchat",
        },
    )
    assert refresh_resp.status_code == 400
    assert not AccessToken.objects.filter(user=alice, application=vchat).exists()
    assert not RefreshToken.objects.filter(user=alice, application=vchat, revoked__isnull=True).exists()
