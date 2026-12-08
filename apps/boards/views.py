import json
import re
import markdown as md
import nh3
from urllib.parse import urlparse

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views import View

from apps.tasks import activity, lifecycle
from apps.tasks.fields import FieldError, set_fields
from apps.tasks.claims import assignable_users
from apps.tasks.models import Task, TaskActivity, TaskComment, TaskField, TaskState, TaskStatus
from apps.workspaces.access import (
    active_workspace,
    can_delete_comment,
    ensure_can_write,
    require_admin_on,
    require_write_on,
)
from apps.workspaces.models import Membership
from apps.attachments.selectors import set_attachment_counts
from apps.tasks.selectors import (
    InvalidStatusError,
    board_tasks_qs,
    get_task_or_404,
    known_tags_for_board,
    move_task,
    visible_statuses_qs,
    visible_tasks_qs,
)

from .filter_menu import filter_menu
from .filtering import (
    BOARD_IGNORES,
    CARD_PROPS,
    SORT_DESC,
    SORT_MANUAL,
    TaskFilter,
    field_token,
    board_filter_for,
    lane_key,
    parse_field_lane,
    parse_lane_key,
    save_board_filter,
)
from .listing import sort_tasks
from .models import Board, SavedFilter
from .selectors import board_for_workspace, resolve_board, user_can_access_board
from .views_my_work import is_my_work_page, render_my_work_update

TASK_CHECKBOX_PATTERN = re.compile(r"<(?P<tag>li|p)>\[(?P<state>[xX ])\]\s*(?P<body>.*?)</(?P=tag)>", re.DOTALL)


def _board_for_task(task):
    """The board a task belongs on: its workspace's board."""
    board = board_for_workspace(task.workspace_id)
    if board is None:
        raise Board.DoesNotExist
    return board


def _board_from_post(request):
    """Resolve+authorize a board named by a hidden 'board_id' field, for actions with no
    other pk (column/saved-filter/task) to derive the board from."""
    board_id = request.POST.get("board_id", "")
    if not board_id.isdigit():
        raise Http404()
    board = get_object_or_404(Board, pk=int(board_id))
    if not user_can_access_board(request.user, board):
        raise Http404()
    return board


def _lane_dom_ids_containing(lanes, task_pks):
    """Lane keys that currently show one of these tasks."""
    wanted = {pk for pk in task_pks if pk}
    if not wanted:
        return set()
    return {
        lane["dom_id"]
        for lane in lanes
        if any(task.pk in wanted for task in lane["tasks"])
    }


def _with_affected_lanes(context, dom_ids):
    """The lanes a mutation has to redraw: ones the task left, joined, or whose
    card markup changed. Everything else stays on the page."""
    context["affected_lanes"] = [
        lane for lane in context["lanes"] if lane["dom_id"] in dom_ids
    ]
    return context


def _is_list_page(request):
    from .views_list import is_list_page

    return is_list_page(request)


def _render_list_update(request, board, task=None):
    """The list page's answer to a change made there: the whole list again, out
    of band, plus the task panel when the change came from it. The list is
    sorted and grouped, so one task changing can move it anywhere."""
    from .views_list import build_list_context

    context = build_list_context(request.user, board, request.session)
    if task is None:
        return render(request, "boards/list/_list_update.html", context)
    context.update(_task_panel_context(request.user, task))
    return render(request, "partials/task_panel_list_response.html", context)


def _render_filter_response(request, user, board, session, sync_search=False):
    """Filter-bar response partials. These re-render the list and the filter bar
    (active pills, saved-view select). A move does not come through here: it
    redraws only the lanes whose membership changed."""
    if _is_list_page(request):
        from .views_list import render_list_body

        response = render_list_body(request, board)
        if sync_search:
            response["HX-Trigger-After-Swap"] = json.dumps({
                "boardSearchSync": {"q": board_filter_for(board, session).q},
            })
        return response
    context = _build_board_context(user, board, session)
    response = render(request, "boards/_filter_response.html", context)
    if sync_search:
        response["HX-Trigger-After-Swap"] = json.dumps({
            "boardSearchSync": {"q": context["active_filter"]["q"]},
        })
    return response


def is_calendar_page(request):
    from .views_calendar import is_calendar_page as check

    return check(request)


def render_calendar_update(request, template="calendar/_calendar_body.html", extra=None):
    from .views_calendar import render_calendar_update as render_update

    return render_update(request, template, extra)


def _render_task_panel_with_list_update(request, user, task, board, session):
    """Panel response for actions that still replace the whole list (creating a
    task) or the calendar body. A status change from the panel's dropdown uses
    TaskMoveView, which redraws only the lanes that changed."""
    if _is_list_page(request):
        return _render_list_update(request, board, task)
    context = _task_panel_context(user, task)
    if is_calendar_page(request):
        return render_calendar_update(request, "partials/task_panel_calendar_response.html", context)
    context.update(_build_board_context(user, board, session))
    return render(request, "partials/task_panel_board_response.html", context)


def _hidden_lane_context(user, board, hidden_lane_keys):
    """(matchers, summaries) for the given collapsed/hidden lane keys on this board.
    matchers are per-lane task predicates for callers (e.g. the calendar) that need
    to exclude those lanes' tasks without rendering lanes at all; summaries are
    {dom_id, label} dicts for the filter bar's pills."""
    if not hidden_lane_keys:
        return [], []
    statuses, _, _ = _status_context_for(user)
    matchers = []
    summaries = []
    for status in statuses:
        key = lane_key("status", status.pk)
        if key in hidden_lane_keys:
            matchers.append(lambda t, slug=status.slug: t.status == slug)
            summaries.append({"dom_id": key, "label": status.name})
    return matchers, summaries


def _status_context_for(user):
    statuses = list(visible_statuses_qs(user))
    done_slug = next((s.slug for s in statuses if s.is_done), "done")
    active_slug = next((s.slug for s in statuses if not s.is_done), "todo")
    return statuses, done_slug, active_slug


def _resolve_status_slug(status, statuses):
    valid_slugs = [item.slug for item in statuses]
    if status in valid_slugs:
        return status
    return valid_slugs[0] if valid_slugs else "todo"


