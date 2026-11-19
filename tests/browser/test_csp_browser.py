"""Under the Content Security Policy the pages still work: nothing they load
or run is blocked, and the controls that used to be inline handlers (open,
close and complete in the task panel, the theme switch) still do their job."""
import re

import pytest
from django.urls import reverse
from playwright.sync_api import expect

from apps.tasks import lifecycle
from apps.tasks.models import Task
from apps.users.models import User


@pytest.fixture
def violations(page):
    found = []
    page.on("console", lambda msg: found.append(msg.text) if "Content Security Policy" in msg.text else None)
    return found


def test_nothing_is_blocked_and_the_panel_still_works(page, login, transactional_db, violations):
    user = User.objects.create_user()
    task = Task.objects.create(user=user, title="Water the plants", status="todo")
    lifecycle.start(task)
    login(user)

    for name in ("my_work:home", "list:list", "boards:board", "calendar:calendar", "users:settings"):
        page.goto(reverse(name))
        page.wait_for_function("() => window.htmx !== undefined")

    page.goto(reverse("boards:board"))
    page.wait_for_function("() => window.htmx !== undefined")
    panel = page.locator("#task-panel")

    page.get_by_role("button", name="Water the plants").click()
    expect(panel).to_have_class(re.compile(r"\bopen\b"))
    expect(page.locator(".vsuite-editor .cm-content").first).to_be_visible()  # the comment editor loaded
    page.locator("#task-panel-content [data-close-panel]").first.click()
    expect(panel).not_to_have_class(re.compile(r"\bopen\b"))

    page.get_by_role("button", name="Water the plants").click()
    expect(panel).to_have_class(re.compile(r"\bopen\b"))
    page.locator("#task-panel-content").get_by_role("button", name="Mark complete").click()
    expect(panel).not_to_have_class(re.compile(r"\bopen\b"))

    page.get_by_role("button", name="Account menu").click()
    page.get_by_role("button", name="Light").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")

    assert violations == []
