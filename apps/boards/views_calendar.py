"""Calendar: your work by due date, from every workspace you're in.

Like My work, it asks "what's on my plate, and when?" rather than "what's in
this workspace?", so there's one Calendar, beside My work, not one per
workspace. By default it shows what My work shows (tasks that are yours,
see mine_q); "Everyone's" shows every open task, and a scope narrows it to
one workspace, its Inbox, or a project. Both are in the page's URL
(?scope=ws:3:p:7&everyone=1), so a change made from the calendar (the task
panel, a drag) redraws it as it was, read back from HX-Current-URL.

New tasks from the calendar go in the active workspace, as on My work. A
task opened from it acts in its own workspace (the panel sends
X-Workspace-Id), and a drag checks the task's workspace, not the active one.
"""

import calendar as calendar_module
from datetime import date
from urllib.parse import parse_qs, urlencode, urlparse

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from apps.attachments.selectors import set_attachment_counts
from apps.tasks.activity import source_for_request
from apps.tasks.models import Project, Task
from apps.tasks.selectors import mine_q, reschedule_task
from apps.workspaces.access import membership_on, memberships_for

from .views import _status_context_for

DAY_OVERFLOW_THRESHOLD = 3


def _shift_month(year, month, delta):
    """(year, month) delta months away, wrapping across year boundaries."""
    total = year * 12 + (month - 1) + delta
    return total // 12, total % 12 + 1


def _normalize_year_month(year_param, month_param):
    today = timezone.localdate()
    try:
        year = int(year_param)
        month = int(month_param)
        if not (1 <= month <= 12):
            raise ValueError
    except (TypeError, ValueError):
        return today.year, today.month
    return year, month


def calendar_query(request):
    """The calendar's state: from the page's own URL for the page itself, or
    from HX-Current-URL for a change made on it (a drag, the task panel)."""
    if request.headers.get("HX-Current-URL"):
        query = parse_qs(urlparse(request.headers["HX-Current-URL"]).query)
        return {key: values[0] for key, values in query.items()}
    return request.GET.dict()


def _parse_scope(scope, writable_ids, member_ids):
    """"", "ws:3", "ws:3:inbox" or "ws:3:p:7" as (workspace_id, project):
    project is None (all of it), "inbox", or a project id. Anything that
    isn't one of your workspaces is all of them."""
    parts = (scope or "").split(":")
    if len(parts) < 2 or parts[0] != "ws" or not parts[1].isdigit() or int(parts[1]) not in member_ids:
        return None, None
    workspace_id = int(parts[1])
    if len(parts) == 3 and parts[2] == "inbox":
        return workspace_id, "inbox"
    if len(parts) == 4 and parts[2] == "p" and parts[3].isdigit():
        return workspace_id, int(parts[3])
    return workspace_id, None


def calendar_queryset(user, scope="", everyone=False):
    """Open tasks for the calendar, as a queryset, and the workspaces you can
    change."""
    memberships = memberships_for(user)
    member_ids = [m.workspace_id for m in memberships]
    writable = {m.workspace_id for m in memberships if m.can_write()}
    workspace_id, project = _parse_scope(scope, writable, member_ids)
    ids = [workspace_id] if workspace_id else member_ids
    tasks = Task.objects.filter(workspace_id__in=ids, is_archived=False).open()
    if project == "inbox":
        tasks = tasks.filter(project__isnull=True)
    elif project is not None:
        tasks = tasks.filter(project_id=project)
    if not everyone:
        tasks = tasks.filter(mine_q(user, ids))
    return tasks.select_related("workspace", "project", "assignee"), writable


def calendar_tasks(user, scope="", everyone=False, start=None, end=None):
    """The open tasks due between start and end (the month's grid), each with
    whether you can change it (task.can_write)."""
    tasks, writable = calendar_queryset(user, scope, everyone)
    tasks = list(set_attachment_counts(tasks.filter(due_date__range=(start, end))))
    for task in tasks:
        task.can_write = task.workspace_id in writable
    return tasks


def undated_page(user, scope, everyone, page):
    """One page of the tasks with no due date, by workspace then board order:
    (tasks, whether there's another page)."""
    from django.db.models.functions import Lower

    from .views_my_work import LAZY_PAGE

    tasks, writable = calendar_queryset(user, scope, everyone)
    begin = (page - 1) * LAZY_PAGE
    rows = list(
        tasks.filter(due_date__isnull=True).order_by(Lower("workspace__name"), "order", "pk")[begin : begin + LAZY_PAGE + 1]
    )
    for task in rows:
        task.can_write = task.workspace_id in writable
    return rows[:LAZY_PAGE], len(rows) > LAZY_PAGE


def scope_options(user):
    """The scope picker: every workspace, then its Inbox and projects."""
    memberships = sorted(
        memberships_for(user),
        key=lambda m: (m.workspace.kind != m.workspace.KIND_PERSONAL, m.workspace.name.lower()),
    )
    projects = {}
    for project in Project.objects.filter(
        workspace_id__in=[m.workspace_id for m in memberships], is_archived=False
    ).order_by("name"):
        projects.setdefault(project.workspace_id, []).append(project)
    groups = []
    for membership in memberships:
        ws = membership.workspace
        options = [(f"ws:{ws.pk}", f"All of {ws.name}"), (f"ws:{ws.pk}:inbox", f"{ws.name} · Inbox")]
        options += [(f"ws:{ws.pk}:p:{p.pk}", f"{ws.name} · {p.name}") for p in projects.get(ws.pk, [])]
        groups.append({"label": ws.name, "options": options})
    return groups


