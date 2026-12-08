"""Task dependencies: one task blocks another (TaskDependency).

A task is blocked while any task blocking it is still to do: not done and
not archived. Being blocked is advisory, like a claim. It shows on the
task, its card and its row, and doesn't stop anyone moving the task.

Every link is made and removed here, so the rules hold on every path
(web, API, MCP): both tasks in one workspace, no task blocking itself, a
pair linked once, and no cycles. Each change is recorded on both tasks'
history.
"""

from django.db import transaction
from django.db.models import Q

from apps.tasks import activity
from apps.tasks.models import Task, TaskActivity, TaskDependency

BLOCKED_BY = "blocked_by"
BLOCKS = "blocks"


class DependencyError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def label(task):
    return f"#{task.pk} {task.title}"


def is_open(task):
    return not task.is_archived and task.completed_at is None


def _blocks_graph(workspace_id):
    """{blocker id: {ids it blocks}} for every link in the workspace."""
    graph = {}
    pairs = TaskDependency.objects.filter(blocker__workspace_id=workspace_id).values_list("blocker_id", "blocked_id")
    for blocker_id, blocked_id in pairs:
        graph.setdefault(blocker_id, set()).add(blocked_id)
    return graph


def would_cycle(blocker, blocked):
    """Whether `blocker` blocking `blocked` closes a loop: true when
    `blocked` already blocks `blocker`, directly or through other tasks."""
    graph = _blocks_graph(blocker.workspace_id)
    seen, stack = set(), [blocked.pk]
    while stack:
        current = stack.pop()
        if current == blocker.pk:
            return True
        if current in seen:
            continue
        seen.add(current)
        stack.extend(graph.get(current, ()))
    return False


def _lock_workspace(workspace_id):
    """Serialize link changes in a workspace, so two requests can't each
    add half of a cycle. A no-op on SQLite, which serializes writes anyway."""
    from apps.workspaces.models import Workspace

    Workspace.objects.select_for_update().filter(pk=workspace_id).first()


def add_dependency(blocker, blocked, *, actor, source):
    """Make `blocker` block `blocked`. Raises DependencyError when the link
    breaks a rule."""
    if blocker.pk == blocked.pk:
        raise DependencyError("A task can't block itself.")
    if blocker.workspace_id != blocked.workspace_id:
        raise DependencyError("Both tasks have to be in the same workspace.")
    with transaction.atomic():
        _lock_workspace(blocker.workspace_id)
        if TaskDependency.objects.filter(blocker=blocker, blocked=blocked).exists():
            raise DependencyError(f"#{blocker.pk} already blocks #{blocked.pk}.")
        if would_cycle(blocker, blocked):
            raise DependencyError(
                f"#{blocked.pk} already blocks #{blocker.pk}, directly or through other tasks, "
                "so this would make a loop."
            )
        dep = TaskDependency.objects.create(blocker=blocker, blocked=blocked, created_by=actor)
        activity.record(blocked, TaskActivity.LINKED, actor=actor, source=source, field=BLOCKED_BY, new=label(blocker))
        activity.record(blocker, TaskActivity.LINKED, actor=actor, source=source, field=BLOCKS, new=label(blocked))
    return dep


def remove_dependency(blocker, blocked, *, actor, source):
    """Stop `blocker` blocking `blocked`. Raises DependencyError (404) when
    they aren't linked."""
    with transaction.atomic():
        deleted, _ = TaskDependency.objects.filter(blocker=blocker, blocked=blocked).delete()
        if not deleted:
            raise DependencyError(f"#{blocker.pk} doesn't block #{blocked.pk}.", status=404)
        _record_unlinked(blocker, blocked, actor=actor, source=source)


def _record_unlinked(blocker, blocked, *, actor, source):
    activity.record(blocked, TaskActivity.UNLINKED, actor=actor, source=source, field=BLOCKED_BY, old=label(blocker))
    activity.record(blocker, TaskActivity.UNLINKED, actor=actor, source=source, field=BLOCKS, old=label(blocked))


def link(task, other, direction, *, actor, source):
    """Add a link from `task`'s side: `other` blocks `task` (BLOCKED_BY), or
    `task` blocks `other` (BLOCKS)."""
    if direction == BLOCKED_BY:
        return add_dependency(other, task, actor=actor, source=source)
    if direction == BLOCKS:
        return add_dependency(task, other, actor=actor, source=source)
    raise DependencyError('Say "blocked_by" or "blocks".')


def unlink(task, other, direction, *, actor, source):
    if direction == BLOCKED_BY:
        return remove_dependency(other, task, actor=actor, source=source)
    if direction == BLOCKS:
        return remove_dependency(task, other, actor=actor, source=source)
    raise DependencyError('Say "blocked_by" or "blocks".')


def drop_cross_workspace(tasks, *, actor, source):
    """Remove the links that now cross workspaces after `tasks` moved. Links
    between tasks that moved together stay."""
    pks = [t.pk for t in tasks]
    links = list(
        TaskDependency.objects.filter(Q(blocker_id__in=pks) | Q(blocked_id__in=pks)).select_related(
            "blocker", "blocked"
        )
    )
    for dep in links:
        if dep.blocker.workspace_id == dep.blocked.workspace_id:
            continue
        dep.delete()
        _record_unlinked(dep.blocker, dep.blocked, actor=actor, source=source)


def blockers(task):
    """The tasks blocking `task`, oldest link first."""
    return [d.blocker for d in task.blocked_by_links.select_related("blocker")]


def blocking(task):
    """The tasks `task` blocks, oldest link first."""
    return [d.blocked for d in task.blocks_links.select_related("blocked")]


def is_blocked(task):
    """Whether any task blocking `task` is still to do. Reads the
    open_blocker_count annotation (TaskQuerySet.with_blockers) when it's
    there."""
    count = getattr(task, "open_blocker_count", None)
    if count is not None:
        return count > 0
    return task.blocked_by_links.filter(blocker__is_archived=False, blocker__completed_at__isnull=True).exists()


def link_candidates(task, limit=500):
    """Tasks the panel offers to link to `task`: open ones in its workspace,
    not itself, newest first."""
    return list(
        Task.objects.open()
        .filter(workspace_id=task.workspace_id)
        .exclude(pk=task.pk)
        .order_by("-created_at")
        .only("pk", "title")[:limit]
    )
