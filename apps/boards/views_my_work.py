"""My work: what's on your plate, from every workspace you're in.

The page asks "what do I need to do?" rather than "what's in this
workspace?". It's where vTodo opens. A task is yours here when it's
assigned to you, or when nobody is assigned and either you made it or
you're the only one in its workspace. Done and archived tasks stay out.

What's due within a week, or in progress, is drawn with the page. Later
(everything else) is only counted: its tasks come a page at a time when
it's opened (LaterView), so a long someday list doesn't weigh on the page.
"""

import json
from datetime import time, timedelta
from urllib.parse import urlparse

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import F, Q
from django.db.models.functions import Lower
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
# Rows per page in a group loaded when it's opened (Later, and the
# calendar's No due date).
LAZY_PAGE = 25


def my_work_tasks(user):
    """Open tasks that are yours, from every workspace, workspace attached."""
    memberships = memberships_for(user)
    workspace_ids = [m.workspace_id for m in memberships]
    tasks = (
        Task.objects.filter(workspace_id__in=workspace_ids, is_archived=False, completed_at__isnull=True)
        .filter(mine_q(user, workspace_ids))
        .select_related("workspace", "assignee", "project")
        .with_blockers()
    )
    writable = {m.workspace_id for m in memberships if m.can_write()}
    tasks = list(tasks)
    for task in tasks:
        task.can_write = task.workspace_id in writable
    return tasks


def _due_key(task):
    return (task.due_date, task.due_time is None, task.due_time or time.min, task.order)


def group_my_work(tasks, today):
    """Overdue, Today, what's in progress without a date soon, the next week,
    and everything else (Later)."""
    soon = today + timedelta(days=UPCOMING_DAYS)
    groups = {key: [] for key in ("overdue", "today", "doing", "upcoming", "later")}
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
        "doing": "In progress",
        "upcoming": "Next 7 days",
        "later": "Later",
    }
    return [
        {"key": key, "label": labels[key], "tasks": groups[key]}
        for key in labels
        if groups[key]
    ]


def _mine_open(user):
    """Your open tasks, from every workspace, as a queryset, and the
    workspaces you can change."""
    memberships = memberships_for(user)
    workspace_ids = [m.workspace_id for m in memberships]
    tasks = (
        Task.objects.filter(workspace_id__in=workspace_ids, is_archived=False, completed_at__isnull=True)
        .filter(mine_q(user, workspace_ids))
        .with_blockers()
    )
    return tasks, {m.workspace_id for m in memberships if m.can_write()}


def _later_q(today):
    """Later: no date or a date past next week, and not in progress."""
    soon = today + timedelta(days=UPCOMING_DAYS)
    return (Q(due_date__isnull=True) | Q(due_date__gt=soon)) & ~Q(status="in_progress")


def later_page(user, page):
    """One page of Later, in its order: dated first, soonest first, then by
    workspace. Returns (tasks, whether there's another page)."""
    tasks, writable = _mine_open(user)
    start = (page - 1) * LAZY_PAGE
    rows = list(
        tasks.filter(_later_q(timezone.localdate()))
        .select_related("workspace", "assignee", "project")
        .order_by(F("due_date").asc(nulls_last=True), Lower("workspace__name"), "order", "pk")[start : start + LAZY_PAGE + 1]
    )
    for task in rows:
        task.can_write = task.workspace_id in writable
    return rows[:LAZY_PAGE], len(rows) > LAZY_PAGE


def my_work_context(user):
    today = timezone.localdate()
    tasks, writable = _mine_open(user)
    later = _later_q(today)
    near = list(tasks.exclude(later).select_related("workspace", "assignee", "project"))
    for task in near:
        task.can_write = task.workspace_id in writable
    later_count = tasks.filter(later).count()
    groups = group_my_work(near, today)
    if later_count:
        groups.append({"key": "later", "label": "Later", "count": later_count, "url": reverse("my_work:later")})
    return {
        "groups": groups,
        "today": today,
        "on_my_work": True,
        "task_count": len(near) + later_count,
        "overdue_count": sum(1 for t in near if t.due_date and t.due_date < today),
        "today_count": sum(1 for t in near if t.due_date == today),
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


def page_number(request):
    raw = request.GET.get("page", "1")
    return max(1, int(raw)) if raw.isdigit() else 1


def render_lazy_page(request, rows, more, next_url, **extra):
    """Rows for a group opened on demand, and a Show more row when there are
    more. The rows are My work's rows (my_work/_row.html)."""
    return render(
        request,
        "partials/_lazy_rows.html",
        {"tasks": rows, "more": more, "next_url": next_url, "today": timezone.localdate(), **extra},
    )


class LaterView(LoginRequiredMixin, View):
    """A page of My work's Later, when it's opened."""

    def get(self, request):
        page = page_number(request)
        rows, more = later_page(request.user, page)
        return render_lazy_page(request, rows, more, f"{reverse('my_work:later')}?page={page + 1}", group_key="later")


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
