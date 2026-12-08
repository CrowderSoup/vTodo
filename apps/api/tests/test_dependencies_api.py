import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.tasks.dependencies import add_dependency
from apps.tasks.models import Task, TaskActivity, TaskDependency
from apps.users.models import User
from apps.workspaces.models import Membership
from apps.workspaces.services import create_shared_workspace, ensure_personal_workspace


@pytest.fixture
def avery(db):
    user = User.objects.create_user(username="avery")
    ensure_personal_workspace(user)
    return user


def _api(user, workspace=None):
    token, _ = Token.objects.get_or_create(user=user)
    client = APIClient()
    headers = {"HTTP_AUTHORIZATION": f"Token {token.key}"}
    if workspace is not None:
        headers["HTTP_X_WORKSPACE_ID"] = str(workspace.pk)
    client.credentials(**headers)
    return client


def _task(user, title, **kwargs):
    return Task.objects.create(user=user, title=title, status="todo", **kwargs)


def test_add_a_blocker(avery):
    design, build = _task(avery, "Design"), _task(avery, "Build")

    response = _api(avery).post(reverse("task-blocked-by", args=[build.pk]), {"task": design.pk}, format="json")

    assert response.status_code == 201
    assert response.data["id"] == build.pk
    assert response.data["blocked_by"] == [{"id": design.pk, "title": "Design", "status": "todo", "is_done": False}]
    assert response.data["blocks"] == []
    assert response.data["is_blocked"] is True
    assert TaskDependency.objects.filter(blocker=design, blocked=build).exists()
    assert TaskActivity.objects.filter(task_pk=build.pk, action="linked", source="api").exists()


def test_add_a_task_this_one_blocks_and_remove_it(avery):
    design, build = _task(avery, "Design"), _task(avery, "Build")
    client = _api(avery)

    response = client.post(reverse("task-blocks", args=[design.pk]), {"task": f"#{build.pk}"}, format="json")
    assert response.status_code == 201
    assert [t["id"] for t in response.data["blocks"]] == [build.pk]
    assert response.data["is_blocked"] is False

    response = client.delete(reverse("task-blocks-remove", args=[design.pk, build.pk]))
    assert response.status_code == 200
    assert response.data["blocks"] == []
    assert not TaskDependency.objects.exists()

    response = client.delete(reverse("task-blocks-remove", args=[design.pk, build.pk]))
    assert response.status_code == 404


def test_remove_a_blocker(avery):
    design, build = _task(avery, "Design"), _task(avery, "Build")
    add_dependency(design, build, actor=avery, source="web")

    response = _api(avery).delete(reverse("task-blocked-by-remove", args=[build.pk, design.pk]))

    assert response.status_code == 200
    assert response.data["blocked_by"] == []
    assert response.data["is_blocked"] is False


def test_list_the_links(avery):
    design, build, ship = _task(avery, "Design"), _task(avery, "Build"), _task(avery, "Ship")
    add_dependency(design, build, actor=avery, source="web")
    add_dependency(build, ship, actor=avery, source="web")
    client = _api(avery)

    assert [t["id"] for t in client.get(reverse("task-blocked-by", args=[build.pk])).data] == [design.pk]
    assert [t["id"] for t in client.get(reverse("task-blocks", args=[build.pk])).data] == [ship.pk]

    detail = client.get(reverse("task-detail", args=[build.pk])).data
    assert [t["id"] for t in detail["blocked_by"]] == [design.pk]
    assert [t["id"] for t in detail["blocks"]] == [ship.pk]
    assert detail["is_blocked"] is True


def test_a_done_blocker_no_longer_blocks(avery):
    design, build = _task(avery, "Design"), _task(avery, "Build")
    add_dependency(design, build, actor=avery, source="web")
    client = _api(avery)

    client.post(reverse("task-move", args=[design.pk]), {"new_status": "done"}, format="json")

    detail = client.get(reverse("task-detail", args=[build.pk])).data
    assert detail["blocked_by"][0]["is_done"] is True
    assert detail["is_blocked"] is False


