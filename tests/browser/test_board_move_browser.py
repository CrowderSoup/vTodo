"""A board move redraws the lanes that changed and leaves the others in place."""
import pytest
from django.urls import reverse
from playwright.sync_api import expect

from apps.tasks.models import Task, TaskStatus


@pytest.fixture
def board_page(page, login, transactional_db):
    from apps.users.models import User

    user = User.objects.create_user()
    Task.objects.create(user=user, title="Release notes", status="todo")
    Task.objects.create(user=user, title="Stay put", status="in_progress")
    login(user)

    def open_board():
        page.goto(reverse("boards:board"))
        page.wait_for_function("() => window.htmx !== undefined")
        return page

    open_board.user = user
    return open_board


def test_mark_complete_leaves_an_unrelated_lane_in_place(board_page):
    user = board_page.user
    in_progress = TaskStatus.objects.get(user=user, slug="in_progress")
    done = TaskStatus.objects.get(user=user, slug="done")
    page = board_page()
    page.evaluate(
        "(id) => { window.untouchedLane = document.getElementById(id); }",
        f"lane-status-{in_progress.pk}",
    )

    card = page.locator("article.task-card", has_text="Release notes")
    with page.expect_response(lambda response: response.url.endswith("/move/") and response.ok):
        card.locator("[title='Mark complete']").click()

    todo = TaskStatus.objects.get(user=user, slug="todo")
    done_lane = page.locator(f"#lane-status-{done.pk}")
    expect(done_lane).to_contain_text("Release notes")
    expect(page.locator(f"#lane-status-{todo.pk}")).not_to_contain_text("Release notes")
    # The done lane grows its Archive button, and Display's Archive counts the task.
    expect(done_lane.get_by_role("button", name="Archive the done tasks")).to_be_visible()
    page.get_by_role("button", name="Display").click()
    expect(page.get_by_role("button", name="Archive done tasks 1")).to_be_visible()
    same_node = page.evaluate(
        "(id) => window.untouchedLane === document.getElementById(id)",
        f"lane-status-{in_progress.pk}",
    )
    assert same_node
    expect(page.locator(f"#lane-status-{in_progress.pk}")).to_contain_text("Stay put")


def test_drag_to_another_lane_leaves_an_unrelated_lane_in_place(board_page):
    user = board_page.user
    backlog = TaskStatus.objects.get(user=user, slug="backlog")
    in_progress = TaskStatus.objects.get(user=user, slug="in_progress")
    page = board_page()
    page.evaluate(
        "(id) => { window.untouchedLane = document.getElementById(id); }",
        f"lane-status-{backlog.pk}",
    )

    card = page.locator("article.task-card", has_text="Release notes")
    target = page.locator(f'[id="col-tasks-status:{in_progress.pk}"]')
    with page.expect_response(lambda response: response.url.endswith("/move/") and response.ok):
        card.drag_to(target)

    expect(page.locator(f"#lane-status-{in_progress.pk}")).to_contain_text("Release notes")
    expect(page.locator(f"#lane-status-{in_progress.pk}")).to_contain_text("Stay put")
    same_node = page.evaluate(
        "(id) => window.untouchedLane === document.getElementById(id)",
        f"lane-status-{backlog.pk}",
    )
    assert same_node


def test_columns_by_priority_and_dragging_between_them(board_page):
    from apps.tasks.models import TaskField

    user = board_page.user
    page = board_page()
    # Wide enough for all four Priority columns, so the drag stays on screen.
    page.set_viewport_size({"width": 1700, "height": 900})
    workspace = Task.objects.get(user=user, title="Release notes").workspace
    priority = TaskField.objects.get(workspace=workspace, name="Priority")
    critical = next(o["id"] for o in priority.options if o["label"] == "Critical")

    page.get_by_role("button", name="Display").click()
    with page.expect_response(lambda response: "/layout/" in response.url and response.ok):
        page.get_by_label("Columns").select_option(label="Priority")
    critical_lane = page.locator(f"#lane-field-{priority.pk}-{critical}")
    expect(critical_lane).to_contain_text("Critical")
    expect(page.locator(f"#lane-field-{priority.pk}-none")).to_contain_text("Release notes")
    page.keyboard.press("Escape")

    card = page.locator("article.task-card", has_text="Release notes")
    with page.expect_response(lambda response: response.url.endswith("/move/") and response.ok):
        card.drag_to(page.locator(f'[id="col-tasks-field:{priority.pk}:{critical}"]'))

    expect(critical_lane).to_contain_text("Release notes")
    task = Task.objects.get(user=user, title="Release notes")
    assert task.field_values == {priority.key: critical}
