from apps.workspaces.access import bind_request_workspace
from apps.workspaces.models import Membership, Workspace

WORKSPACE_PAGES = {"list", "boards", "calendar"}


def workspace_nav(request):
    user = getattr(request, "user", None)
    if not getattr(user, "is_authenticated", False):
        return {}
    bind_request_workspace(request)
    workspace = getattr(request, "active_workspace", None)
    membership = getattr(request, "workspace_membership", None)
    if workspace is None or membership is None:
        return {}
    found = []

    def places():
        if not found:
            found.append(_writable(user))
        return found[0]

    return {
        "active_workspace": workspace,
        "workspace_membership": membership,
        "workspaces": Workspace.objects.filter(memberships__user=user).order_by("kind", "name"),
        "can_write_workspace": membership.can_write(),
        "can_admin_workspace": membership.can_admin(),
        "workspace_role_choices": Membership.ROLE_CHOICES,
        # Where tasks can be moved to. Callables, so pages that don't offer a
        # move don't pay for the query (and those that do pay once).
        "writable_workspaces": places,
        "can_move_tasks": lambda: len(places()) > 1,
        # List, Board or Calendar: a page of the active workspace, so the
        # sidebar marks it.
        "on_workspace_page": getattr(request.resolver_match, "namespace", "") in WORKSPACE_PAGES,
    }


def _writable(user):
    from apps.tasks.moving import writable_workspaces

    return writable_workspaces(user)
