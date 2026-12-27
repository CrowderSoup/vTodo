import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from apps.siteadmin.models import SiteInvite, SiteSettings
from apps.siteadmin.services import INVITE_RATE_LIMIT
from apps.users.models import User
from apps.waitlist.models import WaitlistEntry


@pytest.fixture
def admin_client(client, db, settings):
    user = User.objects.create_user()
    user.email_identities.create(email="admin@example.com", verified=True)
    settings.ADMIN_EMAILS = ["admin@example.com"]
    client.force_login(user)
    return client, user


@pytest.fixture
def member_client(client, db, settings):
    user = User.objects.create_user()
    user.email_identities.create(email="member@example.com", verified=True)
    settings.ADMIN_EMAILS = ["admin@example.com"]
    client.force_login(user)
    return client, user


@pytest.mark.django_db
def test_dashboard_requires_login(client):
    response = client.get(reverse("siteadmin:dashboard"))
    assert response.status_code == 302


@pytest.mark.django_db
def test_dashboard_forbidden_for_non_admin(member_client):
    client, _ = member_client
    response = client.get(reverse("siteadmin:dashboard"))
    assert response.status_code == 403


@pytest.mark.django_db
def test_dashboard_loads_for_admin(admin_client):
    client, _ = admin_client
    response = client.get(reverse("siteadmin:dashboard"))
    assert response.status_code == 200


@pytest.mark.django_db
def test_signup_mode_update_persists(admin_client):
    client, _ = admin_client
    response = client.post(
        reverse("siteadmin:signup-mode-update"), {"signup_mode": SiteSettings.MODE_PRIVATE}
    )
    assert response.status_code == 302
    assert SiteSettings.load().signup_mode == SiteSettings.MODE_PRIVATE


@pytest.mark.django_db
def test_signup_mode_update_rejects_invalid_value(admin_client):
    client, _ = admin_client
    SiteSettings.objects.create(pk=1, signup_mode=SiteSettings.MODE_OPEN)
    client.post(reverse("siteadmin:signup-mode-update"), {"signup_mode": "nonsense"})
    assert SiteSettings.load().signup_mode == SiteSettings.MODE_OPEN


@pytest.mark.django_db
def test_signup_mode_update_forbidden_for_non_admin(member_client):
    client, _ = member_client
    response = client.post(
        reverse("siteadmin:signup-mode-update"), {"signup_mode": SiteSettings.MODE_PRIVATE}
    )
    assert response.status_code == 403


@pytest.mark.django_db
def test_invite_create_sends_email(admin_client):
    client, _ = admin_client
    response = client.post(reverse("siteadmin:invite-create"), {"email": "new@example.com"})
    assert response.status_code == 302
    assert len(mail.outbox) == 1
    assert SiteInvite.objects.filter(email="new@example.com").exists()


@pytest.mark.django_db
def test_invite_create_rate_limited(admin_client):
    client, _ = admin_client
    for _ in range(INVITE_RATE_LIMIT):
        client.post(reverse("siteadmin:invite-create"), {"email": "rate@example.com"})

    mail.outbox.clear()
    response = client.post(reverse("siteadmin:invite-create"), {"email": "rate@example.com"})
    assert response.status_code == 302
    assert len(mail.outbox) == 0


@pytest.mark.django_db
def test_a_failed_invite_email_leaves_no_invite(admin_client, monkeypatch):
    client, _ = admin_client

    def fail(**kwargs):
        raise OSError("no mail server")

    monkeypatch.setattr("apps.siteadmin.services.send_mail", fail)
    client.post(reverse("siteadmin:invite-create"), {"email": "new@example.com"})
    assert not SiteInvite.objects.exists()


@pytest.mark.django_db
def test_waitlist_shows_who_is_waiting_and_invites_them(admin_client):
    client, _ = admin_client
    WaitlistEntry.objects.create(email="ada@example.com")
    WaitlistEntry.objects.create(email="admin@example.com")  # already has an account
    dashboard = reverse("siteadmin:dashboard")

    response = client.get(dashboard)
    assert [entry.email for entry in response.context["waitlist"]] == ["ada@example.com"]
    assert "Invite ada@example.com" in response.content.decode()

    client.post(reverse("siteadmin:invite-create"), {"email": "ada@example.com"})
    assert mail.outbox[0].to == ["ada@example.com"]
    entry = client.get(dashboard).context["waitlist"][0]
    assert entry.invite_pending

    SiteInvite.objects.update(expires_at=timezone.now())
    response = client.get(dashboard)
    assert not response.context["waitlist"][0].invite_pending
    assert "Invite ada@example.com again" in response.content.decode()
