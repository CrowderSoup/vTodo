"""Moving tasks to another workspace.

Every workspace has the same statuses, so a task keeps its status, and
everything else about it comes along too: notes, tags, due date, comments,
files and its history. Two things can't: an assignee who isn't in the new
workspace is cleared, and an agent's claim is released (the agent was
working in the old one).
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


def move_to_workspace(user, tasks, target, *, source):
    """Move `tasks` (which `user` can change) into `target`. Returns the ones
    that moved; tasks already there are skipped."""
    from apps.attachments.models import Attachment
    from apps.tasks.services import provision_statuses
    from apps.workspaces.access import membership_on

    can_write = {}
    for task in tasks:
        if task.workspace_id not in can_write:
            membership = membership_on(user, task.workspace_id)
            can_write[task.workspace_id] = membership is not None and membership.can_write()
        if not can_write[task.workspace_id]:
            raise MoveError("You can't move tasks out of that workspace.", status=403)

    moved = []
    with transaction.atomic():
        provision_statuses(user=user, workspace=target)
        next_order = (Task.objects.filter(workspace=target).aggregate(top=Max("order"))["top"] or 0) + 1
        for task in tasks:
            if task.workspace_id == target.pk:
                continue
            old = task.workspace
            task.workspace = target
            task.order = next_order
            next_order += 1
            update = ["workspace", "order", "claimed_by", "claim_expires_at", "updated_at"]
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
            if dropped_assignee is not None:
                activity.record(task, TaskActivity.UPDATED, actor=user, source=source, field="assignee",
                                old=dropped_assignee.display_name or dropped_assignee.username, new="")
            moved.append(task)
    return moved
