import re

import pytest
from django.core import mail, signing
from django.core.cache import cache
from django.urls import reverse

from apps.accounts.linking import account_for_verified_email
from apps.siteadmin.models import SiteInvite, SiteSettings
from apps.users.models import User
from apps.waitlist import services
from apps.waitlist.models import WaitlistEntry

pytestmark = pytest.mark.django_db

JOIN = "/waitlist/"


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    cache.clear()


def _link():
    return re.search(r"https?://[^/\s]+(/waitlist/confirm/\S+)", mail.outbox[-1].body).group(1)


def test_landing_is_the_front_page_until_you_sign_in(client):
    response = client.get("/")
    assert response.status_code == 200
    assert 'action="/waitlist/#waitlist"' in response.content.decode()

    client.force_login(User.objects.create_user())
    assert client.get("/")["Location"] == "/home/"


def test_joining_counts_only_after_the_link_is_opened(client):
    response = client.post(JOIN, {"email": " Ada@Example.com "})
    assert "Check your email" in response.content.decode()
    assert mail.outbox[0].to == ["ada@example.com"]
    assert not WaitlistEntry.objects.exists()

    for _ in range(2):  # opening it twice is fine
        response = client.get(_link())
        assert "on the list" in response.content.decode()
    assert WaitlistEntry.objects.get().email == "ada@example.com"


def test_the_link_uses_our_own_address_not_the_requests_host(client, settings):
    settings.VTODO_PUBLIC_URL = "https://vtodo.example.test"
    settings.ALLOWED_HOSTS = ["*"]
    client.post(JOIN, {"email": "ada@example.com"}, headers={"host": "evil.example"})
    assert "https://vtodo.example.test/waitlist/confirm/" in mail.outbox[0].body
    assert "evil" not in mail.outbox[0].body


@pytest.mark.parametrize("email", ["", "nope", "a@b.com\nBcc: x@y.com", "a" * 250 + "@example.com"])
def test_a_bad_address_is_refused_and_kept_in_the_form(client, email):
    response = client.post(JOIN, {"email": email})
    assert response.status_code == 400
    assert "Enter a valid email address." in response.content.decode()
    assert not mail.outbox


def test_a_changed_or_expired_link_adds_nobody(client, monkeypatch):
    client.post(JOIN, {"email": "ada@example.com"})
    link = _link()
    assert client.get(link[:-3] + "xx/").status_code == 400

    # Signed for something else entirely.
    other = signing.dumps("ada@example.com", salt="other")
    assert client.get(reverse("waitlist:confirm", args=[other])).status_code == 400

    monkeypatch.setattr(services, "CONFIRM_SECONDS", -1)
    response = client.get(link)
    assert response.status_code == 400
    assert "expired" in response.content.decode()
    assert not WaitlistEntry.objects.exists()


def test_the_page_never_says_who_is_already_here(client):
    WaitlistEntry.objects.create(email="waiting@example.com")
    User.objects.create_user().email_identities.create(email="member@example.com", verified=True)

    pages = [client.post(JOIN, {"email": f"{who}@example.com"}).content for who in ("new", "waiting", "member")]
    assert pages[0] == pages[1] == pages[2]
    assert [m.subject for m in mail.outbox] == [
        "Confirm your spot on the vTodo waitlist",
        "You're already on the vTodo waitlist",
        "You already have a vTodo account",
    ]


def test_bots_that_fill_the_hidden_field_get_nothing(client):
    response = client.post(JOIN, {"email": "ada@example.com", "company": "Spam Inc"})
    assert response.status_code == 200
    assert not mail.outbox


def test_one_address_cant_be_flooded(client):
    for _ in range(services.EMAIL_LIMIT):
        assert client.post(JOIN, {"email": "ada@example.com"}).status_code == 200
    response = client.post(JOIN, {"email": "ada@example.com"})
    assert response.status_code == 400
    assert len(mail.outbox) == services.EMAIL_LIMIT


def test_one_caller_cant_mail_everyone(client):
    for n in range(services.IP_LIMIT + 1):
        response = client.post(JOIN, {"email": f"p{n}@example.com"})
    assert response.status_code == 400
    assert len(mail.outbox) == services.IP_LIMIT


def test_a_mail_failure_says_so(client, monkeypatch):
    def fail(**kwargs):
        raise OSError("no mail server")

    monkeypatch.setattr(services, "send_mail", fail)
    response = client.post(JOIN, {"email": "ada@example.com"})
    assert response.status_code == 400
    assert "send the confirmation email" in response.content.decode()


def test_waitlist_to_account(client):
    """The whole way: confirm, get refused, get invited, sign in, leave the list."""
    from apps.accounts.linking import SignupNotAllowed

    SiteSettings.objects.create(pk=1, signup_mode=SiteSettings.MODE_INVITE_ONLY)
    client.post(JOIN, {"email": "ada@example.com"})
    client.get(_link())
    with pytest.raises(SignupNotAllowed):
        account_for_verified_email("ada@example.com")

    SiteInvite.generate("ada@example.com", None)
    account_for_verified_email("ada@example.com")
    assert not services.waiting().exists()


def test_opening_the_form_address_leads_to_the_form(client):
    assert client.get(JOIN)["Location"] == "/#waitlist"
