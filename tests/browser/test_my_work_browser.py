"""My work in a real browser: section order, collapsing, and keeping collapsed
sections collapsed across htmx list updates."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import expect

from apps.tasks.models import Task
from apps.users.models import User
from apps.workspaces.services import ensure_personal_workspace


@pytest.fixture
def my_work_page(page, login, transactional_db):
    user = User.objects.create_user(username="avery", display_name="Avery")
    personal = ensure_personal_workspace(user)
    today = timezone.localdate()
    Task.objects.create(user=user, workspace=personal, title="Late task", due_date=today - timedelta(days=1))
    Task.objects.create(user=user, workspace=personal, title="Today task", due_date=today)
    Task.objects.create(user=user, workspace=personal, title="Doing task", status="in_progress")
    Task.objects.create(user=user, workspace=personal, title="Soon task", due_date=today + timedelta(days=3))
    Task.objects.create(user=user, workspace=personal, title="Later task")
    login(user)
    page.goto(reverse("my_work:home"))
    page.wait_for_function("() => window.htmx !== undefined")
    return page


def test_my_work_order_and_collapsible_sections(my_work_page):
    page = my_work_page

    # In progress sits between Today and Next 7 days.
    expect(page.locator("#my-work-list .list-group-label")).to_have_text(
        ["Overdue", "Today", "In progress", "Next 7 days", "Later"]
    )

    # Every group is a <details>; the near groups start open and Later starts closed.
    for key in ("overdue", "today", "doing", "upcoming"):
        expect(page.locator(f'details[data-my-work-group="{key}"]')).to_have_attribute("open", "")
    expect(page.locator('details[data-lazy-group="later"]')).not_to_have_attribute("open", "")

    # Adjacent <details> groups should not pick up oat.css's -1px accordion overlap.
    margins = page.locator("#my-work-list details.list-group").evaluate_all(
        "els => els.map(el => getComputedStyle(el).marginTop)"
    )
    assert all(margin == "0px" for margin in margins)

    # Clicking a section heading collapses it, and clicking again reopens it.
    doing = page.locator('details[data-my-work-group="doing"]')
    doing.locator("summary").click()
    expect(doing).not_to_have_attribute("open", "")
    expect(doing.locator(".task-row-title")).to_be_hidden()

    doing.locator("summary").click()
    expect(doing).to_have_attribute("open", "")
    expect(doing.locator(".task-row-title")).to_be_visible()


def test_collapsed_sections_stay_collapsed_after_completing_a_task(my_work_page):
    page = my_work_page

    upcoming = page.locator('details[data-my-work-group="upcoming"]')
    upcoming.locator("summary").click()
    expect(upcoming).not_to_have_attribute("open", "")

    later = page.locator('details[data-lazy-group="later"]')
    later.locator("summary").click()
    expect(later.locator(".task-row-title")).to_have_text(["Later task"])

    # Completing a task redraws #my-work-list out of band; collapsed sections
    # stay collapsed and Later stays open.
    page.get_by_label("Mark “Today task” complete").click()

    expect(page.locator("#my-work-list .list-group-label")).to_have_text(
        ["Overdue", "In progress", "Next 7 days", "Later"]
    )
    expect(page.locator('details[data-my-work-group="upcoming"]')).not_to_have_attribute("open", "")
    expect(page.locator('details[data-my-work-group="doing"]')).to_have_attribute("open", "")
    expect(page.locator('details[data-lazy-group="later"]')).to_have_attribute("open", "")
    expect(page.locator('details[data-lazy-group="later"] .task-row-title')).to_have_text(["Later task"])
