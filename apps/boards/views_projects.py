"""Opening and managing projects from the sidebar and a project's header.

Opening a workspace, its Inbox or one of its projects makes that workspace the
active one and sets which project its List, Board and Calendar show (the
filter's `project`, see apps/boards/filtering.py), then shows the view you
used last.
"""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View

from apps.tasks.models import Project
from apps.tasks.projects import (
    INBOX,
    ProjectError,
    create_project,
    delete_project,
    update_project,
)
from apps.workspaces.access import SESSION_KEY, membership_on

from .filtering import board_filter_for, save_board_filter
from .selectors import board_for_workspace

# Calendar isn't a view of one workspace any more (views_calendar.py): a
# remembered "calendar" opens the List.
VIEW_URLS = {"list": "list:list", "board": "boards:board"}
LAST_VIEW_KEY = "vtodo_last_view"


def remember_view(request, view):
    """List and Board call this, so opening a workspace or project
    from the sidebar lands on the view you were last using.

    Only when it changed: setting a session key saves the session at the
    end of the request, and that's a database write on every page view."""
    if request.session.get(LAST_VIEW_KEY) != view:
        request.session[LAST_VIEW_KEY] = view


def open_scope(request, workspace_id, project=""):
    """Make `workspace_id` active, look at `project` ("" for all of it,
    "inbox", or a project's id) and go to the last-used view. ?view= picks
    the view instead, and ?task= opens that task's panel."""
    if membership_on(request.user, workspace_id) is None:
        raise Http404("No such workspace.")
    request.session[SESSION_KEY] = workspace_id
    board = board_for_workspace(workspace_id)
    if board is not None:
        task_filter = board_filter_for(board, request.session)
        save_board_filter(request, board, task_filter.replace(project=str(project)))
    view = request.GET.get("view") or request.session.get(LAST_VIEW_KEY, "list")
    url = reverse(VIEW_URLS.get(view, "list:list"))
    task = request.GET.get("task", "")
    if task.isdigit():
        url += f"?task={task}"
    return redirect(url)


def _go(request, url):
    """Send the browser to `url`, from an htmx request or a plain form."""
    if request.headers.get("HX-Request"):
        response = HttpResponse(status=204)
        response["HX-Redirect"] = url
        return response
    return redirect(url)


def _writable_project(request, pk):
    project = get_object_or_404(Project.objects.select_related("workspace"), pk=pk)
    membership = membership_on(request.user, project.workspace_id)
    if membership is None:
        raise Http404("No such project.")
    if not membership.can_write():
        raise PermissionDenied
    return project


class OpenWorkspaceView(LoginRequiredMixin, View):
    """A workspace: all of its tasks, whatever project they're in."""

    def get(self, request, pk):
        return open_scope(request, pk)


class OpenInboxView(LoginRequiredMixin, View):
    """A workspace's Inbox: its tasks that aren't in a project."""

    def get(self, request, pk):
        return open_scope(request, pk, INBOX)


class OpenProjectView(LoginRequiredMixin, View):
    def get(self, request, pk):
        project = get_object_or_404(Project, pk=pk)
        if membership_on(request.user, project.workspace_id) is None:
            raise Http404("No such project.")
        return open_scope(request, project.workspace_id, project.pk)


class ProjectCreateView(LoginRequiredMixin, View):
    def post(self, request):
        raw = request.POST.get("workspace", "")
        membership = membership_on(request.user, int(raw)) if raw.isdigit() else None
        if membership is None:
            raise Http404("No such workspace.")
        if not membership.can_write():
            raise PermissionDenied
        try:
            project = create_project(
                user=request.user,
                workspace=membership.workspace,
                name=request.POST.get("name", ""),
                color=request.POST.get("color", ""),
            )
        except ProjectError as exc:
            messages.error(request, exc.message)
            return _go(request, request.META.get("HTTP_REFERER") or reverse("home"))
        return _go(request, reverse("projects:open", args=[project.pk]))


class ProjectUpdateView(LoginRequiredMixin, View):
    """Rename a project or change its color."""

    def post(self, request, pk):
        project = _writable_project(request, pk)
        try:
            update_project(
                project,
                name=request.POST.get("name") if "name" in request.POST else None,
                color=request.POST.get("color") if "color" in request.POST else None,
            )
        except ProjectError as exc:
            messages.error(request, exc.message)
        return _go(request, reverse("projects:open", args=[project.pk]))


class ProjectArchiveView(LoginRequiredMixin, View):
    """Archive a project (it leaves the sidebar; its tasks keep it), or
    restore one (archived=0)."""

    def post(self, request, pk):
        project = _writable_project(request, pk)
        archive = request.POST.get("archived", "1") != "0"
        try:
            update_project(project, is_archived=archive)
        except ProjectError as exc:
            messages.error(request, exc.message)
            return _go(request, reverse("users:settings-board"))
        if archive:
            messages.success(request, f"Archived {project.name}. Restore it from Settings → Workspace.")
            return _go(request, reverse("workspaces:open", args=[project.workspace_id]))
        messages.success(request, f"Restored {project.name}.")
        return _go(request, reverse("projects:open", args=[project.pk]))


class ProjectDeleteView(LoginRequiredMixin, View):
    """Delete a project. Its tasks go to the workspace's Inbox."""

    def post(self, request, pk):
        project = _writable_project(request, pk)
        name, workspace_id = project.name, project.workspace_id
        delete_project(project)
        messages.success(request, f"Deleted {name}. Its tasks are in the Inbox.")
        return _go(request, reverse("workspaces:inbox", args=[workspace_id]))
