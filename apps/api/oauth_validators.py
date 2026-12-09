from datetime import timedelta

from django.contrib.auth.hashers import get_hasher, identify_hasher, make_password
from django.utils import timezone
from oauth2_provider.models import (
    get_access_token_model,
    get_device_grant_model,
    get_refresh_token_model,
)
from oauth2_provider.oauth2_validators import OAuth2Validator
from oauth2_provider.settings import oauth2_settings
from oauthlib.oauth2.rfc8628.grant_types.device_code import DeviceCodeGrant

AccessToken = get_access_token_model()
RefreshToken = get_refresh_token_model()
DeviceGrant = get_device_grant_model()

DEVICE_CODE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"


class FastClientSecrets:
    """Re-hashes a client secret stored with an older, slower hasher
    (apps/api/hashers.py) once its client has signed in with it: the only
    time we have the secret itself. A validator handles one request."""

    _proven_secret = None

    def _check_secret(self, provided_secret, stored_secret):
        ok = super()._check_secret(provided_secret, stored_secret)
        if ok:
            self._proven_secret = provided_secret
        return ok

    def authenticate_client(self, request, *args, **kwargs):
        self._proven_secret = None
        ok = super().authenticate_client(request, *args, **kwargs)
        if ok and self._proven_secret is not None:
            rehash_client_secret(request.client, self._proven_secret)
        return ok


def rehash_client_secret(client, secret):
    stored = client.client_secret
    try:
        current = identify_hasher(stored)
    except ValueError:
        return  # Kept in plain text (hash_client_secret=False).
    wanted = get_hasher(oauth2_settings.CLIENT_SECRET_HASHER)
    if current.algorithm == wanted.algorithm and not current.must_update(stored):
        return
    rehashed = make_password(secret, hasher=wanted)
    # Only if no one changed it meanwhile; update() skips the field's hashing.
    type(client).objects.filter(pk=client.pk, client_secret=stored).update(client_secret=rehashed)
    client.client_secret = rehashed


class VtodoOAuth2Validator(FastClientSecrets, OAuth2Validator):
    """OAUTH2_VALIDATOR_CLASS (config/settings.py:OAUTH2_PROVIDER).

    Refresh tokens don't rotate here, so one refresh token stays valid for
    the life of the grant. Refreshing gives the grant a new access token and
    the old one stops working. If the grant was already refreshed within the
    grace period, the caller gets that same access token instead of a new one.

    Without that, two callers refreshing the same grant at about the same time
    each make a new token. The second one cancels the first, and the first
    caller's next tool call fails even though it did nothing wrong.
    """

    def validate_device_code(self, client_id, code, request, *args, **kwargs):
        """Bridge oauthlib 4.0.1+ DeviceCodeGrant validator hooks when present."""
        grant = (
            DeviceGrant.objects.select_for_update()
            .select_related("user")
            .filter(device_code=code, client_id=client_id)
            .first()
        )
        if grant is None:
            return None
        if grant.is_expired():
            return getattr(DeviceCodeGrant, "DEVICE_CODE_EXPIRED", None)
        if grant.status == grant.AUTHORIZATION_PENDING:
            return getattr(DeviceCodeGrant, "DEVICE_CODE_PENDING", None)
        if grant.status == grant.DENIED:
            return getattr(DeviceCodeGrant, "DEVICE_CODE_DENIED", None)
        if grant.status != grant.AUTHORIZED or grant.user is None or not grant.user.is_active:
            return None
        request.user = grant.user
        request.scopes = grant.scope.split()
        request._native_device_grant_id = grant.pk
        return getattr(DeviceCodeGrant, "DEVICE_CODE_AUTHORIZED", True)

    def _save_bearer_token(self, token, request, *args, **kwargs):
        if self._reuse_fresh_access_token(token, request):
            return
        result = super()._save_bearer_token(token, request, *args, **kwargs)
        # Same transaction as token creation, while NativeTokenView holds its
        # row lock: an approved device code can issue tokens only once.
        grant_id = getattr(request, "_native_device_grant_id", None)
        if grant_id is not None:
            DeviceGrant.objects.filter(pk=grant_id).delete()
        elif request.grant_type == DEVICE_CODE_GRANT_TYPE:
            device_code = getattr(request, "device_code", None)
            if device_code and getattr(request, "client", None) is not None:
                DeviceGrant.objects.filter(
                    device_code=device_code,
                    client_id=request.client.client_id,
                ).delete()
        return result

    def _reuse_fresh_access_token(self, token, request) -> bool:
        if request.grant_type != "refresh_token" or self.rotate_refresh_token(request):
            return False
        refresh = getattr(request, "refresh_token_instance", None)
        if not isinstance(refresh, RefreshToken) or refresh.access_token_id is None:
            return False

        # save_bearer_token runs this inside a transaction. The row lock makes
        # a concurrent refresh of the same grant wait here, then see this one.
        access = AccessToken.objects.select_for_update().filter(pk=refresh.access_token_id).first()
        if access is None or not access.token or access.is_expired():
            return False
        now = timezone.now()
        if access.updated < now - timedelta(seconds=oauth2_settings.REFRESH_TOKEN_GRACE_PERIOD_SECONDS):
            return False

        token["access_token"] = access.token
        token["expires_in"] = max(1, int((access.expires - now).total_seconds()))
        token["scope"] = access.scope
        return True
