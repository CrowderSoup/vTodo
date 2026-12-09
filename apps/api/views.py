from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.db.models import Prefetch
from django.urls import reverse
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from oauth2_provider.contrib.rest_framework import OAuth2Authentication, TokenHasScope
from oauth2_provider.oauth2_validators import validate_resource_as_url_prefix
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.google_accounts import (
    AccountDisabled,
    GoogleSignInError,
    GoogleSignInNotConfigured,
    GoogleUnavailable,
    InvalidGoogleIdToken,
    SignupClosed,
    UnverifiedGoogleEmail,
    sign_in_with_google_id_token,
)
from apps.tasks import activity, ical, ical_import, lifecycle
from apps.tasks.activity import source_for_request
from apps.tasks.claims import (
    ClaimConflict,
    assignable_users,
    claim_next_task,
    claim_task,
    lease_from,
    release_task,
)
from apps.tasks.models import Project, Task, TaskActivity, TaskComment, TaskDependency, TaskStatus
from apps.tasks.selectors import (
    InvalidStatusError,
    default_status_slug,
    move_task,
    visible_tasks_qs,
)
from apps.attachments import services as attachment_services
from apps.attachments.models import Attachment
from apps.workspaces.access import can_delete_comment, memberships_for

from .models import DeviceToken
from .permissions import OAuthTokenForMcp, OAuthTokenHasTasksScope, WorkspaceRolePermission
from .serializers import (
    AssigneeSerializer,
    AttachmentFinishSerializer,
    AttachmentSerializer,
    AttachmentStartSerializer,
    ProjectSerializer,
    TaskFieldSerializer,
    TaskActivitySerializer,
    TaskCommentSerializer,
    TaskLinkSerializer,
    TaskSerializer,
    TaskStatusSerializer,
    WorkspaceMembershipSerializer,
    task_link,
)

WORKSPACE_PERMISSIONS = [IsAuthenticated, OAuthTokenHasTasksScope, WorkspaceRolePermission]


class WorkspaceViewSet(viewsets.GenericViewSet, mixins.ListModelMixin):
    """The workspaces the caller belongs to, with their role in each. Send a
    workspace's id as X-Workspace-Id to act in it. Without that header, API
    calls use the caller's personal workspace."""

    serializer_class = WorkspaceMembershipSerializer
    permission_classes = [IsAuthenticated, OAuthTokenHasTasksScope]

    def get_queryset(self):
        # Personal first, then shared workspaces by name.
        return sorted(
            memberships_for(self.request.user),
            key=lambda m: (m.workspace.kind, m.workspace.name, m.workspace_id),
        )


class AssigneeViewSet(viewsets.GenericViewSet, mixins.ListModelMixin):
    """People and agents a task in the active workspace can be assigned to:
    everyone who can change its tasks, and their agents."""

    serializer_class = AssigneeSerializer
    permission_classes = WORKSPACE_PERMISSIONS

    def get_queryset(self):
        return assignable_users(self.request.active_workspace)


class AgentViewSet(viewsets.GenericViewSet, mixins.ListModelMixin):
    """The caller's agents: the ids X-Vtodo-Act-As takes. An agent (or a
    person acting as one) sees its parent's agents, itself included.
    Agents are added in Settings → API."""

    serializer_class = AssigneeSerializer
    permission_classes = [IsAuthenticated, OAuthTokenHasTasksScope]

    def get_queryset(self):
        from apps.users.agents import agents_of

        return agents_of(self.request.user.account)

class TaskFieldViewSet(viewsets.GenericViewSet, mixins.ListModelMixin):
    """The active workspace's custom fields. Owners change them in Settings →
    Workspace; tasks are given values through `custom_fields`."""

    serializer_class = TaskFieldSerializer
    permission_classes = WORKSPACE_PERMISSIONS

    def get_queryset(self):
        from apps.tasks.models import TaskField

        return TaskField.objects.filter(workspace=self.request.active_workspace)


class TaskStatusViewSet(
    viewsets.GenericViewSet,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
):
    """The workspace's four statuses (Backlog, To Do, In Progress, Done).
    They can't be added, removed, renamed or reordered; PATCH changes a
    status's color."""

    serializer_class = TaskStatusSerializer
    lookup_field = "slug"
    permission_classes = WORKSPACE_PERMISSIONS
    workspace_admin = True
    http_method_names = ["get", "patch", "head", "options"]

    def get_queryset(self):
        return TaskStatus.objects.filter(workspace=self.request.active_workspace)


