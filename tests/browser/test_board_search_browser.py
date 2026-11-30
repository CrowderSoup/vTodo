"""The board's Filter menu in a real browser: searching from its box, picking
several values for a filter, and the menu staying where it was while htmx
redraws the toolbar around it."""
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import expect

from apps.boards.models import Board
from apps.tasks.models import Task
from apps.users.models import User


@pytest.fixture
def board_page(page, login, transactional_db):
    user = User.objects.create_user()
    today = timezone.localdate()
    Task.objects.create(user=user, title="Release notes", status="todo", due_date=today)
    Task.objects.create(user=user, title="Groceries", status="todo", due_date=today - timedelta(days=2))
    Task.objects.create(user=user, title="Someday", status="todo")
    login(user)

    def open_board():
        page.goto(reverse("boards:board"))
        page.wait_for_function("() => window.htmx !== undefined")
        return page

    open_board.user = user
    return open_board


def cards(page):
    return page.locator("article.task-card .task-title-btn")


def menu(page):
    return page.locator("[data-filter-menu]")


def menu_box(page):
    return page.locator("[data-filter-menu-q]")


def filter_response(page):
    return page.expect_response(lambda r: r.url.endswith(reverse("boards:board-filter")))


def test_typing_in_the_filter_box_and_pressing_enter_searches_titles(board_page):
    page = board_page()
    page.get_by_role("button", name="Filter").click()
    expect(menu_box(page)).to_be_focused()

    menu_box(page).fill("release")
    expect(page.get_by_role("button", name="Search titles for “release”")).to_be_visible()
    with filter_response(page):
        menu_box(page).press("Enter")

    expect(cards(page)).to_have_text(["Release notes"])
    chips = page.locator(".filter-chips")
    expect(chips).to_contain_text("Title")
    expect(chips).to_contain_text("“release”")
    expect(page.locator("#board-filter-q")).to_have_value("release")


def test_a_filter_takes_several_values_and_the_menu_stays_at_that_field(board_page):
    page = board_page()
    page.get_by_role("button", name="Filter").click()
    menu(page).get_by_role("button", name="Due date").click()

    with filter_response(page):
        menu(page).get_by_label("Due today").check()
    expect(cards(page)).to_have_text(["Release notes"])
    # The toolbar was redrawn; the menu is still open at Due date.
    expect(menu(page)).to_be_visible()
    expect(menu(page).get_by_label("Overdue")).to_be_visible()

    with filter_response(page):
        menu(page).get_by_label("Overdue").check()
    expect(cards(page)).to_have_text(["Release notes", "Groceries"])
    expect(page.locator(".filter-chips")).to_contain_text("is any of")

    # × on the chip drops both values.
    page.keyboard.press("Escape")
    with filter_response(page):
        page.get_by_role("button", name="Stop filtering by Due date").click()
    expect(cards(page)).to_have_count(3)


def test_typing_finds_values_inside_fields(board_page):
    page = board_page()
    page.get_by_role("button", name="Filter").click()
    menu_box(page).fill("overd")
    expect(menu(page).get_by_label("Overdue")).to_be_visible()
    expect(menu(page).get_by_label("Due today")).to_be_hidden()
    with filter_response(page):
        menu(page).get_by_label("Overdue").check()
    expect(cards(page)).to_have_text(["Groceries"])


def test_a_chip_opens_the_menu_at_its_field(board_page):
    page = board_page()
    page.get_by_role("button", name="Filter").click()
    menu(page).get_by_role("button", name="Due date").click()
    with filter_response(page):
        menu(page).get_by_label("Overdue").check()
    # Escape steps back to the fields, then closes the menu.
    page.keyboard.press("Escape")
    expect(menu(page).get_by_role("button", name="Due date")).to_be_visible()
    page.keyboard.press("Escape")
    expect(menu(page)).to_be_hidden()

    page.locator(".filter-chips").get_by_role("button", name="Overdue").click()
    expect(menu(page)).to_be_visible()
    expect(menu(page).get_by_label("Overdue")).to_be_checked()


def test_f_opens_the_filter_menu(board_page):
    page = board_page()
    page.locator("body").press("f")
    expect(menu(page)).to_be_visible()
    expect(menu_box(page)).to_be_focused()


def test_clear_filters_empties_search(board_page):
    page = board_page()
    page.get_by_role("button", name="Filter").click()
    menu_box(page).fill("release")
    with filter_response(page):
        menu_box(page).press("Enter")
    expect(cards(page)).to_have_text(["Release notes"])

    page.keyboard.press("Escape")
    page.get_by_role("button", name="Clear filters").click()

    expect(page.locator("#board-filter-q")).to_have_value("")
    expect(cards(page)).to_have_count(3)


def test_loading_saved_view_fills_search(board_page):
    open_board = board_page
    board = Board.objects.get(user=open_board.user)
    board.saved_filters.create(name="Release work", filter_config={"q": "release"})
    page = open_board()

    page.get_by_role("button", name="Filter").click()
    menu(page).get_by_role("button", name="Saved views").click()
    menu(page).get_by_role("button", name="Release work").click()

    expect(page.locator("#board-filter-q")).to_have_value("release")
    expect(cards(page)).to_have_text(["Release notes"])


def test_an_open_menu_marks_its_button_and_fits_its_width(board_page):
    page = board_page()
    for name in ("Display", "Filter"):
        button = page.locator(f'.view-bar [aria-label^="{name}"]')
        button.click()
        expect(button).to_have_attribute("aria-expanded", "true")
        popover = button.locator("xpath=following-sibling::*[1]")
        assert popover.evaluate("e => e.scrollWidth <= e.clientWidth")
        # The open menu's button looks pressed (after its short transition).
        page.wait_for_function(
            "e => getComputedStyle(e).backgroundColor !== 'rgba(0, 0, 0, 0)'", arg=button.element_handle()
        )
        page.keyboard.press("Escape")
        expect(button).to_have_attribute("aria-expanded", "false")