def _resolve_task_create_selection(user, board, statuses, lane_param=""):
    """Returns (lane_key, lane_name, status_slug) for a new task via the create panel."""
    kind, pk = parse_lane_key(lane_param)
    if kind == "status":
        status = next((s for s in statuses if s.pk == pk), None)
        if status:
            return lane_key("status", status.pk), status.name, status.slug

    # Otherwise To Do, as everywhere else a task is made without a status.
    from apps.tasks.selectors import NEW_TASK_STATUS

    status = next((s for s in statuses if s.slug == NEW_TASK_STATUS), None)
    if status:
        return lane_key("status", status.pk), status.name, status.slug

    if statuses:
        first = statuses[0]
        return lane_key("status", first.pk), first.name, first.slug

    return "", "your board", _resolve_status_slug("", statuses)


def _assignee_options(user, workspace):
    """Who the picker offers: everyone who can change this workspace's
    tasks, and their agents. The person picking comes first."""
    people = sorted(assignable_users(workspace), key=lambda u: u.pk != user.pk)
    return [
        {
            "id": person.pk,
            "name": person.display_name or person.username,
            "agent": person.is_agent,
            "me": person.pk == user.pk,
        }
        for person in people
    ]


class _BadAssignee(Exception):
    pass


def _posted_assignee(request, workspace):
    """(sent, user): whether the form sent an assignee, and who. An empty
    value unassigns. Raises _BadAssignee for anyone who can't be assigned."""
    if "assignee" not in request.POST:
        return False, None
    raw = request.POST.get("assignee", "").strip()
    if not raw:
        return True, None
    if not raw.isdigit():
        raise _BadAssignee
    assignee = assignable_users(workspace).filter(pk=int(raw)).first()
    if assignee is None:
        raise _BadAssignee
    return True, assignee


class _BadProject(Exception):
    pass


def _posted_fields(request, workspace_id):
    """Custom field values a task form sent: (values, reasons, posted), with
    values and reasons keyed by TaskField for apps.tasks.fields, and posted
    keyed as _task_field_inputs.html reads it back after an error. Fields
    the form didn't send are left alone."""
    from apps.tasks.fields import workspace_fields

    values, reasons, posted = {}, {}, {}
    for task_field in workspace_fields(workspace_id):
        name = f"field_{task_field.key}"
        if name not in request.POST:
            continue
        # A checkbox sends a hidden "" and then "yes" when ticked.
        raw = request.POST.getlist(name)[-1].strip()
        values[task_field] = raw
        posted[task_field.key] = raw
        reason = request.POST.get(f"field_reason_{task_field.key}", "").strip()
        if reason:
            reasons[task_field] = reason
            posted[f"reason_{task_field.key}"] = reason
    return values, reasons, posted


def _posted_project(request, workspace, current=None):
    """(sent, project): whether the form sent a project, and which. Blank is
    the Inbox. A task may keep an archived project it's already in, but
    can't be put in one."""
    from apps.tasks.projects import ProjectError, project_for_task

    if "project" not in request.POST:
        return False, None
    try:
        project = project_for_task(workspace, request.POST.get("project"))
    except ProjectError:
        raise _BadProject from None
    if project is not None and project.is_archived and project != current:
        raise _BadProject
    return True, project


def _scope_project(board, session):
    """The project List, Board or Calendar has open, for a new task to land
    in: None for the Inbox or the whole workspace."""
    from apps.tasks.models import Project

    scope = board_filter_for(board, session).project
    if not scope.isdigit():
        return None
    return Project.objects.filter(workspace_id=board.workspace_id, pk=int(scope), is_archived=False).first()


def _project_options(workspace, current=None):
    """The projects a task can be put in: the workspace's active ones, plus
    the archived one it's already in."""
    from apps.tasks.projects import active_projects

    options = active_projects(workspace)
    if current is not None and current.is_archived:
        options.append(current)
    return options


def _task_render_context(user, task):
    from apps.attachments.selectors import set_attachment_counts

    set_attachment_counts([task])
    statuses, done_slug, active_slug = _status_context_for(user)
    return {
        "task": task,
        "board": _board_for_task(task),
        "statuses": statuses,
        "done_slug": done_slug,
        "active_slug": active_slug,
        "today": timezone.localdate(),
    }


def _task_panel_context(user, task):
    from apps.attachments import services as attachment_services
    from apps.attachments.selectors import task_attachments
    from apps.tasks import dependencies

    context = _task_render_context(user, task)
    context.update({
        "dependency_groups": [
            {"direction": dependencies.BLOCKED_BY, "label": "Blocked by", "tasks": dependencies.blockers(task)},
            {"direction": dependencies.BLOCKS, "label": "Blocks", "tasks": dependencies.blocking(task)},
        ],
        "dependency_candidates": dependencies.link_candidates(task),
        "attachments": task_attachments(task),
        "attachments_enabled": attachment_services.enabled(),
        "attachment_accept": attachment_services.ACCEPT,
        "notes_html": _render_markdown(task.notes) if task.notes else "",
        "comments": _render_comments(task),
        "activity": _render_activity(task),
        "claim_holder": task.claimed_by if task.active_claim_holder_id() else None,
    })
    return context


def _task_panel_create_context(user, board, lane_param="", form_values=None, form_error="", session=None):
    statuses, done_slug, active_slug = _status_context_for(user)
    selected_lane_key, selected_lane_name, selected_status = _resolve_task_create_selection(
        user, board, statuses, lane_param
    )
    selected_status_name = next((item.name for item in statuses if item.slug == selected_status), selected_status)
    form_values = form_values or {}

    return {
        "statuses": statuses,
        "done_slug": done_slug,
        "active_slug": active_slug,
        "today": timezone.localdate(),
        "selected_lane_param": selected_lane_key,
        "selected_lane_name": selected_lane_name,
        "selected_status": selected_status,
        "selected_status_name": selected_status_name,
        "title_value": form_values.get("title", ""),
        "notes_value": form_values.get("notes", ""),
        "due_date_value": form_values.get("due_date", ""),
        "tags_value": form_values.get("tags", ""),
        "known_tags": known_tags_for_board(board),
        "assignee_options": _assignee_options(user, board.workspace),
        "assignee_value": form_values.get("assignee"),
        "project_options": _project_options(board.workspace),
        "project_value": form_values["project"] if "project" in form_values else _scope_project_value(board, session),
        "recurrence_days_value": form_values.get("recurrence_days", ""),
        "recurrence_from_value": form_values.get("recurrence_from", Task.RECURRENCE_FROM_COMPLETION),
        "form_error": form_error,
    }