@extend_schema_view(
    list=extend_schema(
        parameters=[
            OpenApiParameter("archived", bool, description="Include archived projects."),
        ],
    ),
)
class ProjectViewSet(viewsets.ModelViewSet):
    """The active workspace's projects: what its tasks are part of. Members
    can add, rename, recolor, archive and delete them. Deleting a project
    puts its tasks in the Inbox."""

    serializer_class = ProjectSerializer
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    permission_classes = WORKSPACE_PERMISSIONS

    def get_queryset(self):
        qs = Project.objects.filter(workspace=self.request.active_workspace)
        if self.action == "list" and self.request.query_params.get("archived") not in ("1", "true"):
            qs = qs.filter(is_archived=False)
        return qs

    def get_serializer_context(self):
        from apps.tasks.projects import open_counts

        context = super().get_serializer_context()
        if self.action == "list":
            context["open_counts"] = open_counts([self.request.active_workspace])
        return context

    def create(self, request, *args, **kwargs):
        from apps.tasks.projects import ProjectError, create_project

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            project = create_project(
                user=request.user,
                workspace=request.active_workspace,
                name=serializer.validated_data.get("name", ""),
                color=serializer.validated_data.get("color", ""),
            )
        except ProjectError as err:
            raise ValidationError({"name": [err.message]})
        return Response(self.get_serializer(project).data, status=status.HTTP_201_CREATED)

    def partial_update(self, request, *args, **kwargs):
        from apps.tasks.projects import ProjectError, update_project

        project = self.get_object()
        serializer = self.get_serializer(project, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            update_project(
                project,
                name=data.get("name"),
                color=data.get("color"),
                is_archived=data.get("is_archived"),
            )
        except ProjectError as err:
            raise ValidationError({"detail": [err.message]})
        return Response(self.get_serializer(project).data)

    def perform_destroy(self, instance):
        from apps.tasks.projects import delete_project

        delete_project(instance)


@extend_schema_view(
    list=extend_schema(
        parameters=[
            OpenApiParameter(
                "project",
                str,
                description='A project id, or "inbox" for tasks that aren\'t in a project.',
            ),
            OpenApiParameter(
                "open",
                bool,
                description=(
                    "Only tasks still to do: not archived, not completed, and not in a "
                    "done status. The Android app syncs just these."
                ),
            ),
            OpenApiParameter(
                "assignee",
                str,
                description='A user id, "me" for the caller, or "none" for unassigned tasks.',
            ),
            OpenApiParameter(
                "claimable",
                bool,
                description="Only tasks nobody holds a live claim on.",
            ),
            OpenApiParameter(
                "field",
                str,
                many=True,
                description=(
                    'A custom field filter, "Name=Value" (e.g. "Priority=Critical", '
                    '"Waiting on=Avery"); "Name=" for tasks without it. Repeat for more.'
                ),
            ),
        ],
    ),
)
class TaskViewSet(viewsets.ModelViewSet):
    serializer_class = TaskSerializer
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    permission_classes = WORKSPACE_PERMISSIONS

    def get_queryset(self):
        from django.db.models import BooleanField, ExpressionWrapper

        from apps.tasks.selectors import mine_q

        workspace_id = self.request.active_workspace.pk
        qs = (
            visible_tasks_qs(self.request.user)
            .select_related("assignee", "claimed_by", "project")
            .prefetch_related(
                Prefetch("blocked_by_links", queryset=TaskDependency.objects.select_related("blocker")),
                Prefetch("blocks_links", queryset=TaskDependency.objects.select_related("blocked")),
            )
            .annotate(is_mine=ExpressionWrapper(mine_q(self.request.user, [workspace_id]), output_field=BooleanField()))
        )
        project = self.request.query_params.get("project", "").strip().lower()
        if project == "inbox":
            qs = qs.filter(project__isnull=True)
        elif project.isdigit():
            qs = qs.filter(project_id=int(project))
        elif project:
            raise ValidationError({"project": ['Use a project id or "inbox".']})
        assignee = self.request.query_params.get("assignee", "").strip().lower()
        if assignee == "me":
            qs = qs.filter(assignee=self.request.user)
        elif assignee == "none":
            qs = qs.filter(assignee__isnull=True)
        elif assignee.isdigit():
            qs = qs.filter(assignee_id=int(assignee))
        elif assignee:
            raise ValidationError({"assignee": ['Use a user id, "me" or "none".']})
        if self.request.query_params.get("claimable") in ("1", "true"):
            qs = qs.claimable()
        if self.request.query_params.get("open") in ("1", "true"):
            qs = qs.open()
        status_slug = self.request.query_params.get("status")
        if status_slug:
            qs = qs.filter(status=status_slug)
        tags = self.request.query_params.getlist("tags")
        if tags:
            matching_pks = [t.pk for t in qs if all(tag in (t.tags or []) for tag in tags)]
            qs = qs.filter(pk__in=matching_pks)
        exclude_tags = self.request.query_params.getlist("exclude_tags")
        if exclude_tags:
            excluded_pks = [t.pk for t in qs if any(tag in (t.tags or []) for tag in exclude_tags)]
            qs = qs.exclude(pk__in=excluded_pks)
        for spec in self.request.query_params.getlist("field"):
            qs = self._filter_field(qs, spec)
        return qs

    def _filter_field(self, qs, spec):
        from apps.tasks import fields

        name, sep, raw = spec.partition("=")
        if not sep:
            raise ValidationError({"field": ['Use "Name=Value", e.g. "Priority=Critical".']})
        workspace = self.request.active_workspace
        try:
            task_field = fields.by_name(fields.workspace_fields(workspace.pk), name)
            value = fields.parse(task_field, raw, workspace)
        except fields.FieldError as err:
            raise ValidationError({"field": [err.message]})
        if value is None:
            return qs.exclude(field_values__has_key=task_field.key)
        return qs.filter(**{f"field_values__{task_field.key}": value})

    def _save_fields(self, task, custom_fields, field_reasons, source, history=True):
        from apps.tasks import fields

        if not custom_fields and not field_reasons:
            return
        try:
            values, reasons = fields.named_changes(task, custom_fields, field_reasons)
            fields.set_fields(task, values, reasons, actor=self.request.user, source=source, history=history)
        except fields.FieldError as err:
            raise ValidationError({"custom_fields": [err.message]})

    def perform_create(self, serializer):
        workspace = self.request.active_workspace
        order = Task.objects.filter(workspace=workspace).count()
        extra = {}
        if "status" not in serializer.validated_data:
            extra["status"] = default_status_slug(self.request.user)
        custom_fields = serializer.validated_data.pop("custom_fields", None)
        field_reasons = serializer.validated_data.pop("field_reasons", None)
        source = source_for_request(self.request)
        with transaction.atomic():
            task = serializer.save(
                user=self.request.user, workspace=workspace, order=order, **extra
            )
            lifecycle.start(task)
            activity.record_created(task, actor=self.request.user, source=source)
            self._save_fields(task, custom_fields, field_reasons, source, history=False)

    def perform_update(self, serializer):
        # A status change has to go through move_task so completing a task
        # sets completed_at / previous_status and spawns the next recurrence,
        # the same as the board and the move action. Saving `status` as a
        # plain field skipped all of that (e.g. the MCP's update_task).
        new_status = serializer.validated_data.pop("status", None)
        custom_fields = serializer.validated_data.pop("custom_fields", None)
        field_reasons = serializer.validated_data.pop("field_reasons", None)
        source = source_for_request(self.request)
        with transaction.atomic():
            before = activity.snapshot(serializer.instance)
            task = serializer.save()
            activity.record_changes(task, before, actor=self.request.user, source=source)
            self._save_fields(task, custom_fields, field_reasons, source)
            if new_status is not None and new_status != task.status:
                try:
                    move_task(self.request.user, task, new_status, source=source)
                except InvalidStatusError as e:
                    raise ValidationError({"status": [str(e)]})

    def perform_destroy(self, instance):
        with transaction.atomic():
            activity.record_deleted(instance, actor=self.request.user, source=source_for_request(self.request))
            instance.delete()

    @extend_schema(
        request={
            "application/json": {
                "type": "object",
                "properties": {
                    "ids": {"type": "array", "items": {"type": "integer"}},
                    "workspace": {"type": "integer"},
                    "project": {"type": "integer", "nullable": True},
                },
                "required": ["ids"],
            }
        },
        responses={
            200: {
                "type": "object",
                "properties": {
                    "moved": {"type": "array", "items": {"type": "integer"}},
                    "workspace": {"type": "integer"},
                    "project": {"type": "integer", "nullable": True},
                },
            }
        },
        description=(
            "File tasks into a project, or into a workspace's Inbox. Send `project` "
            "(a project id) to put them in that project, wherever it is; send just "
            "`workspace` for that workspace's Inbox. Tasks moving to another workspace "
            "keep their status, notes, tags, comments, files and history; an assignee "
            "who isn't in the other workspace is cleared, and claims are released."
        ),
    )
    @action(detail=False, methods=["post"], url_path="move-workspace")
    def move_workspace(self, request):
        from apps.tasks.moving import MoveError, destination, file_tasks

        ids = request.data.get("ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, int) for i in ids):
            raise ValidationError({"ids": ["A list of task ids."]})
        tasks = list(self.get_queryset().filter(pk__in=ids).select_related("workspace", "assignee"))
        missing = sorted(set(ids) - {t.pk for t in tasks})
        if missing:
            raise NotFound(f"No such task in this workspace: {', '.join(map(str, missing))}.")
        project = request.data.get("project")
        if project is not None and not isinstance(project, int):
            raise ValidationError({"project": ["A project id, or null for the Inbox."]})
        if project is None and request.data.get("workspace") is None:
            raise ValidationError({"workspace": ["Send a workspace, or a project."]})
        picked = f"project:{project}" if project is not None else f"inbox:{request.data.get('workspace')}"
        try:
            target, target_project = destination(request.user, picked)
            moved = file_tasks(request.user, tasks, target, target_project, source=source_for_request(request))
        except MoveError as err:
            return Response({"detail": err.message}, status=err.status)
        return Response({
            "moved": [t.pk for t in moved],
            "workspace": target.pk,
            "project": target_project.pk if target_project else None,
        })

    @extend_schema(
        request={"application/json": {"type": "object", "properties": {"order": {"type": "array", "items": {"type": "integer"}}}}},
        responses={204: None},
    )
    @action(detail=False, methods=["post"])
    def reorder(self, request):
        order = request.data.get("order")
        if not isinstance(order, list):
            return Response({"detail": "order must be a list of task IDs."}, status=status.HTTP_400_BAD_REQUEST)

        tasks = {t.pk: t for t in visible_tasks_qs(request.user).filter(pk__in=order)}
        for i, pk in enumerate(order):
            if pk in tasks:
                tasks[pk].order = i
                tasks[pk].save(update_fields=["order"])

        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request={"application/json": {"type": "object", "properties": {"new_status": {"type": "string"}}}},
        responses={200: TaskSerializer},
    )
    @action(detail=True, methods=["post"])
    def move(self, request, pk=None):
        task = self.get_object()
        new_status_slug = request.data.get("new_status", "")

        try:
            move_task(request.user, task, new_status_slug, source=source_for_request(request))
        except InvalidStatusError:
            return Response(
                {"detail": "Invalid status slug."}, status=status.HTTP_422_UNPROCESSABLE_ENTITY
            )

        return Response(TaskSerializer(task).data)

    def _lease(self, request):
        data = request.data if hasattr(request.data, "get") else {}
        try:
            return lease_from(data.get("lease_seconds"))
        except ValueError as e:
            raise ValidationError({"lease_seconds": [str(e)]})

    def _conflict(self, exc):
        return Response(
            {
                "detail": str(exc),
                "claimed_by": exc.task.claimed_by_id,
                "claim_expires_at": exc.task.claim_expires_at,
            },
            status=status.HTTP_409_CONFLICT,
        )

    @extend_schema(
        request={"application/json": {"type": "object", "properties": {"lease_seconds": {"type": "integer"}}}},
        responses={200: TaskSerializer, 409: None},
    )
    @action(detail=True, methods=["post"])
    def claim(self, request, pk=None):
        """Claim this task for lease_seconds (default 900, 30 to 86400), or
        renew your own claim. 409 while someone else holds it."""
        task = self.get_object()
        lease = self._lease(request)
        try:
            claim_task(task, request.user, lease=lease, source=source_for_request(request))
        except ClaimConflict as exc:
            return self._conflict(exc)
        return Response(TaskSerializer(task).data)

    @extend_schema(request=None, responses={200: TaskSerializer, 409: None})
    @action(detail=True, methods=["post"])
    def release(self, request, pk=None):
        """Drop the claim on this task. A person may release anyone's claim;
        an agent only its own."""
        task = self.get_object()
        try:
            release_task(task, request.user, source=source_for_request(request))
        except ClaimConflict as exc:
            return self._conflict(exc)
        return Response(TaskSerializer(task).data)

    @extend_schema(
        request={"application/json": {"type": "object", "properties": {"lease_seconds": {"type": "integer"}}}},
        responses={200: TaskSerializer, 204: None},
    )
    @action(detail=False, methods=["post"], url_path="claim-next", url_name="claim-next")
    def claim_next(self, request):
        """Claim the next open task assigned to you that nobody holds, in board
        order. 204 when there is none. Agents poll this for work."""
        lease = self._lease(request)
        task = claim_next_task(
            request.user, request.active_workspace, lease=lease, source=source_for_request(request)
        )
        if task is None:
            return Response(status=status.HTTP_204_NO_CONTENT)
        return Response(TaskSerializer(task).data)

    @extend_schema(
        responses={(200, "text/calendar"): {"type": "string"}},
    )
    @action(detail=False, methods=["get"])
    def export(self, request):
        """Every task in the workspace, archived and done ones included, as an
        iCalendar (.ics) file of VTODOs. Filters on the task list don't apply.
        Comments, activity, statuses and assignees are left out."""
        return ical.export_response(request.active_workspace)

    @extend_schema(
        request={
            "application/json": {
                "type": "object",
                "properties": {"ics": {"type": "string"}, "dry_run": {"type": "boolean"}},
                "required": ["ics"],
            },
            "multipart/form-data": {
                "type": "object",
                "properties": {"file": {"type": "string", "format": "binary"}, "dry_run": {"type": "boolean"}},
                "required": ["file"],
            },
        },
        responses={200: {"type": "object"}},
    )
    @action(detail=False, methods=["post"], url_path="import", url_name="import")
    def import_tasks(self, request):
        """Import the VTODOs in an iCalendar (.ics) file: `ics` as text, or an
        uploaded `file`. Tasks are matched on UID, so importing the same file
        twice adds nothing the second time. With `dry_run`, nothing is written
        and the response says what would happen."""
        upload = request.FILES.get("file")
        if upload is not None:
            if upload.size > ical_import.MAX_BYTES:
                raise ValidationError({"file": ["That file is too big."]})
            try:
                text = upload.read().decode("utf-8-sig")
            except UnicodeDecodeError:
                raise ValidationError({"file": ["The file isn't UTF-8 text."]})
        else:
            text = request.data.get("ics")
            if not isinstance(text, str) or not text.strip():
                raise ValidationError({"ics": ["Send the .ics text as `ics`, or upload it as `file`."]})
        dry_run = str(request.data.get("dry_run", "")).lower() in ("1", "true")
        try:
            result = ical_import.import_ics(
                text,
                workspace=request.active_workspace,
                user=request.user,
                dry_run=dry_run,
                source=source_for_request(request),
                floating_tz=ical_import.user_zone(request.user),
            )
        except ical_import.IcsImportError as e:
            raise ValidationError({"detail": str(e)})
        return Response(result.as_dict())

    @action(detail=True, methods=["get", "post"])
    def comments(self, request, pk=None):
        task = self.get_object()
        if request.method == "GET":
            return Response(TaskCommentSerializer(task.comments.all(), many=True).data)
        # Files ride along as multipart `files`, or as `file_ids` from
        # attachments/start (already PUT to the bucket). A comment may be only files.
        files = request.FILES.getlist("files")
        file_ids = _list_param(request.data, "file_ids")
        if files or file_ids:
            _require_attachments()
        if len(files) + len(file_ids) > 10:
            raise ValidationError({"files": ["Up to 10 files per comment."]})
        body = request.data.get("body", "")
        if not (body or "").strip() and not (files or file_ids):
            raise ValidationError({"body": ["Write something or attach a file."]})
        serializer = TaskCommentSerializer(data={"body": body or "", "task": task.pk})
        if not (body or "").strip():
            serializer.fields["body"].allow_blank = True
        serializer.is_valid(raise_exception=True)
        source = source_for_request(request)
        with transaction.atomic():
            comment = serializer.save(author=request.user)
            activity.record_comment(comment, TaskActivity.COMMENTED, actor=request.user, source=source)
        try:
            for f in files:
                attachment_services.upload_bytes(
                    task=task, filename=f.name, content_type=f.content_type or "",
                    data=f.read(), actor=request.user, source=source, comment=comment,
                )
            for file_id in file_ids:
                attachment_services.finish_upload(
                    task=task, file_id=file_id, actor=request.user, source=source, comment=comment
                )
        except attachment_services.AttachmentError as err:
            if not comment.body and not comment.attachments.exists():
                comment.delete()
            return _attachment_error(err)
        data = dict(serializer.data)
        data["attachments"] = AttachmentSerializer(
            comment.attachments.all(), many=True, context={"request": request}
        ).data
        return Response(data, status=status.HTTP_201_CREATED)

    @extend_schema(responses={200: AttachmentSerializer(many=True), 201: AttachmentSerializer})
    @action(detail=True, methods=["get", "post"], url_path="attachments", url_name="attachments")
    def attachments(self, request, pk=None):
        """GET: every file on the task, its comments' included (`comment` says which).
        POST: multipart upload of one `file` (optional `comment`). Bytes are
        relayed to vUpload; for big files, prefer attachments/start + finish."""
        task = self.get_object()
        if request.method == "GET":
            qs = task.attachments.select_related("uploaded_by")
            return Response(AttachmentSerializer(qs, many=True, context={"request": request}).data)
        _require_attachments()
        upload = request.FILES.get("file")
        if upload is None:
            raise ValidationError({"file": ["Send the file as multipart field `file`."]})
        comment = _comment_on(task, request.data.get("comment"))
        try:
            attachment = attachment_services.upload_bytes(
                task=task, filename=upload.name, content_type=upload.content_type or "",
                data=upload.read(), actor=request.user, source=source_for_request(request), comment=comment,
            )
        except attachment_services.AttachmentError as err:
            return _attachment_error(err)
        return Response(
            AttachmentSerializer(attachment, context={"request": request}).data, status=status.HTTP_201_CREATED
        )

    @extend_schema(request=AttachmentStartSerializer)
    @action(detail=True, methods=["post"], url_path="attachments/start", url_name="attachments-start")
    def attachments_start(self, request, pk=None):
        """Step 1 of a direct upload: returns `upload_url`, `upload_method` (PUT)
        and `upload_headers`. PUT exactly `size` bytes there with those headers
        (`curl -T file -H "Content-Type: …" "$upload_url"`) within 15 minutes,
        then call attachments/finish with `file_id`."""
        task = self.get_object()
        _require_attachments()
        serializer = AttachmentStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            upload = attachment_services.start_upload(task=task, **serializer.validated_data)
        except attachment_services.AttachmentError as err:
            return _attachment_error(err)
        return Response(upload, status=status.HTTP_201_CREATED)

    @extend_schema(request=AttachmentFinishSerializer, responses={201: AttachmentSerializer})
    @action(detail=True, methods=["post"], url_path="attachments/finish", url_name="attachments-finish")
    def attachments_finish(self, request, pk=None):
        """Step 2: vUpload checks the uploaded bytes and the file is attached.
        Optional `comment` attaches it to one of the task's comments."""
        task = self.get_object()
        _require_attachments()
        serializer = AttachmentFinishSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        comment = _comment_on(task, serializer.validated_data.get("comment"))
        try:
            attachment = attachment_services.finish_upload(
                task=task, file_id=serializer.validated_data["file_id"], actor=request.user,
                source=source_for_request(request), comment=comment,
            )
        except attachment_services.AttachmentError as err:
            return _attachment_error(err)
        return Response(
            AttachmentSerializer(attachment, context={"request": request}).data, status=status.HTTP_201_CREATED
        )

    # ── Dependencies ─────────────────────────────────────────────────────
    # /tasks/{id}/blocked-by/ is the tasks blocking this one; /blocks/ the
    # tasks it blocks. POST {"task": id} adds one, DELETE …/{other id}/
    # removes it. Both answer with this task. apps/tasks/dependencies.py
    # holds the rules: same workspace, not itself, once, no cycles.

    def _dependencies(self, request, pk, direction):
        from apps.tasks import dependencies

        task = self.get_object()
        if request.method == "GET":
            links = dependencies.blockers(task) if direction == dependencies.BLOCKED_BY else dependencies.blocking(task)
            return Response(TaskLinkSerializer([task_link(t) for t in links], many=True).data)
        other_id = request.data.get("task") if hasattr(request.data, "get") else None
        if isinstance(other_id, str) and other_id.strip().lstrip("#").isdigit():
            other_id = int(other_id.strip().lstrip("#"))
        if not isinstance(other_id, int) or isinstance(other_id, bool):
            raise ValidationError({"task": ["A task id."]})
        other = self._other_task(other_id)
        try:
            dependencies.link(task, other, direction, actor=request.user, source=source_for_request(request))
        except dependencies.DependencyError as err:
            return Response({"detail": err.message}, status=err.status)
        return Response(self._fresh(task), status=status.HTTP_201_CREATED)

    def _undepend(self, request, pk, other_pk, direction):
        from apps.tasks import dependencies

        task = self.get_object()
        other = self._other_task(int(other_pk))
        try:
            dependencies.unlink(task, other, direction, actor=request.user, source=source_for_request(request))
        except dependencies.DependencyError as err:
            return Response({"detail": err.message}, status=err.status)
        return Response(self._fresh(task))

    def _other_task(self, pk):
        other = visible_tasks_qs(self.request.user).filter(pk=pk).first()
        if other is None:
            raise ValidationError({"task": [f"No task #{pk} in this workspace."]})
        return other

    def _fresh(self, task):
        task = self.get_queryset().get(pk=task.pk)
        return self.get_serializer(task).data

    @extend_schema(
        request={"application/json": {"type": "object", "properties": {"task": {"type": "integer"}}, "required": ["task"]}},
        responses={200: TaskLinkSerializer(many=True), 201: TaskSerializer},
    )
    @action(detail=True, methods=["get", "post"], url_path="blocked-by", url_name="blocked-by")
    def blocked_by(self, request, pk=None):
        """GET: the tasks blocking this one. POST {"task": id}: that task
        now blocks this one."""
        from apps.tasks.dependencies import BLOCKED_BY

        return self._dependencies(request, pk, BLOCKED_BY)

    @extend_schema(request=None, responses={200: TaskSerializer})
    @action(
        detail=True, methods=["delete"], url_path=r"blocked-by/(?P<other_pk>\d+)", url_name="blocked-by-remove"
    )
    def remove_blocked_by(self, request, pk=None, other_pk=None):
        """That task no longer blocks this one."""
        from apps.tasks.dependencies import BLOCKED_BY

        return self._undepend(request, pk, other_pk, BLOCKED_BY)

    @extend_schema(
        request={"application/json": {"type": "object", "properties": {"task": {"type": "integer"}}, "required": ["task"]}},
        responses={200: TaskLinkSerializer(many=True), 201: TaskSerializer},
    )
    @action(detail=True, methods=["get", "post"], url_path="blocks", url_name="blocks")
    def blocks(self, request, pk=None):
        """GET: the tasks this one blocks. POST {"task": id}: this task now
        blocks that one."""
        from apps.tasks.dependencies import BLOCKS

        return self._dependencies(request, pk, BLOCKS)

    @extend_schema(request=None, responses={200: TaskSerializer})
    @action(detail=True, methods=["delete"], url_path=r"blocks/(?P<other_pk>\d+)", url_name="blocks-remove")
    def remove_blocks(self, request, pk=None, other_pk=None):
        """This task no longer blocks that one."""
        from apps.tasks.dependencies import BLOCKS

        return self._undepend(request, pk, other_pk, BLOCKS)

    @extend_schema(responses={200: TaskActivitySerializer(many=True)})
    @action(detail=True, methods=["get"], url_path="activity", url_name="activity")
    def activity_log(self, request, pk=None):
        """Read-only change history for a task, oldest first. Still answers
        after the task is deleted: rows are looked up by the requester and
        task_pk, not through the task."""
        try:
            task_pk = int(pk)
        except (TypeError, ValueError):
            raise NotFound()
        rows = TaskActivity.objects.filter(
            workspace=request.active_workspace, task_pk=task_pk
        ).select_related("actor")
        if not rows.exists() and not visible_tasks_qs(request.user).filter(pk=task_pk).exists():
            raise NotFound()
        return Response(TaskActivitySerializer(rows, many=True).data)


def _require_attachments():
    if not attachment_services.enabled():
        raise ValidationError({"detail": "Attachments aren't available on this server."})


def _attachment_error(err):
    return Response({"detail": err.message}, status=err.status)


def _list_param(data, name):
    """A list from JSON (["a","b"]), repeated form fields, or "a,b"."""
    getlist = getattr(data, "getlist", None)
    raw = getlist(name) if getlist else data.get(name) or []
    if isinstance(raw, str):
        raw = [raw]
    return [v for item in raw for v in str(item).split(",") if v.strip()]


def _comment_on(task, comment_id):
    if comment_id in (None, ""):
        return None
    try:
        return task.comments.get(pk=int(comment_id))
    except (TaskComment.DoesNotExist, ValueError, TypeError):
        raise ValidationError({"comment": ["That comment isn't on this task."]})


class AttachmentViewSet(viewsets.GenericViewSet, mixins.RetrieveModelMixin, mixins.DestroyModelMixin):
    serializer_class = AttachmentSerializer
    permission_classes = WORKSPACE_PERMISSIONS

    def get_queryset(self):
        return Attachment.objects.filter(task__in=visible_tasks_qs(self.request.user)).select_related(
            "uploaded_by", "task"
        )

    @extend_schema(
        parameters=[
            OpenApiParameter("inline", bool, description="Show an image in the browser instead of downloading."),
            OpenApiParameter("redirect", bool, description="false returns {url} instead of a 302."),
        ],
        responses={302: None, 200: None},
    )
    @action(detail=True, methods=["get"], url_path="download", url_name="download")
    def download(self, request, pk=None):
        """Redirects to a link that works for 5 minutes. Only raster images are
        ever shown inline."""
        from django.http import HttpResponseRedirect

        attachment = self.get_object()
        try:
            url = attachment_services.download_url(
                attachment, inline=request.query_params.get("inline") in ("1", "true")
            )
        except attachment_services.AttachmentError as err:
            return _attachment_error(err)
        if request.query_params.get("redirect") in ("0", "false"):
            return Response({"url": url})
        response = HttpResponseRedirect(url)
        response["Cache-Control"] = "private, no-store"
        return response

    def perform_destroy(self, instance):
        from apps.workspaces.access import bind_request_workspace

        bind_request_workspace(self.request)
        membership = getattr(self.request, "workspace_membership", None)
        if not attachment_services.can_delete(membership, instance, self.request.user):
            raise PermissionDenied("Only its uploader or an owner can delete this file.")
        attachment_services.delete_attachment(
            instance, actor=self.request.user, source=source_for_request(self.request)
        )


class TaskCommentViewSet(viewsets.GenericViewSet, mixins.DestroyModelMixin):
    serializer_class = TaskCommentSerializer
    permission_classes = WORKSPACE_PERMISSIONS

    def get_queryset(self):
        return TaskComment.objects.filter(task__in=visible_tasks_qs(self.request.user))

    def perform_destroy(self, instance):
        if not can_delete_comment(self.request, instance):
            raise PermissionDenied("Only its author or an owner can delete this comment.")
        with transaction.atomic():
            activity.record_comment(
                instance, TaskActivity.COMMENT_DELETED,
                actor=self.request.user, source=source_for_request(self.request),
            )
            instance.delete()


def validate_api_resource_token(request_uri: str, audiences: list[str]) -> bool:
    """RESOURCE_SERVER_TOKEN_RESOURCE_VALIDATOR (config/settings.py:OAUTH2_PROVIDER)
    for RFC 8707 resource-restricted access tokens.

    mcp_server's callers get tokens minted for its own resource identifier
    (VTODO_MCP_PUBLIC_URL, e.g. https://mcp.vtodo.crowdersoup.com/mcp), and it
    forwards them to this API on a different host. The default prefix match
    (validate_resource_as_url_prefix) rejects those, so also accept exactly
    that audience, and only under /api/v1/. A token restricted to any other
    resource still gets the default check.
    """
    if validate_resource_as_url_prefix(request_uri, audiences):
        return True
    mcp_resource = settings.VTODO_MCP_RESOURCE_URL
    if not mcp_resource or mcp_resource not in audiences:
        return False
    path = urlsplit(request_uri).path
    return path.startswith(reverse("api-root"))


class GoogleSignInView(APIView):
    """Exchange a Google ID token for a new device token.

    The Android app uses this so a person can sign in with Google instead of
    pasting the token from Settings. Each sign-in gets its own token. That
    token is not the Settings → API token, and this is not the MCP OAuth
    server (django-oauth-toolkit stays for remote MCP clients only).
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "google_sign_in"

    def get_throttles(self):
        # The GET only reads a setting. The POST makes an outbound call to
        # Google and can create an account, so that is what gets limited.
        if self.request.method == "POST":
            return [ScopedRateThrottle()]
        return []

    @extend_schema(
        responses={200: {"type": "object", "properties": {"client_id": {"type": "string"}}}},
    )
    def get(self, request):
        client_id = settings.GOOGLE_CLIENT_ID
        if not client_id:
            return Response(
                {"detail": "Google sign-in is not configured on this server."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({"client_id": client_id})

    @extend_schema(
        request={
            "application/json": {
                "type": "object",
                "properties": {"id_token": {"type": "string"}, "device_name": {"type": "string"}},
            }
        },
        responses={200: {"type": "object", "properties": {"token": {"type": "string"}}}},
    )
    def post(self, request):
        data = request.data if hasattr(request.data, "get") else {}
        raw = data.get("id_token")
        device_name = data.get("device_name")
        if not isinstance(device_name, str):
            device_name = ""
        try:
            token = sign_in_with_google_id_token(raw, device_name)
        except GoogleSignInNotConfigured as exc:
            return Response({"detail": exc.message}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except GoogleUnavailable as exc:
            return Response({"detail": exc.message}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except InvalidGoogleIdToken as exc:
            return Response({"detail": exc.message}, status=status.HTTP_401_UNAUTHORIZED)
        except (UnverifiedGoogleEmail, SignupClosed, AccountDisabled) as exc:
            return Response({"detail": exc.message}, status=status.HTTP_403_FORBIDDEN)
        except GoogleSignInError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"token": token})


class SignOutView(APIView):
    """Revoke the device token this request was made with. The Android app
    calls it on sign-out. A request made with the Settings → API token is a
    no-op: that token is shared with other clients and is only replaced from
    Settings."""

    @extend_schema(request=None, responses={204: None})
    def post(self, request):
        if isinstance(request.auth, DeviceToken):
            request.auth.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    """The signed-in caller's own identity. Accepts any valid API credential
    (API token, device token, OAuth bearer token including device-grant, or
    session)."""

    permission_classes = [IsAuthenticated, OAuthTokenHasTasksScope]

    @extend_schema(
        responses={
            200: {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "username": {"type": "string"},
                    "display_name": {"type": "string"},
                },
            }
        }
    )
    def get(self, request):
        return Response(
            {
                "id": request.user.pk,
                "username": request.user.username,
                "display_name": request.user.display_name,
            }
        )


class WhoAmIView(APIView):
    """Tells mcp_server which vtodo account an OAuth access token (from a
    remote MCP client) belongs to. mcp_server then calls the rest of this API
    with that same token. It never hands back a DRF API token: a short-lived,
    revocable OAuth grant must not turn into a permanent credential."""

    authentication_classes = [OAuth2Authentication]
    permission_classes = [IsAuthenticated, TokenHasScope, OAuthTokenForMcp]
    required_scopes = ["tasks"]

    def get(self, request):
        return Response({"user_id": request.user.pk, "username": request.user.username})
