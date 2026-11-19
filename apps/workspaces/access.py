"""Which workspace a request is acting in, and what that person's role allows.

The active workspace lives in the session for the browser. API clients send
`X-Workspace-Id` instead. Anything else uses the caller's personal workspace.

An agent has no memberships of its own. It acts in its parent's workspaces,
as a member at most, and its personal workspace is its parent's.
"""

from contextvars import ContextVar

from django.core.exceptions import PermissionDenied
from django.http import Http404

from apps.workspaces.models import Membership
from apps.workspaces.services import ensure_personal_workspace

SESSION_KEY = "active_workspace_id"
_request = ContextVar("vtodo_request", default=None)


def bind_request(request):
    """Remember this request so task queries can follow its workspace."""
    return _request.set(request)


def reset_request(token):
    _request.reset(token)


_MEMO_ATTR = "_vtodo_memo"


def request_memo(key, compute):
    """compute(), once per request.

    The sidebar, the active workspace and the page itself each want the
    same memberships, board and projects, and every query is a round trip
    to the database. Outside a request (tests, Celery) this just calls
    compute(). Saving or deleting a membership, workspace, board or project
    forgets everything (forget_request_memo), so a page drawn after a change
    sees it. Keys name whose data it is: ("memberships", user.pk).
    """
    request = _request.get()
    if request is None:
        return compute()
    memo = request.__dict__.setdefault(_MEMO_ATTR, {})
    if key not in memo:
        memo[key] = compute()
    return memo[key]


def forget_request_memo(*args, **kwargs):
    """A signal receiver: drop this request's memo (request_memo)."""
    request = _request.get()
    if request is not None:
        request.__dict__.pop(_MEMO_ATTR, None)


def bind_request_workspace(request):
    """Set request.active_workspace once the user is authenticated.

    Called again after API token auth, which runs inside the view, later than
    the session middleware. Anonymous calls do nothing and stay unbound.
    """
    if getattr(request, "_workspace_bound", False):
        return
    user = getattr(request, "user", None)
    if not getattr(user, "is_authenticated", False):
        return
    workspace, membership = resolve_request_workspace(request)
    request.active_workspace = workspace
    request.workspace_membership = membership
    request._workspace_bound = True


def _as_agent(membership, agent):
    """The parent's membership, as the agent may use it: never an owner."""
    role = (
        Membership.ROLE_VIEWER
        if membership.role == Membership.ROLE_VIEWER
        else Membership.ROLE_MEMBER
    )
    return Membership(workspace=membership.workspace, user=agent, role=role)


def memberships_for(user):
    """Every workspace `user` can act in, as Membership rows. An agent's rows
    are its parent's, capped at member, and are not saved.

    A new list each call (callers sort it), of the same rows within one
    request."""
    if getattr(user, "pk", None) is None:
        return _load_memberships(user)
    return list(request_memo(("memberships", user.pk), lambda: _load_memberships(user)))


def _load_memberships(user):
    if getattr(user, "is_agent", False):
        return [
            _as_agent(m, user)
            for m in Membership.objects.filter(user_id=user.parent_id).select_related("workspace")
        ]
    return list(Membership.objects.filter(user=user).select_related("workspace"))


def membership_on(user, workspace_id):
    """What `user` may do in this workspace, or None when they are not in it.

    During a request this reads memberships_for, which the sidebar and the
    page need anyway, so it costs no query of its own."""
    if _request.get() is not None and getattr(user, "pk", None) is not None:
        try:
            workspace_id = int(workspace_id)
        except (TypeError, ValueError):
            return None
        return next((m for m in memberships_for(user) if m.workspace_id == workspace_id), None)
    if getattr(user, "is_agent", False):
        membership = (
            Membership.objects.filter(user_id=user.parent_id, workspace_id=workspace_id)
            .select_related("workspace")
            .first()
        )
        return _as_agent(membership, user) if membership is not None else None
    return (
        Membership.objects.filter(user=user, workspace_id=workspace_id)
        .select_related("workspace")
        .first()
    )


def resolve_request_workspace(request):
    user = request.user
    explicit = request.headers.get("X-Workspace-Id", "").strip()
    if explicit:
        if not explicit.isdigit():
            raise Http404("No such workspace.")
        membership = membership_on(user, int(explicit))
        if membership is None:
            raise Http404("No such workspace.")
        return membership.workspace, membership

    stored = request.session.get(SESSION_KEY)
    if stored:
        membership = membership_on(user, stored)
        if membership is not None:
            return membership.workspace, membership

    workspace = ensure_personal_workspace(user)
    membership = membership_on(user, workspace.pk)
    if request.session.session_key:
        request.session[SESSION_KEY] = workspace.pk
    return workspace, membership


def workspace_for(user):
    """The workspace `user` is acting in.

    During a request this is the active workspace when `user` is the caller.
    Everywhere else (tests, signals, the migration) it is their personal one.
    """
    request = _request.get()
    if (
        request is not None
        and getattr(user, "pk", None) is not None
        and getattr(request.user, "pk", None) == user.pk
    ):
        bind_request_workspace(request)
        workspace = getattr(request, "active_workspace", None)
        if workspace is not None:
            return workspace
    return ensure_personal_workspace(user)


def active_workspace(request):
    bind_request_workspace(request)
    return request.active_workspace


def ensure_can_write(request):
    bind_request_workspace(request)
    membership = getattr(request, "workspace_membership", None)
    if membership is None or not membership.can_write():
        raise PermissionDenied


def ensure_can_admin(request):
    bind_request_workspace(request)
    membership = getattr(request, "workspace_membership", None)
    if membership is None or not membership.can_admin():
        raise PermissionDenied


def can_delete_comment(request, comment):
    """Its author can delete a comment while they can still write. An owner
    can delete any comment in the workspace."""
    bind_request_workspace(request)
    membership = getattr(request, "workspace_membership", None)
    if membership is None or not membership.can_write():
        return False
    return membership.can_admin() or comment.author_id == request.user.pk


def require_write_on(user, workspace_id):
    membership = membership_on(user, workspace_id)
    if membership is None or not membership.can_write():
        raise PermissionDenied


def require_admin_on(user, workspace_id):
    membership = membership_on(user, workspace_id)
    if membership is None or not membership.can_admin():
        raise PermissionDenied
