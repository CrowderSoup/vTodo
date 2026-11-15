import importlib

import pytest
from django.apps import apps
from django.utils import timezone

from apps.boards.models import Board, Column
from apps.tasks.models import Task, TaskStatus
from apps.users.models import User
from apps.workspaces.services import ensure_personal_workspace

migration = importlib.import_module("apps.tasks.migrations.0018_fixed_statuses")


@pytest.mark.django_db
def test_custom_statuses_fold_into_the_fixed_four():
    user = User.objects.create_user()
    workspace = ensure_personal_workspace(user)
    TaskStatus.objects.create(user=user, workspace=workspace, name="Blocked", slug="blocked", order=4)
    TaskStatus.objects.create(user=user, workspace=workspace, name="Shipped", slug="shipped", order=5, is_done=True)
    TaskStatus.objects.filter(workspace=workspace, slug="todo").update(name="Next", order=7, color="#123456")
    TaskStatus.objects.filter(workspace=workspace, slug="in_progress").update(is_done=True)
    user.default_status = TaskStatus.objects.get(workspace=workspace, slug="blocked")
    user.save(update_fields=["default_status"])

    blocked = Task.objects.create(user=user, workspace=workspace, title="Waiting on parts", status="blocked", tags=["car"])
    shipped = Task.objects.create(user=user, workspace=workspace, title="Shipped it", status="shipped")
    reopenable = Task.objects.create(
        user=user, workspace=workspace, title="Done earlier", status="done",
        previous_status="blocked", completed_at=timezone.now(),
    )
    doing = Task.objects.create(
        user=user, workspace=workspace, title="Doing", status="in_progress", completed_at=timezone.now()
    )
    board, _ = Board.objects.get_or_create(workspace=workspace, defaults={"user": user})
    column = Column.objects.create(board=board, label="Stuck", filter_config={"statuses": ["blocked", "todo"]})

    migration.forwards(apps, None)

    statuses = list(TaskStatus.objects.filter(workspace=workspace).order_by("order"))
    assert [(s.name, s.slug, s.order, s.is_done) for s in statuses] == [
        ("Backlog", "backlog", 0, False),
        ("To Do", "todo", 1, False),
        ("In Progress", "in_progress", 2, False),
        ("Done", "done", 3, True),
    ]
    assert statuses[1].color == "#123456"

    blocked.refresh_from_db()
    assert (blocked.status, blocked.tags, blocked.completed_at) == ("todo", ["car", "blocked"], None)
    shipped.refresh_from_db()
    assert shipped.status == "done" and shipped.completed_at is not None
    reopenable.refresh_from_db()
    assert reopenable.previous_status == "todo"
    doing.refresh_from_db()
    assert doing.completed_at is None
    column.refresh_from_db()
    assert column.filter_config["statuses"] == ["todo"]
    user.refresh_from_db()
    assert user.default_status is None


@pytest.mark.django_db
def test_a_workspace_with_just_the_defaults_is_left_alone():
    user = User.objects.create_user()
    workspace = ensure_personal_workspace(user)
    task = Task.objects.create(user=user, workspace=workspace, title="Plain", status="backlog", tags=["x"])
    before = list(TaskStatus.objects.filter(workspace=workspace).values_list("pk", "slug", "order"))

    migration.forwards(apps, None)

    assert list(TaskStatus.objects.filter(workspace=workspace).values_list("pk", "slug", "order")) == before
    task.refresh_from_db()
    assert (task.status, task.tags) == ("backlog", ["x"])
