"""Projects: what a task is part of, inside a workspace.

A workspace is the "who" (the people who can see the work). A project is the
"what" (Chores, Cars, Christmas 2026). A task with no project sits in its
workspace's Inbox, which is where quick capture lands.
"""

from django.db import transaction
from django.db.models import Count
from django.utils.text import slugify

from apps.tasks.models import Project, Task

INBOX = "inbox"
NAME_MAX = Project._meta.get_field("name").max_length


class ProjectError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def open_projects_by_workspace(workspace_ids):
    """{workspace_id: [its projects that aren't archived, by name]}, read
    once per request: the sidebar and the calendar's scope picker both
    want every one of your workspaces' projects."""
    from apps.workspaces.access import request_memo

    ids = tuple(sorted(set(workspace_ids)))

    def load():
        found = {}
        for project in Project.objects.filter(workspace_id__in=ids, is_archived=False):
            found.setdefault(project.workspace_id, []).append(project)
        return found

    return {ws: list(projects) for ws, projects in request_memo(("open_projects", ids), load).items()}


def active_projects(workspace):
    """The workspace's projects that aren't archived, by name."""
    return list(Project.objects.filter(workspace=workspace, is_archived=False))


def _clean_name(name):
    name = " ".join((name or "").split())
    if not name:
        raise ProjectError("Give the project a name.")
    if len(name) > NAME_MAX:
        raise ProjectError(f"Keep the name under {NAME_MAX} characters.")
    return name


def _clean_color(color, default="teal"):
    color = (color or "").strip().lower()
    if not color:
        return default
    if color not in Project.COLORS:
        raise ProjectError(f"Pick one of: {', '.join(Project.COLORS)}.")
    return color


def _name_taken(workspace, name, exclude_pk=None):
    taken = Project.objects.filter(workspace=workspace, name__iexact=name, is_archived=False)
    if exclude_pk is not None:
        taken = taken.exclude(pk=exclude_pk)
    return taken.exists()


def next_color(workspace):
    """The palette color fewest of the workspace's projects use, so new
    projects come out varied without anyone choosing."""
    used = dict(
        Project.objects.filter(workspace=workspace, is_archived=False)
        .values_list("color")
        .annotate(n=Count("pk"))
    )
    return min(Project.COLORS, key=lambda c: (used.get(c, 0), Project.COLORS.index(c)))


def create_project(*, user, workspace, name, color=""):
    name = _clean_name(name)
    if _name_taken(workspace, name):
        raise ProjectError(f"There's already a project called {name}.")
    return Project.objects.create(
        workspace=workspace,
        name=name,
        color=_clean_color(color, default=next_color(workspace)),
        created_by=user if getattr(user, "pk", None) else None,
    )


def update_project(project, *, name=None, color=None, is_archived=None):
    fields = []
    if name is not None:
        name = _clean_name(name)
        if _name_taken(project.workspace, name, exclude_pk=project.pk):
            raise ProjectError(f"There's already a project called {name}.")
        project.name = name
        fields.append("name")
    if color is not None:
        project.color = _clean_color(color, default=project.color)
        fields.append("color")
    if is_archived is not None:
        if not is_archived and _name_taken(project.workspace, project.name, exclude_pk=project.pk):
            raise ProjectError(f"There's already a project called {project.name}. Rename one first.")
        project.is_archived = bool(is_archived)
        fields.append("is_archived")
    if fields:
        project.save(update_fields=fields)
    return project


def delete_project(project):
    """Delete a project. Its tasks go to the Inbox."""
    project.delete()


def project_for_task(workspace, raw):
    """The project a posted value names, for a task in `workspace`. Blank or
    "inbox" is the Inbox (None). Archived projects can't take new tasks, but
    a task already in one may keep it (pass its current project as `raw`)."""
    raw = "" if raw is None else str(raw).strip()
    if raw in ("", INBOX, "null", "None"):
        return None
    if not raw.isdigit():
        raise ProjectError("No such project.")
    project = Project.objects.filter(workspace=workspace, pk=int(raw)).first()
    if project is None:
        raise ProjectError("That project isn't in this workspace.")
    return project


def open_counts(workspaces):
    """{(workspace_id, project_id or None): open task count} for the sidebar."""
    rows = (
        Task.objects.open()
        .filter(workspace__in=workspaces)
        .values_list("workspace_id", "project_id")
        .annotate(n=Count("pk"))
    )
    return {(ws, project): n for ws, project, n in rows}


# Folding a workspace into a project ------------------------------------------


def fold_blockers(user, source, target):
    """Why `source` can't become a project in `target`, or "" if it can."""
    from apps.workspaces.access import membership_on
    from apps.workspaces.models import Workspace

    if source.pk == target.pk:
        return "Pick another workspace."
    if source.kind != Workspace.KIND_SHARED:
        return "Your personal workspace can't be turned into a project."
    membership = membership_on(user, source.pk)
    if membership is None or not membership.can_admin():
        return "Only an owner can do that."
    if source.memberships.exclude(user=user).exists():
        return "Other people are in this workspace. Remove them first, so nobody loses access to these tasks."
    target_membership = membership_on(user, target.pk)
    if target_membership is None or not target_membership.can_write():
        return "You can't add tasks to that workspace."
    return ""


def fold_targets(user, source):
    """Workspaces `source` could become a project in."""
    from apps.tasks.moving import writable_workspaces

    return [ws for ws in writable_workspaces(user) if not fold_blockers(user, source, ws)]


def fold_workspace_into_project(*, user, source, target, source_label="web"):
    """Turn a workspace into a project in another one: every task (done and
    archived too) moves over with its comments, files and history, lands in
    a new project named after the workspace, and the workspace is deleted.

    Tasks that were in one of the workspace's own projects keep that as a
    tag, since projects don't nest."""
    from apps.tasks.moving import move_to_workspace

    reason = fold_blockers(user, source, target)
    if reason:
        raise ProjectError(reason, status=403 if "owner" in reason else 400)

    with transaction.atomic():
        name = source.name
        if _name_taken(target, name):
            suffix = 2
            while _name_taken(target, f"{source.name} {suffix}"):
                suffix += 1
            name = f"{source.name} {suffix}"
        project = create_project(user=user, workspace=target, name=name[:NAME_MAX])

        tasks = list(Task.objects.filter(workspace=source).select_related("project", "assignee", "workspace"))
        for task in tasks:
            if task.project is not None:
                tag = slugify(task.project.name)
                if tag and tag not in task.tags:
                    task.tags = [*task.tags, tag]
                    task.save(update_fields=["tags"])
        move_to_workspace(user, tasks, target, source=source_label, project=project)
        source.delete()
    return project