def _scope_project_value(board, session):
    project = _scope_project(board, session) if session is not None else None
    return str(project.pk) if project else ""


def filter_bar_context(task_filter, saved_filters, ignore, *, board, viewer, tasks):
    """What the toolbar needs: the Filter menu and its chips, the dot on the
    Filter button, which saved view (if any) is the current filter, and the
    card properties Display hides. `ignore` names the fields this view
    doesn't use (see filtering.py); `tasks` are the tasks in view, whose tags
    the menu offers."""
    saved = task_filter.matching_saved_filter(saved_filters, ignore=ignore)
    return {
        "active_filter": {
            "tags": list(task_filter.tags),
            "exclude_tags": list(task_filter.exclude_tags),
            "q": task_filter.q,
            "show_done": task_filter.show_done,
        },
        "filter_menu": filter_menu(
            task_filter, board.workspace_id, viewer,
            tags={tag for task in tasks for tag in task.tags},
            include_due="due" not in ignore,
        ),
        "active_filter_count": task_filter.active_count(ignore=ignore),
        "saved_filters": saved_filters,
        "active_saved_filter_name": saved.name if saved else None,
        "card_props": [
            {"key": key, "label": label, "shown": key not in task_filter.hidden_props}
            for key, label in CARD_PROPS
        ],
        "hidden_props": " ".join(task_filter.hidden_props),
    }


def _lane(kind, pk, key, label, color, tasks, hidden_lane_keys, *, default_status=None, field=None, value=None):
    return {
        "kind": kind,
        "pk": pk,
        "dom_id": key,
        "label": label,
        "color": color,
        "subtitle": "",
        "tasks": tasks,
        "default_status": default_status,
        "field": field,
        "field_value": value,
        "collapsed": key in hidden_lane_keys,
        "hide_url": reverse("boards:lane-hide", args=[key]),
        "create_lane_param": key,
    }


# Fields whose values make good columns: a choice, a person, yes or no.
COLUMN_KINDS = ("select", "person", "checkbox")


def column_field_options(board):
    """(value, label) for Display → Columns."""
    from apps.tasks.fields import workspace_fields

    return (("status", "Status"),) + tuple(
        (f"field:{f.pk}", f.name) for f in workspace_fields(board.workspace_id) if f.kind in COLUMN_KINDS
    )


def _column_field(board, columns):
    """The TaskField the board's columns are, or None for statuses (also
    when the field has since been deleted or changed kind)."""
    from apps.tasks.fields import workspace_fields

    kind, _, pk = columns.partition(":")
    if kind != "field" or not pk.isdigit():
        return None
    return next(
        (f for f in workspace_fields(board.workspace_id) if f.pk == int(pk) and f.kind in COLUMN_KINDS),
        None,
    )


def _field_lanes(task_field, tasks, hidden_lane_keys, board, viewer):
    """One lane per value of `task_field`, then one for tasks without one.
    A choice field shows every option; a person field shows you and whoever
    holds a task; yes/no shows Yes."""
    from apps.tasks.fields import person_name
    from apps.tasks.templatetags.task_fields import _people

    def token(task):
        return field_token((task.field_values or {}).get(task_field.key))

    if task_field.kind == "select":
        values = [(o["id"], o["label"], o.get("color", "")) for o in task_field.options]
    elif task_field.kind == "person":
        held = {token(t) for t in tasks}
        people = sorted(
            (p for p in _people(board.workspace_id) if p.pk == viewer.pk or str(p.pk) in held),
            key=lambda p: (p.pk != viewer.pk, person_name(p).casefold()),
        )
        values = [(str(p.pk), "Me" if p.pk == viewer.pk else person_name(p), "") for p in people]
    else:
        values = [("yes", "Yes", "")]
    values.append(("", f"No {task_field.name.lower()}", ""))

    lanes = []
    for value, label, color in values:
        key = lane_key("field", f"{task_field.pk}:{value}")
        lanes.append(_lane(
            "field", f"{task_field.pk}-{value or 'none'}", key, label,
            f"var(--proj-{color})" if color else "",
            [t for t in tasks if token(t) == value], hidden_lane_keys, field=task_field, value=value,
        ))
    return lanes


def _build_board_context(user, board, session=None):
    today = timezone.localdate()

    task_filter = board_filter_for(board, session)
    hidden_lane_keys = set(task_filter.hidden_lanes)

    all_tasks = set_attachment_counts(
        task_filter.scope(board_tasks_qs(board)).filter(is_archived=False).order_by("order", "created_at")
    )
    tasks = task_filter.apply(all_tasks, today)

    statuses, done_slug, active_slug = _status_context_for(user)
    for t in tasks:
        t.done_slug, t.active_slug = done_slug, active_slug
    sorted_board = task_filter.sort != SORT_MANUAL
    if sorted_board:
        tasks = sort_tasks(tasks, task_filter.sort, task_filter.sort_dir, statuses)

    # Lanes: one per status, in the fixed status order, or one per value of
    # the field the board is laid out by. A task is in exactly one.
    column_field = _column_field(board, task_filter.columns)
    if column_field is None:
        lanes = [
            _lane("status", status.pk, lane_key("status", status.pk), status.name, status.color,
                  [t for t in tasks if t.status == status.slug], hidden_lane_keys, default_status=status.slug)
            for status in statuses
        ]
    else:
        lanes = _field_lanes(column_field, tasks, hidden_lane_keys, board, user)
    for lane in lanes:
        lane["sorted"] = sorted_board

    # A collapsed lane is layout, not a filter: its tasks aren't "hidden".
    hidden_task_count = len(all_tasks) - len(tasks)

    saved_filters = list(board.saved_filters.all())
    for number, lane in enumerate(lanes, start=1):
        lane["number"] = number

    from .views_list import board_sort_options

    return {
        "board": board,
        "lanes": lanes,
        "column_field": column_field,
        "column_options": column_field_options(board),
        "sort_options": board_sort_options(board),
        "layout": {
            "columns": f"field:{column_field.pk}" if column_field else "status",
            "sort": task_filter.sort,
            "sort_desc": task_filter.sort_dir == SORT_DESC,
        },
        "statuses": statuses,
        "done_slug": done_slug,
        "active_slug": active_slug,
        **filter_bar_context(task_filter, saved_filters, BOARD_IGNORES, board=board, viewer=user, tasks=all_tasks),
        "today": today,
        "total_task_count": len(all_tasks),
        "visible_task_count": len(tasks),
        "hidden_task_count": hidden_task_count,
        "done_task_count": sum(1 for task in all_tasks if task.completed_at),
        "due_today_count": sum(1 for task in tasks if task.due_date == today and not task.completed_at),
        "overdue_count": sum(1 for task in tasks if task.due_date and task.due_date < today and not task.completed_at),
    }


