"""Task notes and comments are written in vJournal's editor (vsuite-editor.js),
loaded when the panel opens. What's typed is what's saved."""

import re

import pytest
from django.urls import reverse
from playwright.sync_api import expect

from apps.tasks import lifecycle
from apps.tasks.models import Task, TaskComment
from apps.users.models import User

pytestmark = pytest.mark.browser


def _open(page, login, title):
    user = User.objects.create_user()
    task = Task.objects.create(user=user, title=title, status="todo")
    lifecycle.start(task)
    login(user)
    page.goto(reverse("list:list"))
    page.wait_for_function("() => window.htmx !== undefined")
    page.get_by_role("button", name=title, exact=True).click()
    expect(page.locator("#task-panel")).to_have_class(re.compile(r"\bopen\b"))
    return task


def test_notes_typed_in_the_editor_are_saved(page, login, transactional_db):
    task = _open(page, login, "Plan the trip")
    page.get_by_role("button", name="Edit task").click()
    notes = page.locator("#task-panel .vsuite-editor .cm-content").first
    expect(notes).to_be_visible()
    notes.click()
    page.keyboard.type("- pack\n")
    page.keyboard.type("book")
    # Enter carried the bullet on.
    expect(notes).to_contain_text("book")
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_role("button", name="Save changes")).to_have_count(0)
    expect(page.locator("#task-panel-content")).to_contain_text("pack")
    task.refresh_from_db()
    assert task.notes == "- pack\n- book"


def test_a_comment_from_the_editor_posts_and_clears(page, login, transactional_db):
    task = _open(page, login, "Water the plants")
    comment = page.locator("#task-comment-form .vsuite-editor .cm-content")
    expect(comment).to_be_visible()
    comment.click()
    page.keyboard.type("Done for **today**")
    page.get_by_role("button", name="Add comment").click()
    expect(page.locator("#task-comments")).to_contain_text("Done for")
    assert TaskComment.objects.get(task=task).body == "Done for **today**"
    # Cleared for the next one: the editor shows its placeholder again.
    expect(page.locator("#task-comment-editor")).to_have_value("")
    expect(comment.locator(".cm-placeholder")).to_be_visible()
