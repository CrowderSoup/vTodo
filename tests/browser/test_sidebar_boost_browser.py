"""The sidebar is hx-boost: a click swaps in the next page's body without
reloading the page, and the page works as if it had loaded fresh."""
import re

import pytest
from django.urls import reverse
from playwright.sync_api import expect

from apps.tasks import lifecycle
from apps.tasks.models import Task, TaskStatus
from apps.users.models import User

pytestmark = pytest.mark.browser


@pytest.fixture
def user(transactional_db):
    user = User.objects.create_user()
    for title in ("Release notes", "Stay put"):
        task = Task.objects.create(user=user, title=title, status="todo")
        lifecycle.start(task)
    return user


def _start(page, login, user, name):
    login(user)
    page.goto(reverse(name))
    page.wait_for_function("() => window.htmx !== undefined")
    # Gone if the page reloads; kept by a boosted swap.
    page.evaluate("() => { window.stillHere = true; }")


def test_a_sidebar_click_swaps_the_page_in_without_a_reload(page, login, user):
    _start(page, login, user, "my_work:home")
    expect(page.locator("body")).to_have_class(re.compile(r"\bpage-my-work\b"))

    page.locator("#sidebar").get_by_role("link", name="Calendar").click()

    expect(page).to_have_url(re.compile(r"/calendar/"))
    expect(page.locator("body")).to_have_class(re.compile(r"\bpage-calendar\b"))
    expect(page.locator("body")).not_to_have_class(re.compile(r"\bpage-my-work\b"))
    expect(page).to_have_title(re.compile("Calendar"))
    assert page.evaluate("() => window.stillHere === true")


def test_a_redirecting_link_lands_on_its_page_and_the_panel_still_opens(page, login, user):
    _start(page, login, user, "my_work:home")

    # The workspace link redirects to the view you used last (the List).
    page.locator("#sidebar .project-group-link").first.click()

    expect(page).to_have_url(re.compile(r"/list/"))
    expect(page.locator("body")).to_have_class(re.compile(r"\bpage-list\b"))
    assert page.evaluate("() => window.stillHere === true")
    page.get_by_role("button", name="Release notes", exact=True).click()
    expect(page.locator("#task-panel")).to_have_class(re.compile(r"\bopen\b"))


def test_dragging_a_card_after_a_boosted_click_still_moves_it(page, login, user):
    _start(page, login, user, "my_work:home")
    page.locator("#sidebar .project-group-link").first.click()
    expect(page).to_have_url(re.compile(r"/list/"))
    page.goto(reverse("boards:board"))
    page.wait_for_function("() => window.htmx !== undefined")
    in_progress = TaskStatus.objects.get(user=user, slug="in_progress")

    card = page.locator("article.task-card", has_text="Release notes")
    with page.expect_response(lambda response: response.url.endswith("/move/") and response.ok):
        card.drag_to(page.locator(f'[id="col-tasks-status:{in_progress.pk}"]'))

    expect(page.locator(f"#lane-status-{in_progress.pk}")).to_contain_text("Release notes")
    # The drop's request aims at body with swap "none": the page stays the Board.
    expect(page.locator("body")).to_have_class(re.compile(r"\bpage-board\b"))


def test_a_sidebar_click_reloads_when_head_assets_changed_after_a_deploy(page, login, user):
    _start(page, login, user, "my_work:home")

    # Simulate a deploy that shipped a newly hashed app.css while this tab was open.
    def serve_new_asset_hash(route):
        response = route.fetch()
        body = response.text().replace("app.css", "app.deadbeef1234.css")
        route.fulfill(response=response, body=body)

    page.route("**/calendar/**", serve_new_asset_hash, times=1)
    page.locator("#sidebar").get_by_role("link", name="Calendar").click()

    expect(page).to_have_url(re.compile(r"/calendar/"))
    expect(page.locator("body")).to_have_class(re.compile(r"\bpage-calendar\b"))
    # The full reload cleared the marker that a boosted swap would have kept.
    assert page.evaluate("() => window.stillHere === undefined")


def test_loading_the_lazy_editor_does_not_force_a_reload_on_the_next_click(page, login, user):
    _start(page, login, user, "list:list")

    # Opening the task panel injects vsuite-editor.js into document.head.
    page.get_by_role("button", name="Release notes", exact=True).click()
    expect(page.locator("#task-panel")).to_have_class(re.compile(r"\bopen\b"))
    page.wait_for_function("() => !!document.head.querySelector('script[src*=\"vsuite-editor\"]')")

    page.locator("#sidebar").get_by_role("link", name="Calendar").click()

    expect(page).to_have_url(re.compile(r"/calendar/"))
    expect(page.locator("body")).to_have_class(re.compile(r"\bpage-calendar\b"))
    assert page.evaluate("() => window.stillHere === true")
