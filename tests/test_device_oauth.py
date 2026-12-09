"""End-to-end tests for RFC 8628 Device Authorization Grant (vChat / native apps)."""

import re
from datetime import timedelta
from urllib.parse import urlencode

import pytest
from django.apps import apps
from django.urls import reverse
from django.utils import timezone
from oauth2_provider.models import AccessToken, Application, DeviceGrant, RefreshToken
from rest_framework.test import APIClient

from apps.tasks.models import Project, Task, TaskActivity
from apps.users.models import User

DEVICE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
FORM_CT = "application/x-www-form-urlencoded"
FORM_CT_UTF8 = "application/x-www-form-urlencoded; charset=utf-8"

pytestmark = pytest.mark.django_db


def _post_form(client, url, data, content_type=FORM_CT):
    return client.post(url, urlencode(data), content_type=content_type)


def _start_device_flow(client, client_id="vchat", scope="tasks", content_type=FORM_CT):
    data = {"client_id": client_id}
    if scope is not None:
        data["scope"] = scope
    return _post_form(client, "/o/device-authorization/", data, content_type=content_type)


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


def _bearer_client(access_token):
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")
    return api


def test_vchat_application_created_by_migration_and_idempotent():
    app = Application.objects.get(client_id="vchat")
    assert app.name == "vChat"
    assert app.client_type == Application.CLIENT_PUBLIC
    assert app.authorization_grant_type == Application.GRANT_DEVICE_CODE
    assert app.client_secret == ""

    # Running the migration callable again leaves the single row intact.
    from importlib import import_module

    mig = import_module("apps.api.migrations.0002_vchat_oauth_application")
    mig.register_vchat_client(apps, None)
    assert Application.objects.filter(client_id="vchat").count() == 1


def test_full_device_flow_creates_task_and_calls_api_endpoints(client):
    user = User.objects.create_user(username="device-alice", display_name="Alice")

    # 1. Start device authorization (also verifies charset parameter on Content-Type).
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
    assert auth_data["expires_in"] > 0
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

    # 4. Signed-in user sees requesting app name and user_code, then approves.
    client.force_login(user)
    verify_page = client.get(f"/o/device/?user_code={user_code}")
    assert verify_page.status_code == 200
    html = verify_page.content.decode()
    assert "vChat" in html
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

    # 6. Bearer token can create tasks and read workspaces, projects, and assignees.
    api = _bearer_client(tokens["access_token"])

    create_resp = api.post(reverse("task-list"), {"title": "Buy milk from vChat"}, format="json")
    assert create_resp.status_code == 201
    task = Task.objects.get(user=user, title="Buy milk from vChat")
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

    # 7. Refresh token grant works as expected for the device client.
    AccessToken.objects.filter(user=user).update(updated=timezone.now() - timedelta(hours=1))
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
    assert refreshed["refresh_token"] == tokens["refresh_token"]
    assert refreshed["access_token"] != tokens["access_token"]
    assert _bearer_client(refreshed["access_token"]).get(reverse("task-list")).status_code == 200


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

    # Denied code can't be reused on the verification page.
    retry_verify = client.get(f"/o/device/?user_code={auth_data['user_code']}")
    assert "already been used" in retry_verify.content.decode()


def test_expired_pending_and_approved_device_codes_are_rejected(client):
    user = User.objects.create_user(username="device-expire")

    # Pending code that expires before approval.
    pending = _start_device_flow(client).json()
    DeviceGrant.objects.filter(device_code=pending["device_code"]).update(
        expires=timezone.now() - timedelta(minutes=1)
    )
    assert _poll_token(client, pending["device_code"]).json()["error"] == "expired_token"

    client.force_login(user)
    expired_page = client.get(f"/o/device/?user_code={pending['user_code']}")
    assert "expired" in expired_page.content.decode().lower()

    # Approved code that expires before the client exchanges it.
    approved = _start_device_flow(client).json()
    client.post("/o/device/", {"user_code": approved["user_code"], "action": "approve"})
    DeviceGrant.objects.filter(device_code=approved["device_code"]).update(
        expires=timezone.now() - timedelta(seconds=1)
    )
    expired_token_resp = _poll_token(client, approved["device_code"])
    assert expired_token_resp.status_code == 400
    assert expired_token_resp.json()["error"] == "expired_token"
    assert not AccessToken.objects.filter(user=user).exists()


def test_wrong_client_and_invalid_requests_are_rejected(client):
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

    # Another device client cannot redeem vChat's approved device_code.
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


def test_unapproved_flow_cannot_mint_or_call_api(client):
    auth_data = _start_device_flow(client).json()

    # Polling without approval never yields an access_token.
    poll_resp = _poll_token(client, auth_data["device_code"])
    assert poll_resp.status_code == 400
    assert "access_token" not in poll_resp.json()

    # Presenting the raw device_code as a Bearer token fails.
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

    # MCP tokens remain accepted on /api/v1/ and rejected elsewhere.
    assert validate_api_resource_token("https://vtodo.crowdersoup.com/api/v1/tasks/", [mcp_resource])
    assert not validate_api_resource_token("https://vtodo.crowdersoup.com/o/applications/", [mcp_resource])

    # Unrelated audiences remain rejected on /api/v1/.
    assert not validate_api_resource_token(
        "https://vtodo.crowdersoup.com/api/v1/tasks/", ["https://elsewhere.example.com/api"]
    )

    # API-scoped resource tokens are accepted on /api/v1/ and rejected outside /api/v1/.
    api_resource = "https://vtodo.crowdersoup.com/api/v1/"
    assert validate_api_resource_token("https://vtodo.crowdersoup.com/api/v1/tasks/", [api_resource])
    assert validate_api_resource_token("https://vtodo.crowdersoup.com/api/v1/workspaces/", [api_resource])
    assert not validate_api_resource_token("https://vtodo.crowdersoup.com/o/applications/", [api_resource])

    # Clearing VTODO_MCP_RESOURCE_URL still rejects MCP-audience tokens.
    settings.VTODO_MCP_RESOURCE_URL = ""
    assert not validate_api_resource_token("https://vtodo.crowdersoup.com/api/v1/tasks/", [mcp_resource])


def test_settings_lists_and_revokes_connected_vchat_app(client):
    alice = User.objects.create_user(username="device-revoke-alice")
    bob = User.objects.create_user(username="device-revoke-bob")
    vchat = Application.objects.get(client_id="vchat")

    # Alice connects vChat via device flow.
    auth_data = _start_device_flow(client).json()
    client.force_login(alice)
    client.post("/o/device/", {"user_code": auth_data["user_code"], "action": "approve"})
    tokens = _poll_token(client, auth_data["device_code"]).json()

    # Alice sees vChat in Settings -> General -> Connected apps.
    settings_page = client.get(reverse("users:settings"))
    assert settings_page.status_code == 200
    assert b"vChat" in settings_page.content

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
