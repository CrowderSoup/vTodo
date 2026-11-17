"""Attachments in the web app. Bytes never pass through here: the browser
asks for a signed URL (start), PUTs the file straight to the bucket, then
asks vTodo to finish. Downloads check access, then redirect to a link that
lasts 5 minutes."""

import json

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views import View

from apps.attachments import services
from apps.attachments.models import Attachment
from apps.attachments.selectors import task_attachments
from apps.tasks.models import Task, TaskActivity
from apps.tasks.selectors import get_task_or_404
from apps.workspaces.access import bind_request_workspace, ensure_can_write, memberships_for


def _membership(request):
    bind_request_workspace(request)
    return getattr(request, "workspace_membership", None)


def attachments_context(request, task):
    membership = _membership(request)
    attachments = task_attachments(task)
    for a in attachments:
        a.deletable = services.can_delete(membership, a, request.user)
    return {
        "task": task,
        "attachments": attachments,
        "attachments_enabled": services.enabled(),
        "attachment_accept": services.ACCEPT,
        "can_write_workspace": membership is not None and membership.can_write(),
    }


def _render_list(request, task, error=""):
    from apps.boards.views import activity_oob

    context = attachments_context(request, task)
    context["attachment_error"] = error
    response = render(request, "partials/task_attachments.html", context)
    response.write(activity_oob(task))
    return response


class AttachmentStartView(LoginRequiredMixin, View):
    """JSON in, JSON out: where to PUT the file."""

    def post(self, request, pk):
        ensure_can_write(request)
        task = get_task_or_404(request.user, pk)
        try:
            body = json.loads(request.body or b"{}")
            size = int(body.get("size"))
        except (ValueError, TypeError):
            return JsonResponse({"error": "Send filename, content_type and size."}, status=400)
        try:
            upload = services.start_upload(
                task=task,
                filename=str(body.get("filename", "")),
                content_type=str(body.get("content_type", "")),
                size=size,
            )
        except services.AttachmentError as err:
            return JsonResponse({"error": err.message}, status=err.status)
        return JsonResponse(upload, status=201)


class AttachmentFinishView(LoginRequiredMixin, View):
    """Finish an upload onto the task and return the attachments section."""

    def post(self, request, pk):
        ensure_can_write(request)
        task = get_task_or_404(request.user, pk)
        try:
            services.finish_upload(
                task=task,
                file_id=request.POST.get("file_id", ""),
                actor=request.user,
                source=TaskActivity.SOURCE_WEB,
            )
        except services.AttachmentError as err:
            return _render_list(request, task, err.message)
        return _render_list(request, task)


class AttachmentDownloadView(LoginRequiredMixin, View):
    """Anyone who can see the task can download. ?inline=1 shows an image.

    Any workspace you're in counts, not only the active one: My work opens
    tasks from every workspace in its panel, and a link or <img> can't send
    X-Workspace-Id the way the panel's other requests do."""

    def get(self, request, pk, attachment_pk):
        workspace_ids = [m.workspace_id for m in memberships_for(request.user)]
        task = get_object_or_404(Task, pk=pk, workspace_id__in=workspace_ids)
        attachment = get_object_or_404(Attachment, pk=attachment_pk, task=task)
        try:
            url = services.download_url(attachment, inline=request.GET.get("inline") == "1")
        except services.AttachmentError as err:
            return render(request, "partials/attachment_unavailable.html", {"message": err.message}, status=err.status)
        response = HttpResponseRedirect(url)
        response["Cache-Control"] = "private, no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response


class AttachmentDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, attachment_pk):
        task = get_task_or_404(request.user, pk)
        attachment = get_object_or_404(Attachment, pk=attachment_pk, task=task)
        if not services.can_delete(_membership(request), attachment, request.user):
            raise PermissionDenied
        services.delete_attachment(attachment, actor=request.user, source=TaskActivity.SOURCE_WEB)
        if attachment.comment_id:
            from apps.boards.views import comments_response

            return comments_response(request, task)
        return _render_list(request, task)