class BoardView(LoginRequiredMixin, View):
    def get(self, request):
        from .views_projects import remember_view

        remember_view(request, "board")
        board = resolve_board(request.user)
        context = _build_board_context(request.user, board, request.session)
        return render(request, "boards/board.html", context)


class BoardFilterView(LoginRequiredMixin, View):
    def post(self, request):
        board = _board_from_post(request)
        task_filter = board_filter_for(board, request.session)
        save_board_filter(request, board, task_filter.with_filters_from(request.POST))
        return _render_filter_response(
            request, request.user, board, request.session, sync_search="q" not in request.POST
        )


class BoardFilterAddTagView(LoginRequiredMixin, View):
    """Add a single tag to the active (inclusive) filter without replacing existing ones."""

    def post(self, request):
        board = _board_from_post(request)
        task_filter = board_filter_for(board, request.session)
        save_board_filter(request, board, task_filter.including_tag(request.POST.get("tag", "")))
        return _render_filter_response(request, request.user, board, request.session)


class BoardFilterExcludeTagView(LoginRequiredMixin, View):
    """Add a single tag to the active exclude filter without replacing existing ones."""

    def post(self, request):
        board = _board_from_post(request)
        task_filter = board_filter_for(board, request.session)
        save_board_filter(request, board, task_filter.excluding_tag(request.POST.get("tag", "")))
        return _render_filter_response(request, request.user, board, request.session)


def _resolve_lane_and_board(user, lane_key):
    """Returns (board, label, matches_fn) for a lane key, 404ing if the lane doesn't
    exist or the user can't access its scope. matches_fn(task) says whether a task
    belongs in this lane, for hide/archive actions."""
    kind, pk = parse_lane_key(lane_key)
    if kind == "status":
        status = get_object_or_404(TaskStatus, pk=pk)
        if not Membership.objects.filter(workspace_id=status.workspace_id, user=user).exists():
            raise Http404()
        board = status.workspace.board
        return board, status.name, (lambda t: t.status == status.slug)
    if kind == "field":
        task_field = get_object_or_404(TaskField, pk=pk)
        if not Membership.objects.filter(workspace_id=task_field.workspace_id, user=user).exists():
            raise Http404()
        value = parse_field_lane(lane_key)[1]
        board = task_field.workspace.board
        return board, task_field.name, (
            lambda t: field_token((t.field_values or {}).get(task_field.key)) == value
        )
    raise Http404()


class LaneHideView(LoginRequiredMixin, View):
    """Toggle a status lane collapsed/expanded in the session
    filter. A collapsed lane stays on the board -- just without its task list --
    but its tasks are excluded from the calendar entirely (see
    apps.boards.views_calendar._build_calendar_context)."""

    def post(self, request, lane_key):
        board, _label, _matches = _resolve_lane_and_board(request.user, lane_key)
        task_filter = board_filter_for(board, request.session)
        save_board_filter(request, board, task_filter.toggling_lane(lane_key))
        context = _build_board_context(request.user, board, request.session)
        return render(request, "boards/_filter_response.html", context)


class BoardArchiveDoneView(LoginRequiredMixin, View):
    """Archive every done task on the board (in the project you have open).
    This goes by lifecycle state, not by status slug -- see
    apps/tasks/lifecycle.py."""

    def post(self, request):
        board = _board_from_post(request)
        require_write_on(request.user, board.workspace_id)
        scope = board_filter_for(board, request.session)
        to_archive = scope.scope(board_tasks_qs(board)).in_state(TaskState.DONE)
        with transaction.atomic():
            archived = list(to_archive)
            to_archive.update(is_archived=True)
            activity.record_bulk_archived(archived, actor=request.user, source=TaskActivity.SOURCE_WEB)
        return _render_filter_response(request, request.user, board, request.session)


class TaskReorderView(LoginRequiredMixin, View):
    def post(self, request):
        ensure_can_write(request)
        try:
            data = json.loads(request.body)
            order = data.get("order", [])
        except (json.JSONDecodeError, AttributeError):
            return HttpResponse(status=400)

        tasks = {t.pk: t for t in visible_tasks_qs(request.user).filter(pk__in=order)}
        for i, pk in enumerate(order):
            if pk in tasks:
                tasks[pk].order = i
                tasks[pk].save(update_fields=["order"])

        return HttpResponse(status=204)


def _posted_due_date(request):
    """The posted due_date as a date (or None). Assigning the raw string would
    leave task.due_date a str, so the history diff would see an unchanged date
    as changed. Raises ValidationError for a date that doesn't parse."""
    return Task._meta.get_field("due_date").to_python(request.POST.get("due_date") or None)


class TaskCreateView(LoginRequiredMixin, View):
    def post(self, request):
        ensure_can_write(request)
        statuses, _, _ = _status_context_for(request.user)
        status = _resolve_status_slug(request.POST.get("status", "").strip(), statuses)
        title = request.POST.get("title", "").strip()

        if not title:
            return HttpResponse(status=422)

        with transaction.atomic():
            task = Task.objects.create(
                user=request.user,
                workspace=active_workspace(request),
                project=_scope_project(resolve_board(request.user), request.session),
                title=title,
                status=status,
            )
            lifecycle.start(task)
            activity.record_created(task, actor=request.user, source=TaskActivity.SOURCE_WEB)
        return render(request, "partials/task_card.html", _task_render_context(request.user, task))


