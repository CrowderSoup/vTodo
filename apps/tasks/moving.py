"""Moving tasks to another workspace.

Every workspace has the same statuses, so a task keeps its status, and
everything else about it comes along too: notes, tags, due date, comments,
files and its history. Three things can't: its project belongs to the old
workspace (the task lands in the new one's Inbox, or in the project the
caller names), an assignee who isn't in the new workspace is cleared, and an
agent's claim is released (the agent was working in the old one).
"""

from django.db import transaction
from django.db.models import Max

from apps.tasks import activity
from apps.tasks.models import Task, TaskActivity


class MoveError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def writable_workspaces(user):
    """The workspaces `user` can move tasks into, by name."""
    from apps.workspaces.access import memberships_for

    return sorted(
        (m.workspace for m in memberships_for(user) if m.can_write()),
        key=lambda w: (w.kind != "personal", w.name.lower()),
    )


def target_workspace(user, workspace_id):
    """The workspace to move into, if `user` may add tasks to it."""
    from apps.workspaces.access import membership_on

    try:
        workspace_id = int(workspace_id)
    except (TypeError, ValueError):
        raise MoveError("Pick a workspace to move to.") from None
    membership = membership_on(user, workspace_id)
    if membership is None:
        raise MoveError("No such workspace.", status=404)
    if not membership.can_write():
        raise MoveError("You can't add tasks to that workspace.", status=403)
    return membership.workspace


def destination(user, raw):
    """(workspace, project) for a picked destination: "inbox:<workspace id>"
    or "project:<project id>". A bare workspace id means its Inbox."""
    from apps.tasks.models import Project

    raw = str(raw or "").strip()
    kind, _, pk = raw.partition(":")
    if not _:
        kind, pk = "inbox", raw
    if kind == "inbox":
        return target_workspace(user, pk), None
    if kind == "project" and pk.isdigit():
        project = Project.objects.filter(pk=int(pk), is_archived=False).first()
        if project is not None:
            return target_workspace(user, project.workspace_id), project
    raise MoveError("No such project.", status=404)


def file_tasks(user, tasks, target, project, *, source):
    """Put `tasks` in `project` (or the Inbox) of `target`: refiled where
    they already are, moved over from another workspace. Returns the tasks
    that changed."""
    from apps.workspaces.access import membership_on

    changed = []
    with transaction.atomic():
        elsewhere = [t for t in tasks if t.workspace_id != target.pk]
        if elsewhere:
            changed += move_to_workspace(user, elsewhere, target, source=source, project=project)
        for task in tasks:
            if task.workspace_id != target.pk or task in changed or task.project_id == getattr(project, "pk", None):
                continue
            membership = membership_on(user, task.workspace_id)
            if membership is None or not membership.can_write():
                raise MoveError("You can't change tasks in that workspace.", status=403)
            old = task.project
            task.project = project
            task.save(update_fields=["project", "updated_at"])
            activity.record(task, TaskActivity.UPDATED, actor=user, source=source, field="project",
                            old=old.name if old else "", new=project.name if project else "")
            changed.append(task)
    return changed


def move_to_workspace(user, tasks, target, *, source, project=None):
    """Move `tasks` (which `user` can change) into `target`. Returns the ones
    that moved; tasks already there are skipped. `project`, a project of
    `target`, is where they land; the default is its Inbox."""
    from apps.attachments.models import Attachment
    from apps.tasks.fields import carry_to_workspace
    from apps.tasks.services import provision_statuses
    from apps.workspaces.access import membership_on

    can_write = {}
    for task in tasks:
        if task.workspace_id not in can_write:
            membership = membership_on(user, task.workspace_id)
            can_write[task.workspace_id] = membership is not None and membership.can_write()
        if not can_write[task.workspace_id]:
            raise MoveError("You can't move tasks out of that workspace.", status=403)

    if project is not None and project.workspace_id != target.pk:
        raise MoveError("That project isn't in the workspace you're moving to.")

    moved = []
    with transaction.atomic():
        provision_statuses(user=user, workspace=target)
        next_order = (Task.objects.filter(workspace=target).aggregate(top=Max("order"))["top"] or 0) + 1
        for task in tasks:
            if task.workspace_id == target.pk:
                continue
            old = task.workspace
            task.order = next_order
            next_order += 1
            old_project = task.project
            task.project = project
            task.field_values, task.field_reasons = carry_to_workspace(task, target)
            task.workspace = target
            update = [
                "workspace", "project", "order", "claimed_by", "claim_expires_at",
                "field_values", "field_reasons", "updated_at",
            ]
            task.claimed_by = None
            task.claim_expires_at = None
            dropped_assignee = None
            if task.assignee_id and membership_on(task.assignee, target.pk) is None:
                dropped_assignee = task.assignee
                task.assignee = None
                update.append("assignee")
            task.save(update_fields=update)

            Attachment.objects.filter(task=task).update(workspace=target)
            TaskActivity.objects.filter(workspace_id=old.pk, task_pk=task.pk).follow_task_to(target)
            activity.record(task, TaskActivity.UPDATED, actor=user, source=source,
                            field="workspace", old=old.name, new=target.name)
            if old_project != project:
                activity.record(task, TaskActivity.UPDATED, actor=user, source=source, field="project",
                                old=old_project.name if old_project else "", new=project.name if project else "")
            if dropped_assignee is not None:
                activity.record(task, TaskActivity.UPDATED, actor=user, source=source, field="assignee",
                                old=dropped_assignee.display_name or dropped_assignee.username, new="")
            moved.append(task)
        if moved:
            # A task only blocks tasks in its own workspace.
            from apps.tasks.dependencies import drop_cross_workspace

            drop_cross_workspace(moved, actor=user, source=source)
    return moved
