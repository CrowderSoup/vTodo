"""Filing tasks into a project (or an Inbox), in this workspace or another:
one from its panel, several from the list. The work is apps/tasks/moving.py;
these answer the page."""

import json
from urllib.parse import urlparse

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse
from django.shortcuts import render
from django.views import View

from apps.tasks.activity import source_for_request
from apps.tasks.moving import MoveError, destination, file_tasks
from apps.tasks.selectors import get_task_or_404, visible_tasks_qs
from apps.workspaces.access import ensure_can_write

from .views import _board_from_post
from .views_list import render_list_body
from .views_my_work import is_my_work_page, render_my_work_update


def _toast(response, message):
    """Show `message` in the page's toast (static/app.js)."""
    response["HX-Trigger"] = json.dumps({"vtodoToast": message, "vtodoTaskMoved": True})
    return response


def _picked(request):
    """The destination the form picked. `workspace` is the older field."""
    return request.POST.get("destination") or request.POST.get("workspace")


def _place_name(workspace, project, here):
    """How the toast names a destination."""
    place = project.name if project else "Inbox"
    return place if workspace.pk == here else f"{workspace.name} · {place}"


def _moved_message(count, workspace, project, here):
    noun = "task" if count == 1 else "tasks"
    return f"Moved {count} {noun} to {_place_name(workspace, project, here)}."


class TaskWorkspaceView(LoginRequiredMixin, View):
    """File one task from its panel. Moved to another workspace, the panel
    says where it went (it isn't on this workspace's pages any more);
    refiled here, the panel stays open."""

    def post(self, request, pk):
        from .views import _task_panel_context

        ensure_can_write(request)
        task = get_task_or_404(request.user, pk)
        here = task.workspace_id
        try:
            target, project = destination(request.user, _picked(request))
            file_tasks(request.user, [task], target, project, source=source_for_request(request))
        except MoveError as err:
            return HttpResponse(err.message, status=err.status)
        message = _moved_message(1, target, project, here)
        # My work lists every workspace, so the task stays on the page either
        # way: keep its panel open, and redraw the list for its new place.
        if is_my_work_page(request):
            return _toast(render_my_work_update(request, task), message)
        if target.pk == here:
            response = render(request, "partials/task_panel_content.html", _task_panel_context(request.user, task))
            return _toast(response, message)
        path = urlparse(request.headers.get("HX-Current-URL", "")).path or "/"
        response = render(
            request,
            "partials/task_panel_moved.html",
            {"task": task, "target": target, "project": project, "next_path": path},
        )
        return _toast(response, message)


class ListMoveWorkspaceView(LoginRequiredMixin, View):
    """Move the tasks picked in the list, then redraw the list."""

    def post(self, request):
        ensure_can_write(request)
        board = _board_from_post(request)
        ids = [int(pk) for pk in request.POST.getlist("task_ids") if pk.isdigit()]
        tasks = list(visible_tasks_qs(request.user).filter(pk__in=ids).select_related("workspace", "assignee"))
        try:
            target, project = destination(request.user, _picked(request))
            moved = file_tasks(request.user, tasks, target, project, source=source_for_request(request))
        except MoveError as err:
            response = render_list_body(request, board)
            response["HX-Trigger"] = json.dumps({"vtodoToast": err.message})
            return response
        response = render_list_body(request, board)
        message = _moved_message(len(moved), target, project, board.workspace_id)
        response["HX-Trigger"] = json.dumps({"vtodoToast": message})
        return response


def _due_from(request, today):
    """The due date the bulk bar picked: (found, date or None)."""
    from datetime import date, timedelta

    picked = request.POST.get("due", "")
    if picked == "today":
        return True, today
    if picked == "tomorrow":
        return True, today + timedelta(days=1)
    if picked == "next_week":
        return True, today + timedelta(days=7)
    if picked == "none":
        return True, None
    if picked == "pick":
        try:
            return True, date.fromisoformat(request.POST.get("due_date", ""))
        except ValueError:
            return False, None
    return False, None


def _count(n):
    return f"{n} task" if n == 1 else f"{n} tasks"


class ListBulkView(LoginRequiredMixin, View):
    """Select mode's actions on the tasks picked in the list: move them, set
    their due date or status, or complete them. Then redraw the list, and
    say what happened."""

    ACTIONS = ("move", "due", "status", "complete")

    def post(self, request):
        from django.utils import timezone

        from apps.tasks.selectors import InvalidStatusError, move_task, reschedule_task

        from .views import _status_context_for

        ensure_can_write(request)
        board = _board_from_post(request)
        action = request.POST.get("action", "")
        if action not in self.ACTIONS:
            return HttpResponse("Pick something to do with them.", status=422)
        ids = [int(pk) for pk in request.POST.getlist("task_ids") if pk.isdigit()]
        # Only the tasks this list shows: the board's workspace.
        tasks = list(
            visible_tasks_qs(request.user)
            .filter(pk__in=ids, workspace_id=board.workspace_id)
            .select_related("workspace", "assignee")
        )
        source = source_for_request(request)

        def answer(message, done=True):
            response = render_list_body(request, board)
            trigger = {"vtodoToast": message}
            if done:
                trigger["vtodoSelectDone"] = True
            response["HX-Trigger"] = json.dumps(trigger)
            return response

        if not tasks:
            return answer("None of those tasks are here any more.", done=False)

        if action == "move":
            try:
                target, project = destination(request.user, _picked(request))
                moved = file_tasks(request.user, tasks, target, project, source=source)
            except MoveError as err:
                return answer(err.message, done=False)
            return answer(_moved_message(len(moved), target, project, board.workspace_id))

        if action == "due":
            found, due = _due_from(request, timezone.localdate())
            if not found:
                return answer("Pick a due date.", done=False)
            for task in tasks:
                reschedule_task(request.user, task, due, source=source)
            if due is None:
                return answer(f"Cleared the due date on {_count(len(tasks))}.")
            from apps.tasks.templatetags.dates import short_date

            return answer(f"Set {_count(len(tasks))} due {short_date(due)}.")

        statuses, done_slug, _active = _status_context_for(request.user)
        slug = done_slug if action == "complete" else request.POST.get("status", "")
        status = next((s for s in statuses if s.slug == slug), None)
        if status is None:
            return answer("Pick a status.", done=False)
        try:
            for task in tasks:
                if task.status != slug:
                    move_task(request.user, task, slug, source=source)
        except InvalidStatusError:
            return answer("That status isn't in this workspace.", done=False)
        if action == "complete":
            return answer(f"Completed {_count(len(tasks))}.")
        return answer(f"Moved {_count(len(tasks))} to {status.name}.")