class TaskUpdateView(LoginRequiredMixin, View):
    def post(self, request, pk):
        ensure_can_write(request)
        task = get_task_or_404(request.user, pk)
        title = request.POST.get("title", "").strip()
        notes = request.POST.get("notes", "")
        try:
            due_date = _posted_due_date(request)
        except ValidationError:
            return HttpResponse(status=422)

        tags_raw = request.POST.get("tags", "")
        tags = [t.strip() for t in tags_raw.split(",") if t.strip()]

        recurrence_days_raw = request.POST.get("recurrence_days", "").strip()
        recurrence_days = int(recurrence_days_raw) if recurrence_days_raw.isdigit() else None
        recurrence_from = request.POST.get("recurrence_from", Task.RECURRENCE_FROM_COMPLETION)
        if recurrence_from not in (Task.RECURRENCE_FROM_COMPLETION, Task.RECURRENCE_FROM_DUE_DATE):
            recurrence_from = Task.RECURRENCE_FROM_COMPLETION

        before = activity.snapshot(task)
        if title:
            task.title = title
        task.notes = notes
        task.due_date = due_date
        task.tags = tags
        task.recurrence_days = recurrence_days
        task.recurrence_from = recurrence_from
        with transaction.atomic():
            task.save(update_fields=["title", "notes", "due_date", "tags", "recurrence_days", "recurrence_from", "updated_at"])
            activity.record_changes(task, before, actor=request.user, source=TaskActivity.SOURCE_WEB)

        return render(request, "partials/task_card.html", _task_render_context(request.user, task))


class TaskMoveView(LoginRequiredMixin, View):
    def post(self, request, pk):
        ensure_can_write(request)
        task = get_task_or_404(request.user, pk)
        new_status = request.POST.get("new_status", "")
        board = _board_for_task(task)
        panel_target = request.headers.get("HX-Target") == "task-panel-content"
        if is_my_work_page(request):
            try:
                move_task(request.user, task, new_status)
            except InvalidStatusError:
                return HttpResponse(status=422)
            return render_my_work_update(request, task if panel_target else None)
        if _is_list_page(request):
            try:
                move_task(request.user, task, new_status)
            except InvalidStatusError:
                return HttpResponse(status=422)
            return _render_list_update(request, board, task if panel_target else None)

        is_calendar = is_calendar_page(request)
        before_ids = set()
        if not is_calendar:
            before = _build_board_context(request.user, board, request.session)
            before_ids = _lane_dom_ids_containing(before["lanes"], [task.pk])

        field_lane = parse_field_lane(request.POST.get("field_lane", ""))
        if field_lane:
            # Dropped on a column of the field the board is laid out by.
            task_field = get_object_or_404(TaskField, pk=field_lane[0], workspace_id=task.workspace_id)
            try:
                set_fields(
                    task, {task_field: field_lane[1] or None},
                    actor=request.user, source=TaskActivity.SOURCE_WEB,
                )
            except FieldError as err:
                # Waiting on asks why, which a drop can't say: the card stays.
                response = HttpResponse()
                response["HX-Trigger"] = json.dumps({
                    "vtodoToast": f"{err} Open the task to set it.",
                })
                return response
        else:
            try:
                move_task(request.user, task, new_status)
            except InvalidStatusError:
                return HttpResponse(status=422)

        if is_calendar:
            if panel_target:
                return _render_task_panel_with_list_update(
                    request, request.user, task, board, request.session
                )
            return render_calendar_update(request, "calendar/_move_response.html")

        spawned = getattr(task, "spawned_recurrence", None)
        touched_pks = [task.pk]
        if spawned is not None:
            touched_pks.append(spawned.pk)
        after = _build_board_context(request.user, board, request.session)
        touched = before_ids | _lane_dom_ids_containing(after["lanes"], touched_pks)
        _with_affected_lanes(after, touched)
        if panel_target:
            after.update(_task_panel_context(request.user, task))
            return render(request, "partials/task_panel_move_response.html", after)
        return render(request, "boards/_lane_updates.html", after)


class TaskDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk):
        ensure_can_write(request)
        task = get_task_or_404(request.user, pk)
        board = _board_for_task(task)
        if is_my_work_page(request):
            with transaction.atomic():
                activity.record_deleted(task, actor=request.user, source=TaskActivity.SOURCE_WEB)
                task.delete()
            return render_my_work_update(request)
        if _is_list_page(request):
            with transaction.atomic():
                activity.record_deleted(task, actor=request.user, source=TaskActivity.SOURCE_WEB)
                task.delete()
            return _render_list_update(request, board)
        if is_calendar_page(request):
            deleted_pk = task.pk
            with transaction.atomic():
                activity.record_deleted(task, actor=request.user, source=TaskActivity.SOURCE_WEB)
                task.delete()
            return render_calendar_update(request, "calendar/_delete_response.html", {"deleted_task_pk": deleted_pk})

        before = _build_board_context(request.user, board, request.session)
        before_ids = _lane_dom_ids_containing(before["lanes"], [task.pk])
        with transaction.atomic():
            activity.record_deleted(task, actor=request.user, source=TaskActivity.SOURCE_WEB)
            task.delete()
        after = _build_board_context(request.user, board, request.session)
        _with_affected_lanes(after, before_ids)
        return render(request, "boards/_lane_updates.html", after)


class TaskDetailView(LoginRequiredMixin, View):
    """Return the read-only task card partial. Used by the edit form's Cancel button."""

    def get(self, request, pk):
        task = get_task_or_404(request.user, pk)
        return render(request, "partials/task_card.html", _task_render_context(request.user, task))


class TaskEditView(LoginRequiredMixin, View):
    """Return the edit form partial. Triggered by clicking the task title."""

    def get(self, request, pk):
        task = get_task_or_404(request.user, pk)
        context = {
            "task": task,
            "known_tags": known_tags_for_board(_board_for_task(task)),
            "tags_field_id": f"task-tags-{task.pk}",
        }
        return render(request, "partials/task_edit_form.html", context)


class TaskPanelView(LoginRequiredMixin, View):
    """Return the panel read-mode content."""

    def get(self, request, pk):
        task = get_task_or_404(request.user, pk)
        context = _task_panel_context(request.user, task)
        return render(request, "partials/task_panel_content.html", context)


