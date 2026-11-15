import json
import uuid
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.attachments.models import Attachment, PendingDeletion
from apps.boards.models import Board
from apps.tasks.models import Task, TaskActivity, TaskComment
from apps.tasks.moving import MoveError, move_to_workspace, target_workspace, writable_workspaces
from apps.users.models import User
from apps.workspaces.access import SESSION_KEY
from apps.workspaces.models import Membership
from apps.workspaces.services import create_shared_workspace, ensure_personal_workspace


@pytest.fixture
def avery():
    """Avery's setup: her personal workspace, and a private one for chores."""
    user = User.objects.create_user(username="avery", display_name="Avery")
    personal = ensure_personal_workspace(user)
    chores = create_shared_workspace(user=user, name="Chores")
    return {"user": user, "personal": personal, "chores": chores}


def _login(client, user, workspace):
    client.force_login(user)
    session = client.session
    session[SESSION_KEY] = workspace.pk
    session.save()
    return client


def _api(user, workspace):
    token, _ = Token.objects.get_or_create(user=user)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}", HTTP_X_WORKSPACE_ID=str(workspace.pk))
    return client


def _attach(task, name="photo.jpg"):
    return Attachment.objects.create(
        workspace=task.workspace,
        vupload_owner=f"workspace:{task.workspace_id}",
        task=task,
        file_id=uuid.uuid4(),
        original_name=name,
        content_type="image/jpeg",
        size=10,
    )


@pytest.mark.django_db
def test_a_task_moves_with_everything_attached(avery):
    user, personal, chores = avery["user"], avery["personal"], avery["chores"]
    task = Task.objects.create(
        user=user, workspace=personal, title="Clean gutters", status="in_progress",
        tags=["house"], notes="Ladder in the garage", due_date=timezone.localdate(),
        assignee=user, claimed_by=user, claim_expires_at=timezone.now() + timedelta(minutes=5),
    )
    TaskComment.objects.create(task=task, author=user, body="Started on the front")
    file = _attach(task)
    TaskActivity.objects.create(user=user, workspace=personal, task=task, task_pk=task.pk,
                                actor=user, source="web", action=TaskActivity.CREATED)
    Task.objects.create(user=user, workspace=chores, title="Already here", status="todo", order=4)

    moved = move_to_workspace(user, [task], chores, source="web")

    assert moved == [task]
    task.refresh_from_db()
    assert task.workspace_id == chores.pk
    assert (task.status, task.tags, task.notes) == ("in_progress", ["house"], "Ladder in the garage")
    assert task.assignee_id == user.pk  # she's in Chores too
    assert task.claimed_by is None and task.claim_expires_at is None
    assert task.order == 5
    assert task.comments.count() == 1
    file.refresh_from_db()
    assert file.workspace_id == chores.pk
    assert file.vupload_owner == f"workspace:{personal.pk}"
    history = TaskActivity.objects.filter(task_pk=task.pk)
    assert set(history.values_list("workspace_id", flat=True)) == {chores.pk}
    last = history.order_by("-pk").first()
    assert (last.field, last.old_value, last.new_value) == ("workspace", "Personal", "Chores")


@pytest.mark.django_db
def test_an_assignee_who_is_not_in_the_new_workspace_is_cleared(avery):
    user, chores = avery["user"], avery["chores"]
    aaron = User.objects.create_user(username="aaron", display_name="Aaron")
    family = create_shared_workspace(user=user, name="Family")
    Membership.objects.create(workspace=family, user=aaron, role=Membership.ROLE_MEMBER)
    task = Task.objects.create(user=user, workspace=family, title="Taxes", status="todo", assignee=aaron)

    move_to_workspace(user, [task], chores, source="web")

    task.refresh_from_db()
    assert task.assignee is None
    rows = TaskActivity.objects.filter(task_pk=task.pk, field="assignee")
    assert rows.get().old_value == "Aaron"


@pytest.mark.django_db
def test_you_can_only_move_where_you_can_add_tasks(avery):
    user = avery["user"]
    stranger_space = create_shared_workspace(user=User.objects.create_user(), name="Theirs")
    watching = create_shared_workspace(user=User.objects.create_user(), name="Read only")
    Membership.objects.create(workspace=watching, user=user, role=Membership.ROLE_VIEWER)

    with pytest.raises(MoveError) as missing:
        target_workspace(user, stranger_space.pk)
    assert missing.value.status == 404
    with pytest.raises(MoveError) as read_only:
        target_workspace(user, watching.pk)
    assert read_only.value.status == 403
    assert [w.name for w in writable_workspaces(user)] == ["Personal", "Chores"]

    theirs = Task.objects.create(user=watching.memberships.first().user, workspace=watching, title="Not yours")
    with pytest.raises(MoveError):
        move_to_workspace(user, [theirs], avery["chores"], source="web")


