"""Client secrets are hashed cheaply, and old slow hashes are replaced on the
client's next sign-in (apps/api/hashers.py, apps/api/oauth_validators.py)."""

import base64

import pytest
from django.contrib.auth.hashers import check_password, identify_hasher, make_password
from oauth2_provider.models import Application
from oauth2_provider.settings import oauth2_settings
from oauthlib.common import Request

SECRET = "a" * 64 + "B" * 64
FAST = "client_secret_pbkdf2_sha256"

pytestmark = pytest.mark.django_db


def confidential_app():
    return Application.objects.create(
        name="Claude",
        client_type=Application.CLIENT_CONFIDENTIAL,
        authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
        redirect_uris="https://claude.ai/api/mcp/auth_callback",
        client_secret=SECRET,
    )


def with_old_hash(app):
    """As if the secret was stored before the fast hasher (Django's password hasher)."""
    Application.objects.filter(pk=app.pk).update(client_secret=make_password(SECRET, hasher="pbkdf2_sha256"))


def stored(app):
    return Application.objects.get(pk=app.pk).client_secret


def basic_auth(app, secret):
    creds = base64.b64encode(f"{app.client_id}:{secret}".encode()).decode()
    return Request(
        "https://testserver/o/token/", http_method="POST", headers={"HTTP_AUTHORIZATION": f"Basic {creds}"}
    )


def body_auth(app, secret):
    request = Request("https://testserver/o/token/", http_method="POST")
    request.client_id = app.client_id
    request.client_secret = secret
    return request


def authenticate(request):
    return oauth2_settings.OAUTH2_VALIDATOR_CLASS().authenticate_client(request)


def test_new_secrets_use_the_fast_hasher():
    app = confidential_app()
    assert identify_hasher(stored(app)).algorithm == FAST
    assert check_password(SECRET, stored(app))


@pytest.mark.parametrize("auth", [basic_auth, body_auth])
def test_an_old_hash_is_replaced_when_the_client_signs_in(auth):
    app = confidential_app()
    with_old_hash(app)
    assert authenticate(auth(app, SECRET))
    assert identify_hasher(stored(app)).algorithm == FAST
    # And the client can still sign in with the same secret.
    assert authenticate(auth(app, SECRET))


def test_a_wrong_secret_changes_nothing():
    app = confidential_app()
    with_old_hash(app)
    before = stored(app)
    assert not authenticate(basic_auth(app, "wrong"))
    assert stored(app) == before


def test_a_current_hash_is_left_alone():
    app = confidential_app()
    before = stored(app)
    assert authenticate(basic_auth(app, SECRET))
    assert stored(app) == before