class TaskPanelCreateView(LoginRequiredMixin, View):
    """Return the panel create-mode content and handle initial task creation."""

    def get(self, request):
        board = resolve_board(request.user)
        context = _task_panel_create_context(
            request.user,
            board,
            request.GET.get("lane", "").strip(),
            form_values={"due_date": request.GET.get("due_date", "").strip()},
            session=request.session,
        )
        context["on_my_work"] = is_my_work_page(request)
        context["on_calendar"] = is_calendar_page(request)
        return render(request, "partials/task_panel_create.html", context)

    def post(self, request):
        ensure_can_write(request)
        board = resolve_board(request.user)

        form_values = {
            "title": request.POST.get("title", "").strip(),
            "notes": request.POST.get("notes", ""),
            "due_date": request.POST.get("due_date", ""),
            "tags": request.POST.get("tags", ""),
            "recurrence_days": request.POST.get("recurrence_days", "").strip(),
            "recurrence_from": request.POST.get("recurrence_from", Task.RECURRENCE_FROM_COMPLETION),
            "assignee": request.POST.get("assignee", "").strip() or None,
            "project": request.POST.get("project", "").strip(),
        }
        context = _task_panel_create_context(
            request.user,
            board,
            request.POST.get("lane", "").strip(),
            form_values=form_values,
        )
        context["on_my_work"] = is_my_work_page(request)
        context["on_calendar"] = is_calendar_page(request)

        if not form_values["title"]:
            context["form_error"] = "Add a title before creating the task."
            return render(request, "partials/task_panel_create.html", context, status=422)

        try:
            _sent, assignee = _posted_assignee(request, board.workspace)
        except _BadAssignee:
            context["form_error"] = "Pick someone who can work in this workspace."
            context["assignee_value"] = None
            return render(request, "partials/task_panel_create.html", context, status=422)

        try:
            _sent, project = _posted_project(request, board.workspace)
        except _BadProject:
            context["form_error"] = "Pick a project in this workspace."
            context["project_value"] = ""
            return render(request, "partials/task_panel_create.html", context, status=422)

        tags = [tag.strip() for tag in form_values["tags"].split(",") if tag.strip()]
        recurrence_days = int(form_values["recurrence_days"]) if form_values["recurrence_days"].isdigit() else None
        recurrence_from = form_values["recurrence_from"]
        if recurrence_from not in (Task.RECURRENCE_FROM_COMPLETION, Task.RECURRENCE_FROM_DUE_DATE):
            recurrence_from = Task.RECURRENCE_FROM_COMPLETION

        from apps.tasks import fields

        field_values, field_reasons, posted_fields = _posted_fields(request, board.workspace_id)
        try:
            with transaction.atomic():
                task = Task.objects.create(
                    user=request.user,
                    workspace=active_workspace(request),
                    title=form_values["title"],
                    notes=form_values["notes"],
                    status=context["selected_status"],
                    due_date=form_values["due_date"] or None,
                    tags=tags,
                    recurrence_days=recurrence_days,
                    recurrence_from=recurrence_from,
                    assignee=assignee,
                    project=project,
                )
                field_changes = fields.apply_changes(task, field_values, field_reasons)
                if field_changes.rows:
                    task.save(update_fields=["field_values", "field_reasons"])
                lifecycle.start(task)
                activity.record_created(task, actor=request.user, source=TaskActivity.SOURCE_WEB)
                # "Created" covers the values; only the reasons need a comment.
                field_changes.rows = []
                fields.record(task, field_changes, actor=request.user, source=TaskActivity.SOURCE_WEB)
        except fields.FieldError as err:
            context["form_error"] = err.message
            context["posted_fields"] = posted_fields
            return render(request, "partials/task_panel_create.html", context)
        # The form's due date is still a string on this instance: read it
        # back as a date, or the panel can't show or compare it.
        task.refresh_from_db()

        if context["on_my_work"]:
            return render_my_work_update(request, task)
        return _render_task_panel_with_list_update(request, request.user, task, board, request.session)


class TaskPanelEditView(LoginRequiredMixin, View):
    """Return the panel edit-mode content."""

    def get(self, request, pk):
        task = get_task_or_404(request.user, pk)
        context = _task_render_context(request.user, task)
        context["known_tags"] = known_tags_for_board(context["board"])
        context["assignee_options"] = _assignee_options(request.user, task.workspace)
        return render(request, "partials/task_panel_edit.html", context)


