"""Blocked by / Blocks in the task panel, and the Blocked chip on the card."""
import os

import pytest
from django.urls import reverse
from playwright.sync_api import expect

from apps.tasks.models import Task, TaskDependency
from apps.users.models import User


@pytest.fixture
def board(page, login, transactional_db):
    user = User.objects.create_user(display_name="Avery")
    design = Task.objects.create(user=user, title="Design the API", status="todo")
    build = Task.objects.create(user=user, title="Build the API", status="todo")
    login(user)
    page.goto(reverse("boards:board"))
    page.wait_for_function("() => window.htmx !== undefined")
    return {"page": page, "design": design, "build": build}


def _screenshot(page, name):
    # VTODO_SCREENSHOTS=<dir> keeps a picture of each step for review.
    folder = os.environ.get("VTODO_SCREENSHOTS")
    if folder:
        page.screenshot(path=os.path.join(folder, f"{name}.png"), full_page=True)


def test_add_and_remove_a_blocker_from_the_panel(board):
    page, design, build = board["page"], board["design"], board["build"]
    card = page.locator(f"article.task-card[data-task-id='{build.pk}']")
    expect(card.locator(".blocked-chip")).to_have_count(0)

    card.locator(".task-title-btn").click()
    section = page.locator("#task-dependencies")
    expect(section).to_be_visible()
    section.locator("input[name=task]").fill(f"#{design.pk} Design the API")
    with page.expect_response(lambda r: "/dependencies/" in r.url):
        section.get_by_role("button", name="Add").click()

    expect(section.locator(".dependency-link", has_text="Design the API")).to_be_visible()
    expect(card.locator(".blocked-chip")).to_have_text("Blocked")
    assert TaskDependency.objects.filter(blocker=design, blocked=build).exists()
    _screenshot(page, "panel-blocked-by")

    with page.expect_response(lambda r: "/dependencies/" in r.url):
        section.get_by_role("button", name=f"Remove link to #{design.pk}").click()
    expect(section.locator(".dependency-link")).to_have_count(0)
    expect(card.locator(".blocked-chip")).to_have_count(0)
    assert not TaskDependency.objects.exists()


def test_a_loop_is_explained_in_the_panel(board):
    page, design, build = board["page"], board["design"], board["build"]
    from apps.tasks.dependencies import add_dependency

    add_dependency(design, build, actor=None, source="web")
    page.reload()
    page.locator(f"article.task-card[data-task-id='{design.pk}'] .task-title-btn").click()
    section = page.locator("#task-dependencies")
    section.locator("input[name=task]").fill(str(build.pk))
    with page.expect_response(lambda r: "/dependencies/" in r.url):
        section.get_by_role("button", name="Add").click()

    expect(section.get_by_role("alert")).to_contain_text("loop")
    assert TaskDependency.objects.count() == 1
