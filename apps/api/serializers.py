from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.tasks.claims import assignable_users
from apps.tasks.models import Project, Task, TaskActivity, TaskComment, TaskField, TaskStatus
from apps.users.models import User
from apps.workspaces.models import Membership


def _name(user):
    if user is None:
        return None
    return user.display_name or user.username


class TaskStatusSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskStatus
        fields = ["id", "name", "slug", "order", "color", "is_done"]
        # Every workspace has the same four statuses; only the color changes.
        read_only_fields = ["id", "name", "slug", "order", "is_done"]


class ProjectSerializer(serializers.ModelSerializer):
    """A project in the active workspace. A task with no project is in the
    workspace's Inbox."""

    color = serializers.ChoiceField(choices=Project.COLOR_CHOICES, required=False)
    open_tasks = serializers.SerializerMethodField()

    class Meta:
        model = Project
        fields = ["id", "name", "color", "is_archived", "open_tasks", "created_at"]
        read_only_fields = ["id", "open_tasks", "created_at"]

    def get_open_tasks(self, obj) -> int:
        counts = self.context.get("open_counts")
        if counts is None:
            return obj.tasks.open().count()
        return counts.get((obj.workspace_id, obj.pk), 0)


class TaskCommentSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskComment
        fields = ["id", "task", "author", "body", "created_at"]
        read_only_fields = ["author", "created_at"]


class TaskFieldSerializer(serializers.ModelSerializer):
    """A custom field in the active workspace. Tasks carry its value under
    its name in `custom_fields`."""

    options = serializers.SerializerMethodField()

    class Meta:
        model = TaskField
        fields = ["id", "name", "kind", "options", "ask_reason", "order"]
        read_only_fields = fields

    def get_options(self, obj) -> list[dict]:
        """A choice field's options; for a person field, who it can name (by
        the name `custom_fields` takes), so a client can offer them."""
        if obj.kind == TaskField.PERSON:
            from apps.tasks.fields import person_name

            people = self.context.setdefault("field_people", {})
            if obj.workspace_id not in people:
                people[obj.workspace_id] = [
                    {"label": person_name(p), "color": ""} for p in assignable_users(obj.workspace)
                ]
            return people[obj.workspace_id]
        return [{"label": o["label"], "color": o.get("color", "")} for o in obj.options]


class TaskLinkSerializer(serializers.Serializer):
    """Another task on one side of a dependency."""

    id = serializers.IntegerField()
    title = serializers.CharField()
    status = serializers.CharField()
    # Done or archived: it no longer blocks anything.
    is_done = serializers.BooleanField()


def _links(task, related, other):
    """task.<related> (TaskDependency rows) with the other task loaded: the
    prefetched rows on a list (TaskViewSet), else one query, kept for the
    rest of this serialization."""
    prefetched = getattr(task, "_prefetched_objects_cache", {})
    if related in prefetched:
        return prefetched[related]
    cache = task.__dict__.setdefault("_dependency_links", {})
    if related not in cache:
        cache[related] = list(getattr(task, related).select_related(other))
    return cache[related]


def task_link(task):
    from apps.tasks.dependencies import is_open

    return {"id": task.pk, "title": task.title, "status": task.status, "is_done": not is_open(task)}


