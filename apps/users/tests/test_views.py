import pytest
from allauth.socialaccount.models import SocialAccount
from django.urls import reverse

from apps.users.models import User


@pytest.fixture
def logged_in_client(client, db):
    user = User.objects.create_user()
    client.force_login(user)
    return client, user


@pytest.mark.django_db
def test_settings_post_cannot_set_avatar_url_manually(logged_in_client):
    client, user = logged_in_client

    client.post(
        reverse("users:settings"),
        {
            "display_name": "",
            "avatar_url": "https://evil.example.com/not-my-avatar.jpg",
        },
    )

    user.refresh_from_db()
    assert user.avatar_url == ""


@pytest.mark.django_db
def test_settings_post_bad_timezone_changes_nothing(logged_in_client):
    client, user = logged_in_client
    user.display_name = "Ada"
    user.timezone = "UTC"
    user.save(update_fields=["display_name", "timezone"])

    response = client.post(
        reverse("users:settings"),
        {"display_name": "Grace", "timezone": "Not/AZone"},
        follow=True,
    )

    user.refresh_from_db()
    assert response.status_code == 200
    assert user.display_name == "Ada"
    assert user.timezone == "UTC"
    assert any("recognized timezone" in message.message for message in response.context["messages"])


@pytest.mark.django_db
def test_settings_calendar_shows_connect_link_when_disconnected(logged_in_client):
    client, _ = logged_in_client
    response = client.get(reverse("users:settings-calendar"))
    content = response.content.decode()

    assert response.status_code == 200
    assert "Connect Google Calendar" in content


@pytest.mark.django_db
def test_settings_calendar_shows_status_when_connected(logged_in_client):
    from apps.integrations.models import GoogleCalendarConnection

    client, user = logged_in_client
    GoogleCalendarConnection.objects.create(user=user, calendar_id="cal-abc", refresh_token_encrypted="x")

    response = client.get(reverse("users:settings-calendar"))
    content = response.content.decode()

    assert response.status_code == 200
    assert "Disconnect" in content
    assert "Connect Google Calendar" not in content


@pytest.mark.django_db
def test_settings_lists_connected_accounts_and_hides_oidc_when_unconfigured(logged_in_client, settings):
    client, user = logged_in_client
    settings.OIDC_ENABLED = False
    SocialAccount.objects.create(user=user, provider="google", uid="google-sub")

    response = client.get(reverse("users:settings"))
    content = response.content.decode()

    assert response.status_code == 200
    assert "Connected accounts" in content
    assert "Google" in content
    assert "Connect SSO" not in content


@pytest.mark.django_db
def test_settings_offers_connect_oidc_when_configured(logged_in_client, settings):
    client, user = logged_in_client
    settings.OIDC_ENABLED = True
    settings.OIDC_NAME = "Pocket ID"
    SocialAccount.objects.create(user=user, provider="google", uid="google-sub")

    response = client.get(reverse("users:settings"))
    content = response.content.decode()

    assert response.status_code == 200
    assert "Connect Pocket ID" in content
    assert "process=connect" in content
    assert '<form method="post" action=' in content


@pytest.mark.django_db
def test_settings_hides_connect_when_oidc_is_already_linked(logged_in_client, settings):
    # A deploy that set OIDC_PROVIDER_ID keeps matching the links it already has.
    client, user = logged_in_client
    settings.OIDC_ENABLED = True
    settings.OIDC_PROVIDER_ID = "pocket-id"
    settings.OIDC_NAME = "Pocket ID"
    SocialAccount.objects.create(user=user, provider="pocket-id", uid="pocket-sub")

    response = client.get(reverse("users:settings"))
    content = response.content.decode()

    assert response.status_code == 200
    assert "Pocket ID" in content
    assert "Connected" in content
    assert "Connect Pocket ID" not in content


@pytest.mark.django_db
def test_settings_workspace_has_inline_picker_and_api_token_uses_htmx(logged_in_client):
    client, _ = logged_in_client

    workspace_page = client.get(reverse("users:settings-board")).content.decode()
    assert 'name="workspace"' in workspace_page
    assert reverse("workspaces:switch") in workspace_page

    token_html = client.get(reverse("users:api-token")).content.decode()
    assert f'hx-post="{reverse("users:api-token-regenerate")}"' in token_html
    assert 'hx-target="#api-token-section"' in token_html
    assert "data-copy=" in token_html


@pytest.mark.django_db
def test_settings_includes_shared_confirm_modal(logged_in_client):
    client, _ = logged_in_client
    response = client.get(reverse("users:settings"))
    content = response.content.decode()

    assert response.status_code == 200
    assert 'id="confirm-modal"' in content
    assert 'id="confirm-modal-cancel"' in content


# ---------------------------------------------------------------------------
# Column/status creation
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_status_color_update_sets_color(logged_in_client):
    from apps.tasks.models import TaskStatus

    client, user = logged_in_client
    status = TaskStatus.objects.get(user=user, slug="todo")

    response = client.post(reverse("users:status-color-update", args=[status.pk]), {"color": "#ff0000"})

    assert response.status_code == 200
    status.refresh_from_db()
    assert status.color == "#ff0000"


@pytest.mark.django_db
def test_status_color_update_clears_color(logged_in_client):
    from apps.tasks.models import TaskStatus

    client, user = logged_in_client
    status = TaskStatus.objects.get(user=user, slug="todo")
    status.color = "#ff0000"
    status.save(update_fields=["color"])

    response = client.post(reverse("users:status-color-update", args=[status.pk]), {"color": ""})

    assert response.status_code == 200
    status.refresh_from_db()
    assert status.color == ""


@pytest.mark.django_db
def test_status_color_update_rejects_invalid_hex(logged_in_client):
    from apps.tasks.models import TaskStatus

    client, user = logged_in_client
    status = TaskStatus.objects.get(user=user, slug="todo")

    response = client.post(reverse("users:status-color-update", args=[status.pk]), {"color": "not-a-color"})

    assert response.status_code == 422
    status.refresh_from_db()
    assert status.color == ""


@pytest.mark.django_db
def test_status_color_update_rejects_another_users_status(logged_in_client):
    from apps.tasks.models import TaskStatus

    client, user = logged_in_client
    other = User.objects.create_user()
    other_status = TaskStatus.objects.get(user=other, slug="todo")

    response = client.post(reverse("users:status-color-update", args=[other_status.pk]), {"color": "#ff0000"})

    assert response.status_code == 404
    other_status.refresh_from_db()
    assert other_status.color == ""


@pytest.mark.django_db
def test_vtodo_opens_to_my_work(logged_in_client):
    client, _ = logged_in_client

    response = client.get(reverse("home"))

    assert response.status_code == 302
    assert response["Location"] == reverse("my_work:home")


@pytest.mark.django_db
def test_settings_has_no_open_to_choice(logged_in_client):
    client, _ = logged_in_client
    html = client.get(reverse("users:settings")).content.decode()
    assert 'name="default_view"' not in html


@pytest.mark.django_db
def test_logo_goes_home(logged_in_client):
    client, _ = logged_in_client
    html = client.get(reverse("boards:board")).content.decode()
    assert f'<a class="brand" href="{reverse("home")}">' in html


def test_home_needs_sign_in(client):
    response = client.get(reverse("home"))
    assert response.status_code == 302
    assert response["Location"].startswith(reverse("accounts:login"))
