from apps.workspaces.access import bind_request_workspace
from apps.workspaces.models import Membership, Workspace

WORKSPACE_PAGES = {"list", "boards"}


def workspace_nav(request):
    user = getattr(request, "user", None)
    if not getattr(user, "is_authenticated", False):
        return {}
    bind_request_workspace(request)
    workspace = getattr(request, "active_workspace", None)
    membership = getattr(request, "workspace_membership", None)
    if workspace is None or membership is None:
        return {}
    return {
        "active_workspace": workspace,
        "workspace_membership": membership,
        "workspaces": Workspace.objects.filter(memberships__user=user).order_by("kind", "name"),
        **_lazy_projects_nav(request, user, workspace),
        "can_write_workspace": membership.can_write(),
        "can_admin_workspace": membership.can_admin(),
        "workspace_role_choices": Membership.ROLE_CHOICES,
        # List or Board: a page of the active workspace, so the
        # sidebar marks it.
        "on_workspace_page": getattr(request.resolver_match, "namespace", "") in WORKSPACE_PAGES,
    }


def _lazy_projects_nav(request, user, active):
    """_projects_nav's values as callables (templates call them), so htmx
    partials that don't show the sidebar or a header don't run its queries,
    and pages that do run them once."""
    found = []

    def nav():
        if not found:
            found.append(_projects_nav(request, user, active))
        return found[0]

    keys = ("project_nav", "project_scope", "current_project", "active_projects")
    return {key: (lambda key=key: nav()[key]) for key in keys}


def _projects_nav(request, user, active):
    """The sidebar's projects: each of your workspaces (personal first) with
    its Inbox and projects and their open-task counts, plus where you are."""
    from apps.boards.filtering import board_filter_for
    from apps.boards.models import Board
    from apps.tasks.models import Project
    from apps.tasks.projects import INBOX, open_counts

    memberships = sorted(
        Membership.objects.filter(user=user).select_related("workspace"),
        key=lambda m: (m.workspace.kind != Workspace.KIND_PERSONAL, m.workspace.name.lower()),
    )
    spaces = [m.workspace for m in memberships]
    projects = {}
    for project in Project.objects.filter(workspace__in=spaces, is_archived=False):
        projects.setdefault(project.workspace_id, []).append(project)
    counts = open_counts(spaces)

    on_page = getattr(request.resolver_match, "namespace", "") in WORKSPACE_PAGES
    scope = None
    if on_page:
        board = Board.objects.filter(workspace=active).first()
        scope = board_filter_for(board, request.session).project if board else ""

    nav = []
    for membership in memberships:
        ws = membership.workspace
        here = on_page and ws.pk == active.pk
        ws_projects = projects.get(ws.pk, [])
        for project in ws_projects:
            project.open_count = counts.get((ws.pk, project.pk), 0)
            project.is_current = here and scope == str(project.pk)
        nav.append({
            "workspace": ws,
            "personal": ws.kind == Workspace.KIND_PERSONAL,
            "can_write": membership.can_write(),
            "projects": ws_projects,
            "inbox_count": counts.get((ws.pk, None), 0),
            "all_current": here and scope == "",
            "inbox_current": here and scope == INBOX,
        })

    current_project = None
    if scope and scope.isdigit():
        current_project = next(
            (p for p in projects.get(active.pk, []) if p.pk == int(scope)), None
        ) or Project.objects.filter(workspace=active, pk=int(scope)).first()
    return {
        "project_nav": nav,
        # Where List, Board and Calendar are looking: "" (the whole
        # workspace), "inbox", or a project's id; and that project.
        "project_scope": scope or "",
        "current_project": current_project,
        "active_projects": projects.get(active.pk, []),
    }


def vsuite_apps(request):
    """The app switcher by the logo: vTodo, and vJournal when it has an
    address (VJOURNAL_URL). vHub joins when there is one."""
    from django.conf import settings

    if not getattr(getattr(request, "user", None), "is_authenticated", False):
        return {}
    apps = [{"name": "vTodo", "url": "/", "current": True}]
    if settings.VJOURNAL_URL.strip("/"):
        apps.append({"name": "vJournal", "url": settings.VJOURNAL_URL, "current": False})
    return {"vsuite_apps": apps}
