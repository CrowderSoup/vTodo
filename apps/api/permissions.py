from django.conf import settings
from oauth2_provider.models import get_access_token_model
from rest_framework.permissions import SAFE_METHODS, BasePermission

AccessToken = get_access_token_model()

TASKS_SCOPE = "tasks"


def is_valid_mcp_token(access_token) -> bool:
    """Whether an OAuth access token may authenticate to the MCP server.

    Device-grant tokens (native apps such as vChat) are never accepted on MCP.
    Existing authorization-code MCP tokens with no RFC 8707 resource indicator
    continue to work so pre-existing connectors don't break; tokens that carry
    a resource must include VTODO_MCP_RESOURCE_URL (rejecting tokens scoped to
    another resource such as /api/v1/ or a third-party URL).
    """
    if access_token is None:
        return False
    app = getattr(access_token, "application", None)
    if app is not None and app.authorization_grant_type == app.GRANT_DEVICE_CODE:
        return False
    audiences = access_token.resource or []
    if audiences:
        mcp_resource = settings.VTODO_MCP_RESOURCE_URL
        if not mcp_resource or mcp_resource not in audiences:
            return False
    return True


class OAuthTokenForMcp(BasePermission):
    """Restrict MCP-only OAuth endpoints (e.g. WhoAmIView) to valid MCP tokens."""

    def has_permission(self, request, view):
        if isinstance(request.auth, AccessToken):
            return is_valid_mcp_token(request.auth)
        return False


class OAuthTokenHasTasksScope(BasePermission):
    """Requests authenticated by an OAuth access token need the `tasks` scope.

    DRF-token and session requests pass through here; IsAuthenticated still
    covers them. OAuth tokens reach the API when mcp_server forwards a remote
    MCP client's token (see validate_api_resource_token in views.py).
    """

    def has_permission(self, request, view):
        if isinstance(request.auth, AccessToken):
            return request.auth.is_valid([TASKS_SCOPE])
        return True


class WorkspaceRolePermission(BasePermission):
    """Viewers can read a workspace. Members can change its tasks. Owners can
    change its statuses. The workspace is the session one, or X-Workspace-Id."""

    message = "You can't change this workspace."

    def has_permission(self, request, view):
        from apps.workspaces.access import bind_request_workspace

        bind_request_workspace(request)
        if request.method in SAFE_METHODS:
            return True
        membership = getattr(request, "workspace_membership", None)
        if membership is None:
            return False
        if getattr(view, "workspace_admin", False):
            return membership.can_admin()
        return membership.can_write()
