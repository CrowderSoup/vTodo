"""My work: what's on your plate, from every workspace you're in.

The page asks "what do I need to do?" rather than "what's in this
workspace?". It's where vTodo opens. A task is yours here when it's
assigned to you, or when nobody is assigned and either you made it or
you're the only one in its workspace. Done and archived tasks stay out.
"""

import json
from datetime import time, timedelta
from urllib.parse import urlparse

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from apps.tasks.activity import source_for_request
from apps.tasks.models import Task
from apps.tasks.selectors import mine_q, move_task
from apps.workspaces.access import membership_on, memberships_for

UPCOMING_DAYS = 7


def my_work_tasks(user):
    """Open tasks that are yours, from every workspace, workspace attached."""
    memberships = memberships_for(user)
    workspace_ids = [m.workspace_id for m in memberships]
    tasks = (
        Task.objects.filter(workspace_id__in=workspace_ids, is_archived=False, completed_at__isnull=True)
        .filter(mine_q(user, workspace_ids))
        .select_related("workspace", "assignee", "project")
    )
    writable = {m.workspace_id for m in memberships if m.can_write()}
    tasks = list(tasks)
    for task in tasks:
        task.can_write = task.workspace_id in writable
    return tasks


def _due_key(task):
    return (task.due_date, task.due_time is None, task.due_time or time.min, task.order)


def group_my_work(tasks, today):
    """Overdue, Today, the next week, what's in progress without a date
    soon, and everything else (Later)."""
    soon = today + timedelta(days=UPCOMING_DAYS)
    groups = {key: [] for key in ("overdue", "today", "upcoming", "doing", "later")}
    for task in tasks:
        due = task.due_date
        if due is not None and due < today:
            groups["overdue"].append(task)
        elif due == today:
            groups["today"].append(task)
        elif due is not None and due <= soon:
            groups["upcoming"].append(task)
        elif task.status == "in_progress":
            groups["doing"].append(task)
        else:
            groups["later"].append(task)
    for key in ("overdue", "today", "upcoming"):
        groups[key].sort(key=_due_key)
    groups["doing"].sort(key=lambda t: (t.due_date is None, t.due_date or today, t.order))
    groups["later"].sort(key=lambda t: (t.due_date is None, t.due_date or today, t.workspace.name.lower(), t.order))
    labels = {
        "overdue": "Overdue",
        "today": "Today",
        "upcoming": "Next 7 days",
        "doing": "In progress",
        "later": "Later",
    }
    return [
        {"key": key, "label": labels[key], "tasks": groups[key]}
        for key in labels
        if groups[key]
    ]


def my_work_context(user):
    today = timezone.localdate()
    tasks = my_work_tasks(user)
    return {
        "groups": group_my_work(tasks, today),
        "today": today,
        "on_my_work": True,
        "task_count": len(tasks),
        "overdue_count": sum(1 for t in tasks if t.due_date and t.due_date < today),
        "today_count": sum(1 for t in tasks if t.due_date == today),
    }


def is_my_work_page(request):
    """Whether the htmx request came from My work, where a task opens in the
    panel without leaving the page. Changes made in that panel (save, move,
    complete, delete) answer with My work's list, not a board's lanes."""
    path = urlparse(request.headers.get("HX-Current-URL", "")).path
    return path == reverse("my_work:home")


def render_my_work_update(request, task=None):
    """The answer to a change made from My work's task panel: the list and
    its counts out of band, plus the panel again when there's a task to show."""
    context = my_work_context(request.user)
    if task is None:
        return render(request, "my_work/_update.html", context)
    from .views import _task_panel_context

    context.update(_task_panel_context(request.user, task))
    return render(request, "my_work/_panel_update.html", context)


class MyWorkView(LoginRequiredMixin, View):
    def get(self, request):
        return render(request, "my_work/my_work.html", my_work_context(request.user))


class MyWorkCompleteView(LoginRequiredMixin, View):
    """Tick a task off from My work, whichever workspace it's in."""

    def post(self, request, pk):
        task = get_object_or_404(Task, pk=pk)
        membership = membership_on(request.user, task.workspace_id)
        if membership is None:
            raise Http404()
        if not membership.can_write():
            return HttpResponse(status=403)
        move_task(request.user, task, "done", source=source_for_request(request))
        # The row goes (its swap target gets no main content), and the list and
        # counts are redrawn out of band so an emptied group disappears too.
        response = render_my_work_update(request)
        response["HX-Trigger"] = json.dumps({"vtodoToast": f"Done: {task.title}"})
        return response