class TaskSerializer(serializers.ModelSerializer):
    # Read: {field name: value} for the fields this task has set (an
    # option's label, a person's name). Write: {field name: value}; null or
    # "" clears one. Fields left out are kept. See apps/tasks/fields.py.
    custom_fields = serializers.DictField(
        child=serializers.JSONField(allow_null=True), required=False, write_only=True
    )
    # Read: {field name: why}, for fields that ask why (Waiting on). Write:
    # the reason for a value set in the same request; it's also posted as a
    # comment. Required when setting such a field.
    field_reasons = serializers.DictField(child=serializers.CharField(allow_blank=True), required=False, write_only=True)
    assignee = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.all(), allow_null=True, required=False
    )
    assignee_name = serializers.SerializerMethodField()
    # Null: the workspace's Inbox.
    project = serializers.PrimaryKeyRelatedField(
        queryset=Project.objects.all(), allow_null=True, required=False
    )
    project_name = serializers.SerializerMethodField()
    # Yours, by My work's rule (apps.tasks.selectors.mine_q). The phone
    # shows these by default.
    is_mine = serializers.SerializerMethodField()
    # Only a live claim is shown. A lapsed one reads as unclaimed.
    claimed_by = serializers.SerializerMethodField()
    claimed_by_name = serializers.SerializerMethodField()
    claim_expires_at = serializers.SerializerMethodField()
    # Dependencies, read-only here: change them with
    # /tasks/{id}/blocked-by/ and /tasks/{id}/blocks/.
    blocked_by = serializers.SerializerMethodField()
    blocks = serializers.SerializerMethodField()
    # Blocked by a task that isn't done or archived yet.
    is_blocked = serializers.SerializerMethodField()

    class Meta:
        model = Task
        fields = [
            "id",
            "title",
            "notes",
            "status",
            "order",
            "due_date",
            "due_time",
            "duration_minutes",
            "tags",
            "is_archived",
            "project",
            "project_name",
            "assignee",
            "assignee_name",
            "is_mine",
            "claimed_by",
            "claimed_by_name",
            "claim_expires_at",
            "blocked_by",
            "blocks",
            "is_blocked",
            "recurrence_days",
            "recurrence_from",
            "custom_fields",
            "field_reasons",
            "created_at",
            "updated_at",
            "completed_at",
        ]
        read_only_fields = ["created_at", "updated_at", "completed_at"]

    def to_representation(self, instance):
        from apps.tasks.fields import reasons_by_name, values_by_name

        data = super().to_representation(instance)
        data["custom_fields"] = values_by_name(instance)
        data["field_reasons"] = reasons_by_name(instance)
        return data

    def validate_assignee(self, value):
        if value is None:
            return value
        if self.instance is not None:
            workspace = self.instance.workspace
        else:
            workspace = self.context["request"].active_workspace
        if not assignable_users(workspace).filter(pk=value.pk).exists():
            raise serializers.ValidationError(
                "Assign someone who can change this workspace's tasks, or one of their agents."
            )
        return value

    def validate_project(self, value):
        if value is None:
            return value
        if self.instance is not None:
            workspace_id = self.instance.workspace_id
            current = self.instance.project_id
        else:
            workspace_id = self.context["request"].active_workspace.pk
            current = None
        if value.workspace_id != workspace_id:
            raise serializers.ValidationError("Pick a project in this task's workspace.")
        if value.is_archived and value.pk != current:
            raise serializers.ValidationError("That project is archived.")
        return value

    def get_is_mine(self, obj) -> bool:
        annotated = getattr(obj, "is_mine", None)
        if annotated is not None:
            return bool(annotated)
        from apps.tasks.selectors import mine_q

        request = self.context.get("request")
        if request is None or obj.pk is None:
            return False
        return Task.objects.filter(pk=obj.pk).filter(mine_q(request.user, [obj.workspace_id])).exists()

    def get_project_name(self, obj) -> str | None:
        return obj.project.name if obj.project_id else None

    def get_assignee_name(self, obj) -> str | None:
        return _name(obj.assignee)

    @extend_schema_field(TaskLinkSerializer(many=True))
    def get_blocked_by(self, obj):
        if obj.pk is None:
            return []
        return [task_link(d.blocker) for d in _links(obj, "blocked_by_links", "blocker")]

    @extend_schema_field(TaskLinkSerializer(many=True))
    def get_blocks(self, obj):
        if obj.pk is None:
            return []
        return [task_link(d.blocked) for d in _links(obj, "blocks_links", "blocked")]

    def get_is_blocked(self, obj) -> bool:
        if obj.pk is None:
            return False
        from apps.tasks.dependencies import is_open

        return any(is_open(d.blocker) for d in _links(obj, "blocked_by_links", "blocker"))

    def _live_claim(self, obj):
        return obj.active_claim_holder_id() is not None

    def get_claimed_by(self, obj) -> int | None:
        return obj.claimed_by_id if self._live_claim(obj) else None

    def get_claimed_by_name(self, obj) -> str | None:
        return _name(obj.claimed_by) if self._live_claim(obj) else None

    @extend_schema_field(OpenApiTypes.DATETIME)
    def get_claim_expires_at(self, obj):
        if not self._live_claim(obj):
            return None
        return serializers.DateTimeField().to_representation(obj.claim_expires_at)


class TaskActivitySerializer(serializers.ModelSerializer):
    task = serializers.IntegerField(source="task_pk", read_only=True)
    # What changed, readably: a custom field's name for "field:<id>".
    field_label = serializers.CharField(read_only=True)
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = TaskActivity
        fields = [
            "id", "task", "actor", "actor_name", "source", "action",
            "field", "field_label", "old_value", "new_value", "created_at",
        ]
        read_only_fields = fields

    def get_actor_name(self, obj):
        return _name(obj.actor)


class WorkspaceMembershipSerializer(serializers.ModelSerializer):
    """One of the caller's workspaces, seen through their membership."""

    id = serializers.IntegerField(source="workspace_id", read_only=True)
    name = serializers.CharField(source="workspace.name", read_only=True)
    kind = serializers.CharField(source="workspace.kind", read_only=True)
    can_write = serializers.SerializerMethodField()
    can_admin = serializers.SerializerMethodField()

    class Meta:
        model = Membership
        fields = ["id", "name", "kind", "role", "can_write", "can_admin"]
        read_only_fields = fields

    def get_can_write(self, obj) -> bool:
        return obj.can_write()

    def get_can_admin(self, obj) -> bool:
        return obj.can_admin()


class AssigneeSerializer(serializers.ModelSerializer):
    """Someone a task in the active workspace can be assigned to."""

    name = serializers.SerializerMethodField()
    parent = serializers.IntegerField(source="parent_id", read_only=True)

    class Meta:
        model = User
        fields = ["id", "name", "kind", "parent"]
        read_only_fields = fields

    def get_name(self, obj) -> str:
        return _name(obj)


class AttachmentSerializer(serializers.ModelSerializer):
    filename = serializers.CharField(source="original_name", read_only=True)
    uploaded_by_name = serializers.SerializerMethodField()
    download_url = serializers.SerializerMethodField()

    class Meta:
        from apps.attachments.models import Attachment

        model = Attachment
        fields = [
            "id", "task", "comment", "filename", "content_type", "size", "is_image",
            "uploaded_by", "uploaded_by_name", "created_at", "download_url",
        ]
        read_only_fields = fields

    def get_uploaded_by_name(self, obj):
        user = obj.uploaded_by
        return (user.display_name or user.username) if user else None

    def get_download_url(self, obj):
        """vTodo's download endpoint: it checks access, then redirects to a
        link that works for 5 minutes. Send the same auth header."""
        from django.urls import reverse

        path = reverse("attachment-download", args=[obj.pk])
        request = self.context.get("request")
        return request.build_absolute_uri(path) if request else path


class AttachmentStartSerializer(serializers.Serializer):
    filename = serializers.CharField(max_length=255)
    content_type = serializers.CharField(max_length=127, required=False, allow_blank=True, default="")
    size = serializers.IntegerField(min_value=0)


class AttachmentFinishSerializer(serializers.Serializer):
    file_id = serializers.UUIDField()
    comment = serializers.IntegerField(required=False, allow_null=True)
