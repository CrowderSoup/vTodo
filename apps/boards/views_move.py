"""Moving tasks to another workspace: one from its panel, several from the
list. The work is apps/tasks/moving.py; these answer the page."""

import json
from urllib.parse import urlparse

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse
from django.shortcuts import render
from django.views import View

from apps.tasks.activity import source_for_request
from apps.tasks.moving import MoveError, move_to_workspace, target_workspace
from apps.tasks.selectors import get_task_or_404, visible_tasks_qs
from apps.workspaces.access import ensure_can_write

from .views import _board_from_post
from .views_list import render_list_body


def _toast(response, message):
    """Show `message` in the page's toast (static/app.js)."""
    response["HX-Trigger"] = json.dumps({"vtodoToast": message, "vtodoTaskMoved": True})
    return response


def _moved_message(count, workspace):
    noun = "task" if count == 1 else "tasks"
    return f"Moved {count} {noun} to {workspace.name}."


class TaskWorkspaceView(LoginRequiredMixin, View):
    """Move one task, from its panel. The panel then says where it went: the
    task isn't on this workspace's pages any more."""

    def post(self, request, pk):
        ensure_can_write(request)
        task = get_task_or_404(request.user, pk)
        try:
            target = target_workspace(request.user, request.POST.get("workspace"))
            move_to_workspace(request.user, [task], target, source=source_for_request(request))
        except MoveError as err:
            return HttpResponse(err.message, status=err.status)
        here = urlparse(request.headers.get("HX-Current-URL", "")).path or "/"
        response = render(
            request,
            "partials/task_panel_moved.html",
            {"task": task, "target": target, "next_path": here},
        )
        return _toast(response, _moved_message(1, target))


class ListMoveWorkspaceView(LoginRequiredMixin, View):
    """Move the tasks picked in the list, then redraw the list."""

    def post(self, request):
        ensure_can_write(request)
        board = _board_from_post(request)
        ids = [int(pk) for pk in request.POST.getlist("task_ids") if pk.isdigit()]
        tasks = list(visible_tasks_qs(request.user).filter(pk__in=ids).select_related("workspace", "assignee"))
        try:
            target = target_workspace(request.user, request.POST.get("workspace"))
            moved = move_to_workspace(request.user, tasks, target, source=source_for_request(request))
        except MoveError as err:
            response = render_list_body(request, board)
            response["HX-Trigger"] = json.dumps({"vtodoToast": err.message})
            return response
        response = render_list_body(request, board)
        response["HX-Trigger"] = json.dumps({"vtodoToast": _moved_message(len(moved), target)})
        return response
