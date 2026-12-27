from datetime import date, datetime, timezone as dt_timezone
from unittest.mock import patch

import pytest
from django.urls import reverse
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.tasks.models import Task
from apps.users.models import User


@pytest.fixture
def api_client_for():
    def _make(user):
        token, _ = Token.objects.get_or_create(user=user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        return client

    return _make


@pytest.mark.django_db
def test_task_list_scoped_to_user(api_client_for):
    user = User.objects.create_user()
    other = User.objects.create_user()
    mine = Task.objects.create(user=user, title="Mine", status="todo")
    Task.objects.create(user=other, title="Theirs", status="todo")
    client = api_client_for(user)

    response = client.get(reverse("task-list"))

    titles = {t["title"] for t in response.data}
    assert titles == {mine.title}


@pytest.mark.django_db
def test_task_list_excludes_tags(api_client_for):
    user = User.objects.create_user()
    keep = Task.objects.create(user=user, title="Keep", status="todo", tags=["work"])
    Task.objects.create(user=user, title="Drop", status="todo", tags=["home"])
    client = api_client_for(user)

    response = client.get(reverse("task-list"), {"exclude_tags": "home"})

    titles = {t["title"] for t in response.data}
    assert titles == {"Keep"}
    assert keep.title in titles


@pytest.mark.django_db
def test_task_patch_can_set_is_archived(api_client_for):
    user = User.objects.create_user()
    task = Task.objects.create(user=user, title="Stale", status="done")
    client = api_client_for(user)

    response = client.patch(reverse("task-detail", kwargs={"pk": task.pk}), {"is_archived": True})

    assert response.status_code == 200
    task.refresh_from_db()
    assert task.is_archived is True


@pytest.mark.django_db
def test_task_patch_can_set_calendar_and_recurrence_fields(api_client_for):
    user = User.objects.create_user()
    task = Task.objects.create(user=user, title="Standup", status="todo", due_date="2026-01-01")
    client = api_client_for(user)

    response = client.patch(
        reverse("task-detail", kwargs={"pk": task.pk}),
        {
            "due_time": "09:30",
            "duration_minutes": 15,
            "recurrence_days": 1,
            "recurrence_from": "due_date",
        },
    )

    assert response.status_code == 200
    task.refresh_from_db()
    assert str(task.due_time) == "09:30:00"
    assert task.duration_minutes == 15
    assert task.recurrence_days == 1
    assert task.recurrence_from == "due_date"


@pytest.mark.django_db
def test_task_patch_rejects_invalid_recurrence_from(api_client_for):
    user = User.objects.create_user()
    task = Task.objects.create(user=user, title="Standup", status="todo")
    client = api_client_for(user)

    response = client.patch(
        reverse("task-detail", kwargs={"pk": task.pk}), {"recurrence_from": "next_tuesday"}
    )

    assert response.status_code == 400


@pytest.mark.django_db
def test_task_reorder_updates_order(api_client_for):
    user = User.objects.create_user()
    a = Task.objects.create(user=user, title="A", status="todo", order=0)
    b = Task.objects.create(user=user, title="B", status="todo", order=1)
    client = api_client_for(user)

    response = client.post(reverse("task-reorder"), {"order": [b.pk, a.pk]}, format="json")

    assert response.status_code == 204
    a.refresh_from_db()
    b.refresh_from_db()
    assert b.order == 0
    assert a.order == 1


@pytest.mark.django_db
def test_task_reorder_ignores_tasks_not_visible_to_user(api_client_for):
    user = User.objects.create_user()
    other = User.objects.create_user()
    mine = Task.objects.create(user=user, title="Mine", status="todo", order=0)
    theirs = Task.objects.create(user=other, title="Theirs", status="todo", order=0)
    client = api_client_for(user)

    response = client.post(reverse("task-reorder"), {"order": [mine.pk, theirs.pk]}, format="json")

    assert response.status_code == 204
    theirs.refresh_from_db()
    assert theirs.order == 0


@pytest.mark.django_db
def test_statuses_are_fixed_over_the_api(api_client_for):
    from apps.tasks.models import TaskStatus

    user = User.objects.create_user()
    client = api_client_for(user)

    assert client.post(reverse("taskstatus-list"), {"name": "Blocked"}, format="json").status_code == 405
    assert client.delete(reverse("taskstatus-detail", args=["todo"])).status_code == 405
    response = client.patch(
        reverse("taskstatus-detail", args=["todo"]),
        {"name": "Next", "is_done": True, "order": 9, "color": "#ff0000"},
        format="json",
    )

    assert response.status_code == 200
    todo = TaskStatus.objects.get(user=user, slug="todo")
    assert (todo.name, todo.is_done, todo.order, todo.color) == ("To Do", False, 1, "#ff0000")
    assert list(TaskStatus.objects.filter(user=user).values_list("slug", flat=True)) == [
        "backlog", "todo", "in_progress", "done",
    ]


@pytest.mark.django_db
def test_move_action_records_prior_status_on_completion(api_client_for):
    user = User.objects.create_user()
    task = Task.objects.create(user=user, title="In flight", status="in_progress")
    client = api_client_for(user)

    response = client.post(reverse("task-move", kwargs={"pk": task.pk}), {"new_status": "done"})

    assert response.status_code == 200
    task.refresh_from_db()
    assert task.status == "done"
    assert task.previous_status == "in_progress"


@pytest.mark.django_db
def test_move_action_restores_prior_status_on_reopen(api_client_for):
    user = User.objects.create_user()
    task = Task.objects.create(user=user, title="In flight", status="in_progress")
    client = api_client_for(user)
    client.post(reverse("task-move", kwargs={"pk": task.pk}), {"new_status": "done"})

    response = client.post(reverse("task-move", kwargs={"pk": task.pk}), {"new_status": "in_progress"})

    assert response.status_code == 200
    task.refresh_from_db()
    assert task.status == "in_progress"
    assert task.completed_at is None
    assert task.previous_status == ""


@pytest.mark.django_db
def test_task_patch_status_done_completes_and_spawns_recurrence(api_client_for):
    user = User.objects.create_user()
    task = Task.objects.create(
        user=user,
        title="Stretch",
        status="in_progress",
        due_date="2026-01-01",
        recurrence_days=1,
    )
    client = api_client_for(user)

    response = client.patch(reverse("task-detail", kwargs={"pk": task.pk}), {"status": "done"})

    assert response.status_code == 200
    task.refresh_from_db()
    assert task.status == "done"
    assert task.completed_at is not None
    assert task.previous_status == "in_progress"
    assert Task.objects.filter(user=user, title="Stretch", completed_at__isnull=True).count() == 1


@pytest.mark.django_db
def test_task_patch_status_with_other_fields_saves_both(api_client_for):
    user = User.objects.create_user()
    task = Task.objects.create(user=user, title="Draft", status="todo")
    client = api_client_for(user)

    response = client.patch(
        reverse("task-detail", kwargs={"pk": task.pk}), {"status": "done", "title": "Final"}
    )

    assert response.status_code == 200
    task.refresh_from_db()
    assert task.title == "Final"
    assert task.status == "done"
    assert task.completed_at is not None


@pytest.mark.django_db
def test_task_patch_rejects_unknown_status(api_client_for):
    user = User.objects.create_user()
    task = Task.objects.create(user=user, title="Draft", status="todo")
    client = api_client_for(user)

    response = client.patch(
        reverse("task-detail", kwargs={"pk": task.pk}), {"status": "nope", "title": "Changed"}
    )

    assert response.status_code == 400
    task.refresh_from_db()
    assert task.status == "todo"
    assert task.title == "Draft"  # nothing saved when the status is rejected


@pytest.mark.django_db
def test_status_list_scoped_to_user(api_client_for):
    from apps.tasks.models import TaskStatus

    user = User.objects.create_user()
    other = User.objects.create_user()
    TaskStatus.objects.create(user=user, name="Review", slug="review")
    TaskStatus.objects.create(user=other, name="Other's status", slug="others-status")
    client = api_client_for(user)

    response = client.get(reverse("taskstatus-list"))

    slugs = {s["slug"] for s in response.data}
    assert "review" in slugs
    assert "others-status" not in slugs


@pytest.mark.django_db
def test_task_create_without_status_starts_in_todo(api_client_for):
    user = User.objects.create_user()
    client = api_client_for(user)

    response = client.post(reverse("task-list"), {"title": "From the phone"}, format="json")

    assert response.status_code == 201
    assert response.data["status"] == "todo"


@pytest.mark.django_db
def test_task_create_keeps_an_explicit_status(api_client_for):
    user = User.objects.create_user()
    client = api_client_for(user)

    response = client.post(reverse("task-list"), {"title": "Explicit", "status": "done"}, format="json")

    assert response.status_code == 201
    assert response.data["status"] == "done"


@pytest.mark.django_db
def test_task_list_open_returns_only_tasks_still_to_do(api_client_for):
    from django.utils import timezone

    user = User.objects.create_user()
    other = User.objects.create_user()
    todo = Task.objects.create(user=user, title="Todo", status="todo")
    backlog = Task.objects.create(user=user, title="Backlog", status="backlog")
    Task.objects.create(user=user, title="Archived", status="todo", is_archived=True)
    Task.objects.create(user=user, title="Completed", status="todo", completed_at=timezone.now())
    Task.objects.create(user=user, title="In done, never moved", status="done")
    Task.objects.create(user=other, title="Theirs", status="todo")
    client = api_client_for(user)

    open_ids = {t["id"] for t in client.get(reverse("task-list"), {"open": "true"}).data}
    all_ids = {t["id"] for t in client.get(reverse("task-list")).data}

    assert open_ids == {todo.pk, backlog.pk}
    assert len(all_ids) == 5


@pytest.mark.django_db
def test_task_list_open_uses_the_users_own_done_statuses(api_client_for):
    from apps.tasks.models import TaskStatus

    user = User.objects.create_user()
    other = User.objects.create_user()
    TaskStatus.objects.create(user=other, name="Todo means done here", slug="shipped", is_done=True)
    TaskStatus.objects.create(user=user, name="Shipped", slug="shipped", is_done=False)
    mine = Task.objects.create(user=user, title="Not done for me", status="shipped")
    client = api_client_for(user)

    open_ids = {t["id"] for t in client.get(reverse("task-list"), {"open": "1"}).data}

    assert open_ids == {mine.pk}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "zone, next_due",
    [
        ("America/Denver", date(2026, 1, 2)),
        ("UTC", date(2026, 1, 3)),
        ("Not/AZone", date(2026, 1, 3)),  # falls back to the active zone, UTC
    ],
)
@pytest.mark.parametrize("via", ["patch", "move"])
def test_completing_over_the_api_repeats_from_the_users_local_date(
    api_client_for, via, zone, next_due
):
    """TimezoneMiddleware runs before a token is checked, so nothing has
    activated the user's zone. 8pm on Jan 1 in Denver is already Jan 2 in UTC."""
    user = User.objects.create_user(timezone=zone)
    task = Task.objects.create(user=user, title="Dishes", status="todo", recurrence_days=1)
    client = api_client_for(user)

    with patch(
        "apps.tasks.selectors.timezone.now",
        return_value=datetime(2026, 1, 2, 3, 0, tzinfo=dt_timezone.utc),
    ):
        if via == "patch":
            response = client.patch(
                reverse("task-detail", kwargs={"pk": task.pk}), {"status": "done"}
            )
        else:
            response = client.post(
                reverse("task-move", kwargs={"pk": task.pk}), {"new_status": "done"}
            )

    assert response.status_code == 200
    spawned = Task.objects.get(user=user, title="Dishes", completed_at__isnull=True)
    assert spawned.due_date == next_due
