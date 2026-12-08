import pytest
from django.urls import reverse
from django.utils import timezone

from apps.tasks.dependencies import add_dependency
from apps.tasks.models import Task, TaskDependency
from apps.users.models import User
from apps.workspaces.models import Membership
from apps.workspaces.services import create_shared_workspace

BLOCKED_CHIP = 'class="blocked-chip"'


@pytest.fixture
def avery(db):
    return User.objects.create_user(username="avery", display_name="Avery")


@pytest.fixture
def web(client, avery):
    client.force_login(avery)
    return client


def _task(user, title, **kwargs):
    return Task.objects.create(user=user, title=title, status="todo", **kwargs)


def _post(web, target, page=None, **data):
    headers = {"HX-Request": "true", "HX-Target": "task-panel-content"}
    if page:
        headers["HX-Current-URL"] = "http://testserver" + reverse(page)
    return web.post(reverse("boards:task-dependency", args=[target.pk]), data, headers=headers)


def test_panel_shows_both_sides(web, avery):
    design, build, ship = _task(avery, "Design"), _task(avery, "Build"), _task(avery, "Ship")
    add_dependency(design, build, actor=avery, source="web")
    add_dependency(build, ship, actor=avery, source="web")

    html = web.get(reverse("boards:task-panel", args=[build.pk])).content.decode()

    assert 'id="task-dependencies"' in html
    assert "Blocked by" in html and "Blocks" in html
    assert f"#{design.pk}</span> Design" in html
    assert f"#{ship.pk}</span> Ship" in html
    # The picker offers the other open tasks.
    assert f'<option value="#{design.pk} Design">' in html
    assert f'<option value="#{build.pk} Build">' not in html


def test_add_a_blocker_by_picker_value(web, avery):
    design, build = _task(avery, "Design"), _task(avery, "Build")

    response = _post(web, build, op="add", direction="blocked_by", task=f"#{design.pk} Design")

    assert response.status_code == 200
    assert TaskDependency.objects.filter(blocker=design, blocked=build).exists()
    html = response.content.decode()
    assert f"#{design.pk}</span> Design" in html
    # The board's lanes are redrawn, with Build's card now marked blocked.
    assert BLOCKED_CHIP in html
    assert "marked this blocked by" in html


def test_add_by_title_or_number(web, avery):
    design, build, ship = _task(avery, "Design"), _task(avery, "Build"), _task(avery, "Ship")

    _post(web, build, op="add", direction="blocks", task="ship")
    _post(web, build, op="add", direction="blocked_by", task=str(design.pk))

    assert set(TaskDependency.objects.values_list("blocker_id", "blocked_id")) == {
        (build.pk, ship.pk), (design.pk, build.pk),
    }


def test_a_refused_link_shows_why(web, avery):
    a, b = _task(avery, "A"), _task(avery, "B")
    add_dependency(a, b, actor=avery, source="web")

    response = _post(web, a, op="add", direction="blocked_by", task=f"#{b.pk}")

    html = response.content.decode()
    assert response.status_code == 200
    assert "would make a loop" in html
    assert f'value="#{b.pk}"' in html
    assert TaskDependency.objects.count() == 1


def test_an_unknown_task_shows_why(web, avery):
    task = _task(avery, "A")

    html = _post(web, task, op="add", direction="blocked_by", task="nothing like it").content.decode()

    assert "Pick a task in this workspace" in html
    assert not TaskDependency.objects.exists()


def test_remove_a_link(web, avery):
    a, b = _task(avery, "A"), _task(avery, "B")
    add_dependency(a, b, actor=avery, source="web")

    response = _post(web, b, op="remove", direction="blocked_by", task=str(a.pk))

    assert response.status_code == 200
    assert not TaskDependency.objects.exists()
    assert "removed the blocker" in response.content.decode()


def test_a_viewer_cant_change_links(client, avery):
    shared = create_shared_workspace(user=avery, name="Chores")
    viewer = User.objects.create_user(username="viewer")
    Membership.objects.create(workspace=shared, user=viewer, role=Membership.ROLE_VIEWER)
    a, b = _task(avery, "A", workspace=shared), _task(avery, "B", workspace=shared)
    client.force_login(viewer)
    session = client.session
    from apps.workspaces.access import SESSION_KEY

    session[SESSION_KEY] = shared.pk
    session.save()

    panel = client.get(reverse("boards:task-panel", args=[b.pk])).content.decode()
    response = _post(client, b, op="add", direction="blocked_by", task=str(a.pk))

    assert 'class="dependency-form"' not in panel
    assert response.status_code == 403
    assert not TaskDependency.objects.exists()


def test_board_list_and_my_work_mark_blocked_tasks(web, avery):
    # Due today, so My work draws them (Later only loads when opened).
    today = timezone.localdate()
    design, build = _task(avery, "Design", due_date=today), _task(avery, "Build", due_date=today)
    add_dependency(design, build, actor=avery, source="web")

    for page in ("boards:board", "list:list", "my_work:home"):
        html = web.get(reverse(page)).content.decode()
        assert html.count(BLOCKED_CHIP) == 1, page

    design.completed_at = timezone.now()
    design.status = "done"
    design.save()
    for page in ("boards:board", "list:list", "my_work:home"):
        assert BLOCKED_CHIP not in web.get(reverse(page)).content.decode(), page


def test_list_and_my_work_answer_with_their_own_page(web, avery):
    today = timezone.localdate()
    design, build = _task(avery, "Design", due_date=today), _task(avery, "Build", due_date=today)

    on_list = _post(web, build, page="list:list", op="add", direction="blocked_by", task=str(design.pk))
    on_my_work = _post(web, design, page="my_work:home", op="remove", direction="blocks", task=str(build.pk))

    assert on_list.status_code == 200 and BLOCKED_CHIP in on_list.content.decode()
    assert on_my_work.status_code == 200 and BLOCKED_CHIP not in on_my_work.content.decode()
    assert not TaskDependency.objects.exists()
