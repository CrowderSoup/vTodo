"""Attachments in a real browser: static/attachments.js asks vTodo to start an
upload, PUTs the file to the signed URL (here a fake bucket behind Playwright's
router), and finishes it. Comments carry files the same way."""
import pytest
from django.urls import reverse
from playwright.sync_api import expect

from apps.attachments import vupload
from apps.attachments.models import Attachment
from apps.attachments.testing import FakeVUpload
from apps.tasks import lifecycle
from apps.tasks.models import Task, TaskComment
from apps.users.models import User

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 40


@pytest.fixture
def fake(monkeypatch):
    fake = FakeVUpload()
    monkeypatch.setattr(vupload, "get_client", lambda: fake)
    return fake


@pytest.fixture
def board(page, login, transactional_db, fake, settings):
    # The fake bucket is another origin, as vUpload's is: let the browser
    # PUT to it, as the real policy lets it PUT to VUPLOAD_UPLOAD_ORIGIN.
    settings.SECURE_CSP = {
        **settings.SECURE_CSP,
        "connect-src": [*settings.SECURE_CSP["connect-src"], "https://bucket.test"],
    }
    user = User.objects.create_user()
    task = Task.objects.create(user=user, title="Receipts", status="todo")
    lifecycle.start(task)
    login(user)
    puts = []

    def bucket(route):
        req = route.request
        file_id = req.url.split("/vtodo/")[1].split("?")[0]
        if req.method == "PUT":
            puts.append(req.headers.get("content-type"))
            fake.put(file_id, req.post_data_buffer, req.headers.get("content-type"))
            route.fulfill(status=200)
        else:
            route.fulfill(status=200, body=PNG, content_type="image/png")

    # Registered after the conftest's catch-all, so it wins for the bucket.
    page.context.route("https://bucket.test/**", bucket)
    page.goto(reverse("boards:board"))
    page.wait_for_function("() => window.htmx !== undefined")
    page.get_by_role("button", name="Receipts").click()
    expect(page.locator("#task-attachments")).to_be_visible()
    return page, task, puts


def test_choose_a_file_uploads_and_lists_it(board, tmp_path):
    page, task, puts = board
    path = tmp_path / "cat.png"
    path.write_bytes(PNG)

    page.locator("[data-attachment-input]").set_input_files(str(path))

    expect(page.locator("#task-attachments .attachment-name a")).to_have_text("cat.png")
    assert puts == ["image/png"]
    a = Attachment.objects.get()
    assert a.task_id == task.pk and a.size == len(PNG)


def test_a_rejected_file_shows_why(board, tmp_path):
    page, _, _ = board
    path = tmp_path / "fake.png"
    path.write_bytes(b"MZ" + b"x" * 40)  # an executable named .png

    page.locator("[data-attachment-input]").set_input_files(str(path))

    expect(page.locator("#task-attachments .attachment-error")).to_contain_text("isn't what its name says")
    assert not Attachment.objects.exists()


def test_comment_with_a_file(board, tmp_path):
    page, task, _ = board
    path = tmp_path / "notes.txt"
    path.write_bytes(b"hello")

    page.locator("[data-comment-file-input]").set_input_files(str(path))
    expect(page.locator("[data-comment-file-names]")).to_have_text("notes.txt")
    page.get_by_role("button", name="Add comment").click()

    expect(page.locator(".comment-card .attachment-name a")).to_have_text("notes.txt")
    comment = TaskComment.objects.get(task=task)
    assert comment.attachments.get().content_type == "text/plain"


def test_activity_follows_uploads_and_deletes(board, tmp_path):
    # The board's task was made without history, so the Activity section
    # starts hidden and the first upload has to bring it in.
    page, _, _ = board
    activity = page.locator("#task-activity-section")
    expect(activity).to_be_hidden()
    path = tmp_path / "cat.png"
    path.write_bytes(PNG)

    page.locator("[data-attachment-input]").set_input_files(str(path))
    expect(activity).to_be_visible()
    expect(activity.locator(".activity-item").first).to_contain_text("attached cat.png")

    page.locator("#task-attachments").get_by_role("button", name="Delete").click()
    page.locator("#confirm-modal-confirm").click()
    expect(page.locator("#task-attachments .attachment-name")).to_have_count(0)
    expect(activity.locator(".activity-item").first).to_contain_text("deleted the file cat.png")