@pytest.mark.django_db
def test_moving_from_the_panel(client, avery):
    user, personal, chores = avery["user"], avery["personal"], avery["chores"]
    task = Task.objects.create(user=user, workspace=personal, title="Vacuum stairs", status="todo")
    _login(client, user, personal)

    panel = client.get(reverse("boards:task-panel", args=[task.pk])).content.decode()
    assert 'aria-label="Project"' in panel
    assert f'value="inbox:{chores.pk}"' in panel
    response = client.post(
        reverse("boards:task-workspace", args=[task.pk]),
        {"destination": f"inbox:{chores.pk}"},
        HTTP_HX_REQUEST="true",
        HTTP_HX_CURRENT_URL="http://testserver/list/",
    )

    assert response.status_code == 200
    assert "Moved to Chores" in response.content.decode()
    trigger = json.loads(response["HX-Trigger"])
    assert trigger["vtodoToast"] == "Moved 1 task to Chores · Inbox."
    assert trigger["vtodoTaskMoved"] is True
    task.refresh_from_db()
    assert task.workspace_id == chores.pk


@pytest.mark.django_db
def test_moving_several_from_the_list(client, avery):
    user, personal, chores = avery["user"], avery["personal"], avery["chores"]
    keep = Task.objects.create(user=user, workspace=personal, title="Stays", status="todo")
    picked = [Task.objects.create(user=user, workspace=personal, title=f"Chore {n}", status="todo") for n in range(3)]
    board = Board.objects.get(workspace=personal)
    _login(client, user, personal)

    page = client.get(reverse("list:list")).content.decode()
    assert 'id="bulk-move-form"' in page
    assert 'class="task-row-select"' in page
    response = client.post(
        reverse("list:move-workspace"),
        {"board_id": board.pk, "destination": f"inbox:{chores.pk}", "task_ids": [t.pk for t in picked]},
        HTTP_HX_REQUEST="true",
    )

    assert response.status_code == 200
    assert json.loads(response["HX-Trigger"])["vtodoToast"] == "Moved 3 tasks to Chores · Inbox."
    body = response.content.decode()
    assert "Stays" in body and "Chore 1" not in body
    assert Task.objects.filter(workspace=chores).count() == 3
    keep.refresh_from_db()
    assert keep.workspace_id == personal.pk


@pytest.mark.django_db
def test_the_list_can_file_into_projects_with_one_workspace(client):
    from apps.tasks.projects import create_project

    user = User.objects.create_user()
    personal = ensure_personal_workspace(user)
    cars = create_project(user=user, workspace=personal, name="Cars")
    Task.objects.create(user=user, workspace=personal, title="Lonely", status="todo")
    _login(client, user, personal)

    page = client.get(reverse("list:list")).content.decode()

    assert 'id="bulk-move-form"' in page
    assert "task-row-select" in page
    assert f'value="project:{cars.pk}"' in page


@pytest.mark.django_db
def test_moving_over_the_api(avery):
    user, personal, chores = avery["user"], avery["personal"], avery["chores"]
    tasks = [Task.objects.create(user=user, workspace=personal, title=f"API {n}", status="backlog") for n in range(2)]
    client = _api(user, personal)

    response = client.post(
        reverse("task-move-workspace"), {"ids": [t.pk for t in tasks], "workspace": chores.pk}, format="json"
    )

    assert response.status_code == 200
    assert response.json() == {"moved": [t.pk for t in tasks], "workspace": chores.pk, "project": None}
    assert Task.objects.filter(workspace=chores, status="backlog").count() == 2

    gone = client.post(reverse("task-move-workspace"), {"ids": [tasks[0].pk], "workspace": chores.pk}, format="json")
    assert gone.status_code == 404  # it's not in Personal any more
    bad = client.post(reverse("task-move-workspace"), {"ids": "1", "workspace": chores.pk}, format="json")
    assert bad.status_code == 400


@pytest.mark.django_db
def test_deleting_a_workspace_keeps_files_that_moved_away(avery):
    user, personal, chores = avery["user"], avery["personal"], avery["chores"]
    leaving = Task.objects.create(user=user, workspace=chores, title="Moves out", status="todo")
    staying = Task.objects.create(user=user, workspace=chores, title="Stays put", status="todo")
    moved_file = _attach(leaving, "moved.jpg")
    kept_file = _attach(staying, "kept.jpg")
    move_to_workspace(user, [leaving], personal, source="web")
    PendingDeletion.objects.all().delete()
    chores_id = chores.pk

    chores.delete()

    queued = set(PendingDeletion.objects.values_list("kind", "target"))
    assert (PendingDeletion.KIND_FILE, str(kept_file.file_id)) in queued
    assert (PendingDeletion.KIND_OWNER, f"workspace:{chores_id}") not in queued
    assert not any(target == str(moved_file.file_id) for _, target in queued)
    assert Attachment.objects.filter(pk=moved_file.pk).exists()


@pytest.mark.django_db
def test_deleting_a_workspace_with_nothing_moved_deletes_by_owner(avery):
    chores = avery["chores"]
    task = Task.objects.create(user=avery["user"], workspace=chores, title="Here", status="todo")
    _attach(task)
    PendingDeletion.objects.all().delete()
    chores_id = chores.pk

    chores.delete()

    assert list(PendingDeletion.objects.values_list("kind", "target")) == [
        (PendingDeletion.KIND_OWNER, f"workspace:{chores_id}")
    ]