@pytest.mark.parametrize("body, message", [
    ({}, "A task id."),
    ({"task": "soon"}, "A task id."),
    ({"task": True}, "A task id."),
    ({"task": 999999}, "No task #999999"),
])
def test_bad_task_ids(avery, body, message):
    build = _task(avery, "Build")

    response = _api(avery).post(reverse("task-blocked-by", args=[build.pk]), body, format="json")

    assert response.status_code == 400
    assert message in str(response.data)


def test_rules_are_enforced(avery):
    a, b, c = _task(avery, "A"), _task(avery, "B"), _task(avery, "C")
    client = _api(avery)
    url = lambda task: reverse("task-blocks", args=[task.pk])  # noqa: E731

    assert client.post(url(a), {"task": b.pk}, format="json").status_code == 201
    assert client.post(url(b), {"task": c.pk}, format="json").status_code == 201

    itself = client.post(url(a), {"task": a.pk}, format="json")
    twice = client.post(url(a), {"task": b.pk}, format="json")
    loop = client.post(url(c), {"task": a.pk}, format="json")

    assert (itself.status_code, twice.status_code, loop.status_code) == (400, 400, 400)
    assert "itself" in itself.data["detail"]
    assert "already blocks" in twice.data["detail"]
    assert "loop" in loop.data["detail"]
    assert TaskDependency.objects.count() == 2


def test_cant_link_to_a_task_in_another_workspace(avery):
    shared = create_shared_workspace(user=avery, name="Chores")
    here = _task(avery, "Here")
    there = _task(avery, "There", workspace=shared)

    response = _api(avery).post(reverse("task-blocked-by", args=[here.pk]), {"task": there.pk}, format="json")

    assert response.status_code == 400
    assert not TaskDependency.objects.exists()


def test_a_viewer_can_read_links_but_not_change_them(avery):
    shared = create_shared_workspace(user=avery, name="Chores")
    viewer = User.objects.create_user(username="viewer")
    Membership.objects.create(workspace=shared, user=viewer, role=Membership.ROLE_VIEWER)
    a, b = _task(avery, "A", workspace=shared), _task(avery, "B", workspace=shared)
    add_dependency(a, b, actor=avery, source="web")
    client = _api(viewer, shared)

    assert client.get(reverse("task-detail", args=[b.pk])).data["is_blocked"] is True
    assert client.post(reverse("task-blocks", args=[b.pk]), {"task": a.pk}, format="json").status_code == 403
    assert client.delete(reverse("task-blocked-by-remove", args=[b.pk, a.pk])).status_code == 403
    assert TaskDependency.objects.count() == 1


def test_the_task_list_carries_links_without_a_query_per_task(avery):
    client = _api(avery)
    root = _task(avery, "Root")

    def count_queries():
        with CaptureQueriesContext(connection) as ctx:
            response = client.get(reverse("task-list"), {"open": "true"})
        assert response.status_code == 200
        return len(ctx.captured_queries), response.data

    _task(avery, "Leaf 0")
    add_dependency(root, Task.objects.get(title="Leaf 0"), actor=avery, source="web")
    few, _ = count_queries()
    for n in range(1, 6):
        leaf = _task(avery, f"Leaf {n}")
        add_dependency(root, leaf, actor=avery, source="web")
    many, data = count_queries()

    assert many == few
    by_title = {t["title"]: t for t in data}
    assert len(by_title["Root"]["blocks"]) == 6
    assert all(by_title[f"Leaf {n}"]["is_blocked"] for n in range(6))


def test_a_new_task_has_no_links(avery):
    response = _api(avery).post(reverse("task-list"), {"title": "Fresh"}, format="json")

    assert response.status_code == 201
    assert (response.data["blocked_by"], response.data["blocks"], response.data["is_blocked"]) == ([], [], False)


def test_archived_blocker_reads_as_done(avery):
    design, build = _task(avery, "Design"), _task(avery, "Build")
    add_dependency(design, build, actor=avery, source="web")
    Task.objects.filter(pk=design.pk).update(is_archived=True, updated_at=timezone.now())

    detail = _api(avery).get(reverse("task-detail", args=[build.pk])).data

    assert detail["blocked_by"][0]["is_done"] is True
    assert detail["is_blocked"] is False