def build_calendar_context(user, query):
    """Everything the calendar page and its partials draw, for `query` (see
    calendar_query): year, month, scope, everyone."""
    today = timezone.localdate()
    year, month = _normalize_year_month(query.get("year"), query.get("month"))
    scope = query.get("scope", "")
    everyone = query.get("everyone") == "1"

    cal = calendar_module.Calendar(firstweekday=6)  # Sunday-start weeks
    weeks = cal.monthdatescalendar(year, month)
    grid_start, grid_end = weeks[0][0], weeks[-1][-1]

    dated = calendar_tasks(user, scope, everyone, grid_start, grid_end)
    statuses, done_slug, active_slug = _status_context_for(user)
    for task in dated:
        task.done_slug, task.active_slug = done_slug, active_slug

    by_date = {}
    for task in dated:
        by_date.setdefault(task.due_date, []).append(task)

    def _sort_key(t):
        # date-only ("all-day") tasks first, then chronological by due_time
        if t.due_time is None:
            return (0, "", t.title)
        return (1, t.due_time, t.title)

    # On a phone the month is a list (the agenda): this month's days that
    # have tasks, every task, in the same order as their cells.
    agenda = [
        {"date": day, "is_today": day == today, "tasks": sorted(by_date[day], key=_sort_key)}
        for day in sorted(by_date)
        if day.month == month
    ]

    weeks_ctx = []
    for week in weeks:
        cells = []
        for day in week:
            day_tasks = sorted(by_date.get(day, []), key=_sort_key)
            cells.append({
                "date": day,
                "in_month": day.month == month,
                "is_today": day == today,
                "tasks": day_tasks[:DAY_OVERFLOW_THRESHOLD],
                "overflow_tasks": day_tasks[DAY_OVERFLOW_THRESHOLD:],
                "overflow_count": max(0, len(day_tasks) - DAY_OVERFLOW_THRESHOLD),
            })
        weeks_ctx.append(cells)

    # No due date is counted here; its tasks come when it's opened.
    undated_count = calendar_queryset(user, scope, everyone)[0].filter(due_date__isnull=True).count()
    filters = {key: value for key, value in (("scope", scope), ("everyone", "1" if everyone else "")) if value}

    def link(**changes):
        state = {"year": year, "month": month, "scope": scope, "everyone": "1" if everyone else ""}
        state.update(changes)
        return "?" + urlencode({key: value for key, value in state.items() if value})

    prev_year, prev_month = _shift_month(year, month, -1)
    next_year, next_month = _shift_month(year, month, 1)
    return {
        "year": year,
        "month": month,
        "month_label": date(year, month, 1).strftime("%B %Y"),
        "weeks": weeks_ctx,
        "agenda": agenda,
        "undated_count": undated_count,
        "undated_url": reverse("calendar:undated") + ("?" + urlencode(filters) if filters else ""),
        "statuses": statuses,
        "done_slug": done_slug,
        "active_slug": active_slug,
        "today": today,
        "scope": scope,
        "everyone": everyone,
        "scope_groups": scope_options(user),
        "prev_link": link(year=prev_year, month=prev_month),
        "today_link": link(year=today.year, month=today.month),
        "next_link": link(year=next_year, month=next_month),
        # Day cells take drops (and +) when you can change something here.
        "can_drop": any(m.can_write() for m in memberships_for(user)),
    }


def render_calendar_update(request, template="calendar/_calendar_body.html", extra=None):
    """A change made on the calendar page: redraw it as the page had it."""
    context = build_calendar_context(request.user, calendar_query(request))
    if extra:
        context.update(extra)
    return render(request, template, context)


def is_calendar_page(request):
    """Whether an htmx request came from the calendar page."""
    path = urlparse(request.headers.get("HX-Current-URL", "")).path
    return path == reverse("calendar:calendar")


class CalendarView(LoginRequiredMixin, View):
    def get(self, request):
        context = build_calendar_context(request.user, calendar_query(request))
        context["on_calendar"] = True
        return render(request, "calendar/calendar.html", context)


class UndatedView(LoginRequiredMixin, View):
    """A page of No due date, when it's opened, with the calendar's filters."""

    def get(self, request):
        from .views_my_work import page_number, render_lazy_page

        scope, everyone = request.GET.get("scope", ""), request.GET.get("everyone") == "1"
        page = page_number(request)
        rows, more = undated_page(request.user, scope, everyone, page)
        query = {key: value for key, value in (("scope", scope), ("everyone", "1" if everyone else "")) if value}
        next_url = reverse("calendar:undated") + "?" + urlencode({**query, "page": page + 1})
        return render_lazy_page(request, rows, more, next_url, draggable=True)


class TaskRescheduleView(LoginRequiredMixin, View):
    """Drag a card to a day (or to No due date). The task can be in any of
    your workspaces; you need write access to that one."""

    def post(self, request, pk):
        task = get_object_or_404(Task, pk=pk)
        membership = membership_on(request.user, task.workspace_id)
        if membership is None:
            raise Http404()
        if not membership.can_write():
            return HttpResponse(status=403)
        raw = request.POST.get("due_date", "").strip()
        new_due_date = None
        if raw:
            try:
                new_due_date = date.fromisoformat(raw)
            except ValueError:
                return HttpResponse(status=422)
        reschedule_task(request.user, task, new_due_date, source=source_for_request(request))
        return render_calendar_update(request)
