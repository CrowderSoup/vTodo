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