class TaskPanelUpdateView(LoginRequiredMixin, View):
    """Save task from the panel.

    On the board, redraw the lanes the card left or joined. On the calendar,
    swap the compact card out of band.
    """

    def post(self, request, pk):
        ensure_can_write(request)
        task = get_task_or_404(request.user, pk)
        title = request.POST.get("title", "").strip()
        notes = request.POST.get("notes", "")
        try:
            due_date = _posted_due_date(request)
        except ValidationError:
            return HttpResponse(status=422)
        tags_raw = request.POST.get("tags", "")
        tags = [t.strip() for t in tags_raw.split(",") if t.strip()]

        recurrence_days_raw = request.POST.get("recurrence_days", "").strip()
        recurrence_days = int(recurrence_days_raw) if recurrence_days_raw.isdigit() else None
        recurrence_from = request.POST.get("recurrence_from", Task.RECURRENCE_FROM_COMPLETION)
        if recurrence_from not in (Task.RECURRENCE_FROM_COMPLETION, Task.RECURRENCE_FROM_DUE_DATE):
            recurrence_from = Task.RECURRENCE_FROM_COMPLETION

        # Only the panel form sends an assignee. Leave it alone when absent.
        update_fields = ["title", "notes", "due_date", "tags", "recurrence_days", "recurrence_from", "updated_at"]
        try:
            assignee_set, assignee = _posted_assignee(request, task.workspace)
        except _BadAssignee:
            return HttpResponse(status=422)
        if assignee_set:
            update_fields.append("assignee")
        try:
            project_set, project = _posted_project(request, task.workspace, current=task.project)
        except _BadProject:
            return HttpResponse(status=422)
        if project_set:
            update_fields.append("project")
        field_values, field_reasons, posted_fields = _posted_fields(request, task.workspace_id)
        if field_values:
            update_fields += ["field_values", "field_reasons"]

        board = _board_for_task(task)
        on_my_work = is_my_work_page(request)
        is_calendar = is_calendar_page(request)
        before_ids = set()
        if not on_my_work and not is_calendar and not _is_list_page(request):
            before = _build_board_context(request.user, board, request.session)
            before_ids = _lane_dom_ids_containing(before["lanes"], [task.pk])

        before = activity.snapshot(task)
        if title:
            task.title = title
        task.notes = notes
        task.due_date = due_date
        task.tags = tags
        task.recurrence_days = recurrence_days
        task.recurrence_from = recurrence_from
        if assignee_set:
            task.assignee = assignee
        if project_set:
            task.project = project
        from apps.tasks import fields

        try:
            field_changes = fields.apply_changes(task, field_values, field_reasons)
        except fields.FieldError as err:
            # Show the form again with what they typed, unsaved.
            context = _task_render_context(request.user, task)
            context.update({
                "known_tags": known_tags_for_board(context["board"]),
                "assignee_options": _assignee_options(request.user, task.workspace),
                "form_error": err.message,
                "posted_fields": posted_fields,
            })
            return render(request, "partials/task_panel_edit.html", context)
        with transaction.atomic():
            task.save(update_fields=update_fields)
            activity.record_changes(task, before, actor=request.user, source=TaskActivity.SOURCE_WEB)
            fields.record(task, field_changes, actor=request.user, source=TaskActivity.SOURCE_WEB)

        if on_my_work:
            return render_my_work_update(request, task)
        if _is_list_page(request):
            return _render_list_update(request, board, task)
        context = _task_panel_context(request.user, task)
        if is_calendar:
            # Redraw the calendar too: a new due date moves the card.
            return render_calendar_update(request, "partials/task_panel_calendar_response.html", context)

        after = _build_board_context(request.user, board, request.session)
        touched = before_ids | _lane_dom_ids_containing(after["lanes"], [task.pk])
        _with_affected_lanes(after, touched)
        context.update(after)
        return render(request, "partials/task_panel_move_response.html", context)


_TASK_REF = re.compile(r"^\s*#?(\d+)\b")


def _posted_link_target(request, task):
    """The other task a dependency form names: "#12", "12", "#12 Title" (the
    picker's suggestions), or an exact title. None when there's no such
    task in this workspace."""
    from apps.tasks.dependencies import link_candidates

    raw = request.POST.get("task", "").strip()
    match = _TASK_REF.match(raw)
    if match:
        return visible_tasks_qs(request.user).filter(pk=int(match.group(1))).first()
    if not raw:
        return None
    same_title = [t for t in link_candidates(task) if t.title.strip().lower() == raw.lower()]
    return same_title[0] if len(same_title) == 1 else None


class TaskDependencyView(LoginRequiredMixin, View):
    """Add (op=add) or remove (op=remove) a link from the panel: the posted
    task blocks this one (direction=blocked_by) or this one blocks it
    (direction=blocks). Answers with the panel, and the page redrawn where
    either task's card shows."""

    def post(self, request, pk):
        from apps.tasks import dependencies

        ensure_can_write(request)
        task = get_task_or_404(request.user, pk)
        op = request.POST.get("op", "add")
        direction = request.POST.get("direction", dependencies.BLOCKED_BY)
        other = _posted_link_target(request, task)
        error = ""
        if other is None:
            error = "Pick a task in this workspace, by its # or title."
        else:
            change = dependencies.unlink if op == "remove" else dependencies.link
            try:
                change(task, other, direction, actor=request.user, source=TaskActivity.SOURCE_WEB)
            except dependencies.DependencyError as err:
                error = err.message
        task = get_task_or_404(request.user, pk)
        if error:
            context = _task_panel_context(request.user, task)
            context.update({
                "dependency_error": error,
                "dependency_direction": direction,
                "dependency_value": request.POST.get("task", "") if op == "add" else "",
            })
            return render(request, "partials/task_panel_content.html", context)
        return _panel_and_page(request, task, touched_pks=[task.pk, other.pk])


def _panel_and_page(request, task, touched_pks):
    """The panel for `task`, with whichever page it was opened on redrawn
    where the touched tasks show: lanes on the board, the whole list, My
    work or the calendar."""
    board = _board_for_task(task)
    if is_my_work_page(request):
        return render_my_work_update(request, task)
    if _is_list_page(request):
        return _render_list_update(request, board, task)
    context = _task_panel_context(request.user, task)
    if is_calendar_page(request):
        return render_calendar_update(request, "partials/task_panel_calendar_response.html", context)
    after = _build_board_context(request.user, board, request.session)
    _with_affected_lanes(after, _lane_dom_ids_containing(after["lanes"], touched_pks))
    context.update(after)
    return render(request, "partials/task_panel_move_response.html", context)


def _replace_task_checkbox(match):
    tag = match.group("tag")
    body = match.group("body").strip()
    checked = match.group("state").lower() == "x"
    state_class = " rendered-checkbox-line--checked" if checked else ""
    return (
        f'<{tag} class="rendered-checkbox-line{state_class}">'
        '<span class="rendered-checkbox" aria-hidden="true"></span>'
        f'<span class="rendered-checkbox-label">{body}</span>'
        f"</{tag}>"
    )


# Markdown passes raw HTML through, and notes/comments are rendered with
# |safe. They're written by the user and by any OAuth/MCP client acting for
# them (an AI agent reading untrusted text included), so everything goes
# through this allowlist before it reaches a template.
_MARKDOWN_TAGS = {
    "a", "abbr", "b", "blockquote", "br", "code", "del", "em", "h1", "h2", "h3",
    "h4", "h5", "h6", "hr", "i", "img", "li", "ol", "p", "pre", "s", "span",
    "strong", "sub", "sup", "table", "tbody", "td", "th", "thead", "tr", "ul",
}
_MARKDOWN_ATTRIBUTES = {
    "a": {"href", "title"},
    "abbr": {"title"},
    "img": {"src", "alt", "title"},
    "td": {"align"},
    "th": {"align"},
    "li": {"class"},
    "p": {"class"},
    "span": {"class", "aria-hidden"},
    "code": {"class"},
}
_MARKDOWN_URL_SCHEMES = {"http", "https", "mailto"}
_CHECKBOX_CLASSES = {
    "rendered-checkbox",
    "rendered-checkbox-label",
    "rendered-checkbox-line",
    "rendered-checkbox-line--checked",
}
_CODE_LANGUAGE_CLASS = re.compile(r"^language-[\w+#.-]+$")


