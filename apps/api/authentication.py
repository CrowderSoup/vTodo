from datetime import timedelta

from django.utils import timezone
from oauth2_provider.contrib.rest_framework import OAuth2Authentication
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import AuthenticationFailed, ParseError, PermissionDenied

from .models import DEVICE_TOKEN_PREFIX, DeviceToken, hash_device_token

# last_used_at is shown on Settings to help pick a lost phone out of the
# list. Hour precision is plenty and saves a write on every request.
LAST_USED_RESOLUTION = timedelta(hours=1)


# A person's own credential, acting as one of their agents. The value is the
# agent's user id. Claude's MCP connector signs in once as the person, and
# several Claude sessions ("workers") share it; with this header each one's
# changes are made, and recorded, as its own agent. Only token and OAuth
# requests honour it: a browser session never acts as an agent.
ACT_AS_HEADER = "X-Vtodo-Act-As"


def act_as(request, user):
    """The user a request runs as: one of `user`'s agents when the request
    names it in X-Vtodo-Act-As, else `user`. The agent then gets exactly what
    it would with its own token: its parent's workspaces, never as owner."""
    raw = request.headers.get(ACT_AS_HEADER, "").strip()
    if not raw:
        return user
    if not raw.isdigit():
        raise ParseError(f"{ACT_AS_HEADER} must be an agent's id.")
    if getattr(user, "is_agent", False):
        raise PermissionDenied("An agent can't act as another agent.")

    from apps.users.agents import agents_of

    agent = agents_of(user).filter(pk=int(raw), is_active=True).first()
    if agent is None:
        raise PermissionDenied(f"You have no agent with id {raw}.")
    return agent


class ActAsMixin:
    """Applies X-Vtodo-Act-As after the wrapped scheme authenticates."""

    def authenticate(self, request):
        result = super().authenticate(request)
        if result is None:
            return None
        user, auth = result
        return act_as(request, user), auth


class OAuth2ActAsAuthentication(ActAsMixin, OAuth2Authentication):
    """OAuth2 bearer tokens (remote MCP clients and device-flow native apps).

    Device-grant tokens cannot use X-Vtodo-Act-As: they act only as the user
    who approved the device.
    """

    def authenticate(self, request):
        result = OAuth2Authentication.authenticate(self, request)
        if result is None:
            return None
        user, auth = result
        app = getattr(auth, "application", None)
        if app is not None and app.authorization_grant_type == app.GRANT_DEVICE_CODE:
            if request.headers.get(ACT_AS_HEADER, "").strip():
                raise PermissionDenied("Device-authorized apps can't act as an agent.")
            return user, auth
        return act_as(request, user), auth


class ApiTokenAuthentication(ActAsMixin, TokenAuthentication):
    """`Authorization: Token <key>` for both kinds of API token: a per-device
    token (vtd_ prefix, from the Android app's Google sign-in) or the
    account's Settings → API token."""

    def authenticate_credentials(self, key):
        if not key.startswith(DEVICE_TOKEN_PREFIX):
            return super().authenticate_credentials(key)

        try:
            token = DeviceToken.objects.select_related("user").get(key_hash=hash_device_token(key))
        except DeviceToken.DoesNotExist:
            raise AuthenticationFailed("Invalid token.")
        if not token.user.is_active:
            raise AuthenticationFailed("User inactive or deleted.")

        now = timezone.now()
        if token.last_used_at is None or now - token.last_used_at >= LAST_USED_RESOLUTION:
            DeviceToken.objects.filter(pk=token.pk).update(last_used_at=now)
            token.last_used_at = now
        return token.user, token
