from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from apps.workspaces.access import workspace_for

from .models import Task, TaskStatus


class InvalidStatusError(Exception):
    pass


def mine_q(user, workspace_ids):
    """Which tasks are yours (My work, and the phone's "Mine"): assigned to
    you, or unassigned and either you made it or you're the only one in its
    workspace. `workspace_ids` are the workspaces in question."""
    from django.db.models import Count, Q

    from apps.workspaces.models import Membership

    from apps.workspaces.access import request_memo

    ids = tuple(sorted(set(workspace_ids)))
    # Calendar asks twice per page (its tasks, and its count).
    solo = request_memo(
        ("solo_workspaces", ids),
        lambda: list(
            Membership.objects.filter(workspace_id__in=ids)
            .values("workspace_id")
            .annotate(people=Count("pk"))
            .filter(people=1)
            .values_list("workspace_id", flat=True)
        ),
    )
    unassigned_and_yours = Q(user=user) | Q(workspace_id__in=solo) if solo else Q(user=user)
    return Q(assignee=user) | Q(assignee__isnull=True) & unassigned_and_yours


def visible_tasks_qs(user):
    """Tasks on the workspace the user is acting in."""
    return Task.objects.filter(workspace=workspace_for(user))


def board_tasks_qs(board):
    """Tasks on this board's workspace."""
    return Task.objects.filter(workspace_id=board.workspace_id).select_related("assignee", "project").with_blockers()


def get_task_or_404(user, pk):
    # The panel shows its project and assignee: one query, not three.
    return get_object_or_404(visible_tasks_qs(user).select_related("project", "assignee").with_blockers(), pk=pk)


def known_tags_for_board(board):
    """Distinct tag vocabulary already used on a board's tasks, sorted -- the
    autocomplete source for the tag chip input on the create/edit task panels."""
    tags = set()
    for task_tags in board_tasks_qs(board).values_list("tags", flat=True):
        tags.update(task_tags or [])
    return sorted(tags)


def visible_statuses_qs(user):
    return TaskStatus.objects.filter(workspace=workspace_for(user))


NEW_TASK_STATUS = "todo"


def default_status_slug(user):
    """Status for a new task created without one: To Do, in every
    workspace. (Adding from a board lane uses that lane's status.)"""
    return NEW_TASK_STATUS


def resolve_status_for_task(task):
    """The TaskStatus row matching task.status."""
    return TaskStatus.objects.filter(workspace_id=task.workspace_id, slug=task.status).first()


def move_task(user, task, new_status_slug, *, source="web"):
    """Move a task to a new status, completing or reopening it as the status
    implies (see apps/tasks/lifecycle.py). Completing a recurring task spawns
    its next occurrence, set on task.spawned_recurrence.
    """
    from apps.tasks import activity, lifecycle
    from apps.tasks.models import TaskActivity

    target = TaskStatus.objects.filter(workspace_id=task.workspace_id, slug=new_status_slug).first()
    if target is None:
        raise InvalidStatusError(f"{new_status_slug!r} is not a valid status for this task.")

    previous_status = task.status
    transition = lifecycle.enter_status(task, new_status_slug, to_done=target.is_done)

    # The move, the spawned recurrence and their history rows land together or
    # not at all.
    with transaction.atomic():
        task.save(update_fields=lifecycle.ENTER_STATUS_FIELDS + ["updated_at"])

        if previous_status != new_status_slug:
            activity.record(
                task, TaskActivity.MOVED, actor=user, source=source,
                field="status", old=previous_status, new=new_status_slug,
            )

        task.spawned_recurrence = None
        if transition is lifecycle.Transition.COMPLETE:
            try:
                completed_on = timezone.localtime(
                    task.completed_at,
                    ZoneInfo(getattr(user, "timezone", "") or "UTC"),
                ).date()
            except (ZoneInfoNotFoundError, ValueError):
                completed_on = timezone.localdate(task.completed_at)
            task.spawned_recurrence = task.spawn_recurrence(
                completion_date=completed_on
            )
            if task.spawned_recurrence is not None:
                activity.record_created(
                    task.spawned_recurrence, actor=None, source=TaskActivity.SOURCE_SYSTEM
                )

    return task


def reschedule_task(user, task, new_due_date, *, source="web"):
    """Move a task to a new due_date, or clear it. Clears due_time too when the
    date is cleared, since a time-of-day is meaningless without a date -- otherwise
    a later re-add of a due_date would silently resurrect a stale due_time."""
    from apps.tasks import activity

    before = activity.snapshot(task)
    task.due_date = new_due_date
    if new_due_date is None:
        task.due_time = None
    with transaction.atomic():
        task.save(update_fields=["due_date", "due_time", "updated_at"])
        activity.record_changes(task, before, actor=user, source=source)
    return task