def _filter_markdown_attribute(tag, attr, value):
    """Keep only the class values our own markup uses: the task checkbox
    classes, and fenced_code's language-* class on <code>."""
    if attr == "class":
        if tag == "code":
            return value if _CODE_LANGUAGE_CLASS.match(value) else None
        classes = value.split()
        return value if classes and all(c in _CHECKBOX_CLASSES for c in classes) else None
    if attr == "aria-hidden":
        return value if value == "true" else None
    return value


def _render_markdown(text):
    # use_align_attribute: column alignment as align="..." rather than a
    # style attribute, so no CSS has to be let through the sanitizer.
    html = md.markdown(
        text,
        extensions=["fenced_code", "tables"],
        extension_configs={"tables": {"use_align_attribute": True}},
    )
    html = TASK_CHECKBOX_PATTERN.sub(_replace_task_checkbox, html)
    return nh3.clean(
        html,
        tags=_MARKDOWN_TAGS,
        attributes=_MARKDOWN_ATTRIBUTES,
        attribute_filter=_filter_markdown_attribute,
        url_schemes=_MARKDOWN_URL_SCHEMES,
    )


def _render_activity(task):
    """Newest first, actors prefetched; the panel shows the latest 50."""
    return list(
        TaskActivity.objects.filter(workspace_id=task.workspace_id, task_pk=task.pk)
        .select_related("actor")
        .order_by("-created_at", "-pk")[:50]
    )


def _render_comments(task):
    from apps.attachments.selectors import comment_attachments

    files = comment_attachments(task)
    return [
        {"comment": c, "body_html": _render_markdown(c.body) if c.body else "", "attachments": files.get(c.pk, [])}
        for c in task.comments.select_related("author")
    ]


def activity_oob(task):
    """The panel's activity list as an htmx out-of-band swap.

    Appended to responses that swap only one section of the panel (comments,
    files), so the activity those actions record shows without reopening it.
    """
    return render_to_string(
        "partials/task_activity_section.html",
        {"activity": _render_activity(task), "activity_oob": True},
    )


def comments_response(request, task, error=""):
    from apps.attachments import services as attachment_services

    response = render(request, "partials/task_comments.html", {
        "task": task,
        "comments": _render_comments(task),
        "comment_error": error,
        "attachments_enabled": attachment_services.enabled(),
    })
    response.write(activity_oob(task))
    return response


class TaskCommentCreateView(LoginRequiredMixin, View):
    def post(self, request, pk):
        ensure_can_write(request)
        task = get_task_or_404(request.user, pk)
        body = request.POST.get("body", "").strip()
        # Files the browser already PUT to vUpload (static/attachments.js).
        file_ids = [f for v in request.POST.getlist("file_ids") for f in v.split(",") if f][:10]
        error = ""
        if body or file_ids:
            with transaction.atomic():
                comment = TaskComment.objects.create(task=task, body=body, author=request.user)
                activity.record_comment(
                    comment, TaskActivity.COMMENTED, actor=request.user, source=TaskActivity.SOURCE_WEB
                )
            error = _finish_comment_files(request, task, comment, file_ids)
        return comments_response(request, task, error)


def _finish_comment_files(request, task, comment, file_ids):
    from apps.attachments import services as attachment_services

    errors = []
    for file_id in file_ids:
        try:
            attachment_services.finish_upload(
                task=task, file_id=file_id, actor=request.user,
                source=TaskActivity.SOURCE_WEB, comment=comment,
            )
        except attachment_services.AttachmentError as err:
            errors.append(err.message)
    if errors and not comment.body and not comment.attachments.exists():
        comment.delete()  # nothing left to say
    return " ".join(dict.fromkeys(errors))


class TaskCommentDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, comment_pk):
        ensure_can_write(request)
        task = get_task_or_404(request.user, pk)
        comment = get_object_or_404(TaskComment, pk=comment_pk, task=task)
        if not can_delete_comment(request, comment):
            raise PermissionDenied
        with transaction.atomic():
            activity.record_comment(
                comment, TaskActivity.COMMENT_DELETED, actor=request.user, source=TaskActivity.SOURCE_WEB
            )
            comment.delete()
        return comments_response(request, task)


class SavedFilterLoadView(LoginRequiredMixin, View):
    def post(self, request, pk):
        saved_filter = get_object_or_404(SavedFilter.objects.select_related("board"), pk=pk)
        if not user_can_access_board(request.user, saved_filter.board):
            raise Http404()
        board = saved_filter.board
        # A saved view applies within the project you have open, and leaves
        # what your cards show as you had it: that's yours, not the view's.
        current = board_filter_for(board, request.session)
        loaded = TaskFilter.from_config(saved_filter.filter_config).replace(
            project=current.project, hidden_props=current.hidden_props,
        )
        save_board_filter(request, board, loaded)
        return _render_filter_response(request, request.user, board, request.session, sync_search=True)


class SavedFilterSaveView(LoginRequiredMixin, View):
    def post(self, request):
        board = _board_from_post(request)
        require_admin_on(request.user, board.workspace_id)
        name = request.POST.get("name", "").strip()
        if not name:
            return _render_filter_response(request, request.user, board, request.session)
        SavedFilter.objects.update_or_create(
            board=board,
            name=name,
            defaults={
                "filter_config": board_filter_for(board, request.session).replace(project="", hidden_props=()).to_config(),
            },
        )
        return _render_filter_response(request, request.user, board, request.session)


class SavedFilterDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk):
        saved_filter = get_object_or_404(SavedFilter.objects.select_related("board"), pk=pk)
        if not user_can_access_board(request.user, saved_filter.board):
            raise Http404()
        require_admin_on(request.user, saved_filter.board.workspace_id)
        board = saved_filter.board
        saved_filter.delete()
        return _render_filter_response(request, request.user, board, request.session)
