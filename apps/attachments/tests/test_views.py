import json

import pytest
from django.test import Client
from django.urls import reverse

from apps.attachments import services
from apps.attachments.models import Attachment
from apps.boards.models import Board
from apps.tasks.models import Task, TaskComment
from apps.users.models import User
from apps.workspaces.access import SESSION_KEY
from apps.workspaces.models import Membership
from apps.workspaces.services import create_shared_workspace

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 40


@pytest.fixture
def owner(db):
    return User.objects.create_user()


@pytest.fixture
def shared(owner):
    return create_shared_workspace(user=owner, name="Home")


def client_for(user, workspace=None):
    c = Client()
    c.force_login(user)
    if workspace is not None:
        session = c.session
        session[SESSION_KEY] = workspace.pk
        session.save()
    return c


def member(workspace, role):
    user = User.objects.create_user()
    Membership.objects.create(workspace=workspace, user=user, role=role)
    return user


def start(c, task, name="cat.png", ctype="image/png", size=len(PNG)):
    return c.post(
        reverse("attachments:start", args=[task.pk]),
        data=json.dumps({"filename": name, "content_type": ctype, "size": size}),
        content_type="application/json",
    )


def upload(c, fake, task, data=PNG, **kw):
    resp = start(c, task, size=len(data), **kw)
    assert resp.status_code == 201, resp.content
    file_id = resp.json()["file_id"]
    fake.put(file_id, data)
    return file_id, c.post(reverse("attachments:finish", args=[task.pk]), {"file_id": file_id})


def test_upload_flow_renders_the_files_section(fake_vupload, owner):
    task = Task.objects.create(user=owner, title="T")
    c = client_for(owner)
    file_id, resp = upload(c, fake_vupload, task)
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'id="task-attachments"' in html and "cat.png" in html
    a = Attachment.objects.get()
    assert str(a.file_id) == file_id

    panel = c.get(reverse("boards:task-panel", args=[task.pk])).content.decode()
    assert "Files" in panel and "cat.png" in panel and "data-attachment-input" in panel


def test_start_errors_are_json(fake_vupload, owner):
    task = Task.objects.create(user=owner, title="T")
    c = client_for(owner)
    resp = start(c, task, name="a.zip", ctype="application/zip")
    assert resp.status_code == 415 and "can't be attached" in resp.json()["error"]
    resp = c.post(reverse("attachments:start", args=[task.pk]), data="{}", content_type="application/json")
    assert resp.status_code == 400


def test_finish_error_shows_in_the_section(fake_vupload, owner):
    task = Task.objects.create(user=owner, title="T")
    c = client_for(owner)
    resp = start(c, task)
    file_id = resp.json()["file_id"]
    fake_vupload.put(file_id, b"MZ" + b"x" * (len(PNG) - 2))
    resp = c.post(reverse("attachments:finish", args=[task.pk]), {"file_id": file_id})
    assert "isn&#x27;t what its name says" in resp.content.decode()
    assert not Attachment.objects.exists()
    resp = c.post(reverse("attachments:finish", args=[task.pk]), {"file_id": "not-a-uuid"})
    assert resp.status_code == 200 and "attachment-error" in resp.content.decode()


def test_download_redirects_to_a_short_lived_link(fake_vupload, owner):
    task = Task.objects.create(user=owner, title="T")
    c = client_for(owner)
    upload(c, fake_vupload, task)
    a = Attachment.objects.get()
    url = reverse("attachments:download", args=[task.pk, a.pk])
    resp = c.get(url)
    assert resp.status_code == 302 and "disposition=attachment" in resp["Location"]
    assert resp["Cache-Control"] == "private, no-store"
    assert "disposition=inline" in c.get(url + "?inline=1")["Location"]


def test_viewers_download_but_cant_upload_or_delete(fake_vupload, owner, shared):
    task = Task.objects.create(user=owner, workspace=shared, title="Shared")
    upload(client_for(owner, shared), fake_vupload, task)
    a = Attachment.objects.get()

    viewer = member(shared, Membership.ROLE_VIEWER)
    c = client_for(viewer, shared)
    assert c.get(reverse("attachments:download", args=[task.pk, a.pk])).status_code == 302
    assert start(c, task).status_code == 403
    assert c.post(reverse("attachments:finish", args=[task.pk]), {"file_id": str(a.file_id)}).status_code == 403
    assert c.post(reverse("attachments:delete", args=[task.pk, a.pk])).status_code == 403

    panel = c.get(reverse("boards:task-panel", args=[task.pk])).content.decode()
    assert "cat.png" in panel
    assert "data-attachment-input" not in panel and "data-comment-file-input" not in panel
    assert reverse("attachments:delete", args=[task.pk, a.pk]) not in panel


def test_files_open_from_any_workspace_youre_in(fake_vupload, owner, shared):
    """My work opens a task from another workspace in its panel. Its file
    links and thumbnails are plain GETs with no X-Workspace-Id, so they work
    whichever workspace is active, for members only."""
    task = Task.objects.create(user=owner, workspace=shared, title="Shared")
    upload(client_for(owner, shared), fake_vupload, task)
    a = Attachment.objects.get()
    url = reverse("attachments:download", args=[task.pk, a.pk])

    elsewhere = client_for(owner)  # active workspace: their personal one
    assert elsewhere.get(url + "?inline=1").status_code == 302
    assert elsewhere.session.get(SESSION_KEY) != shared.pk
    assert client_for(User.objects.create_user()).get(url).status_code == 404


def test_outsiders_get_404(fake_vupload, owner):
    task = Task.objects.create(user=owner, title="Mine")
    upload(client_for(owner), fake_vupload, task)
    a = Attachment.objects.get()
    stranger = client_for(User.objects.create_user())
    assert stranger.get(reverse("attachments:download", args=[task.pk, a.pk])).status_code == 404
    assert start(stranger, task).status_code == 404


def test_delete_rules(fake_vupload, owner, shared, django_capture_on_commit_callbacks):
    task = Task.objects.create(user=owner, workspace=shared, title="Shared")
    alice = member(shared, Membership.ROLE_MEMBER)
    bob = member(shared, Membership.ROLE_MEMBER)
    upload(client_for(alice, shared), fake_vupload, task)
    a = Attachment.objects.get()
    url = reverse("attachments:delete", args=[task.pk, a.pk])

    # Another member can't delete it; the uploader and the owner can.
    assert client_for(bob, shared).post(url).status_code == 403
    panel = client_for(bob, shared).get(reverse("boards:task-panel", args=[task.pk])).content.decode()
    assert url not in panel
    panel = client_for(alice, shared).get(reverse("boards:task-panel", args=[task.pk])).content.decode()
    assert url in panel

    with django_capture_on_commit_callbacks(execute=True):
        resp = client_for(owner, shared).post(url)
    assert resp.status_code == 200 and 'id="task-attachments"' in resp.content.decode()
    assert not Attachment.objects.exists() and not fake_vupload.files


def test_comment_with_files(fake_vupload, owner):
    task = Task.objects.create(user=owner, title="T")
    c = client_for(owner)
    ids = []
    for name in ("a.png", "b.png"):
        resp = start(c, task, name=name)
        fake_vupload.put(resp.json()["file_id"], PNG)
        ids.append(resp.json()["file_id"])

    # htmx may send the ids as repeated keys or as one comma-joined value.
    resp = c.post(reverse("boards:task-comment-create", args=[task.pk]), {"body": "", "file_ids": ",".join(ids)})
    html = resp.content.decode()
    assert resp.status_code == 200 and "a.png" in html and "b.png" in html
    comment = TaskComment.objects.get()
    assert comment.body == "" and comment.attachments.count() == 2
    # Comment files aren't listed again under the task's own files.
    panel = c.get(reverse("boards:task-panel", args=[task.pk])).content.decode()
    files_section = panel.split('id="task-attachments"')[1].split('id="task-comments"')[0]
    assert "a.png" not in files_section

    # Deleting a comment file redraws the comments.
    a = comment.attachments.first()
    resp = c.post(reverse("attachments:delete", args=[task.pk, a.pk]))
    assert "comment-card" in resp.content.decode()


def test_comment_with_only_a_bad_file_is_not_kept(fake_vupload, owner):
    task = Task.objects.create(user=owner, title="T")
    c = client_for(owner)
    resp = c.post(reverse("boards:task-comment-create", args=[task.pk]), {"body": "", "file_ids": "bogus"})
    assert "attachment-error" in resp.content.decode()
    assert not TaskComment.objects.exists()


def test_cards_and_rows_show_a_file_count(fake_vupload, owner):
    task = Task.objects.create(user=owner, title="With files")
    Task.objects.create(user=owner, title="Without")
    c = client_for(owner)
    upload(c, fake_vupload, task)
    upload(c, fake_vupload, task)
    board_html = c.get(reverse("boards:board")).content.decode()
    assert 'title="2 files"' in board_html and board_html.count("files\"><svg") == 1
    list_html = c.get(reverse("list:list")).content.decode()
    assert 'title="2 files"' in list_html


def test_files_section_hidden_when_attachments_are_off(db, owner, settings):
    settings.VUPLOAD_URL = ""
    task = Task.objects.create(user=owner, title="T")
    panel = client_for(owner).get(reverse("boards:task-panel", args=[task.pk])).content.decode()
    assert "task-attachments" not in panel and "data-comment-file-input" not in panel


def test_csp_allows_puts_to_the_bucket(settings):
    connect = settings.CONTENT_SECURITY_POLICY["DIRECTIVES"]["connect-src"]
    assert "https://crowdersoup-vupload.sfo3.digitaloceanspaces.com" in connect


def test_accept_list_has_no_zip_or_svg():
    assert "zip" not in services.ACCEPT and "svg" not in services.ACCEPT
    assert ".docx" in services.ACCEPT and ".md" in services.ACCEPT
    assert Board  # imported for the board fixture path


def _oob_activity(resp):
    """The activity list a section response carries out of band, or None."""
    html = resp.content.decode()
    marker = 'id="task-activity-section"'
    if marker not in html:
        return None
    tag, rest = html.split(marker, 1)[1].split(">", 1)
    assert 'hx-swap-oob="true"' in tag
    return rest.split("</section>", 1)[0]


def test_file_and_comment_responses_refresh_the_activity(fake_vupload, owner):
    task = Task.objects.create(user=owner, title="T")
    c = client_for(owner)

    # Attaching a file: the new entry rides along with the files section.
    _, resp = upload(c, fake_vupload, task)
    activity = _oob_activity(resp)
    assert activity is not None and "attached" in activity and "cat.png" in activity

    # Deleting it: the delete shows without reopening the panel.
    a = Attachment.objects.get()
    resp = c.post(reverse("attachments:delete", args=[task.pk, a.pk]))
    activity = _oob_activity(resp)
    assert activity is not None and "deleted the file" in activity

    # Comments, which swap only the comment list, carry it too.
    resp = c.post(reverse("boards:task-comment-create", args=[task.pk]), {"body": "hi"})
    activity = _oob_activity(resp)
    assert activity is not None and "commented" in activity
    comment = TaskComment.objects.get()
    resp = c.post(reverse("boards:task-comment-delete", args=[task.pk, comment.pk]))
    activity = _oob_activity(resp)
    assert activity is not None and "deleted a comment" in activity


def test_panel_always_has_an_activity_section(fake_vupload, owner):
    # A task with no activity yet (made outside the web UI) still gets the
    # section, hidden, so the first file or comment has somewhere to land.
    task = Task.objects.create(user=owner, title="T")
    c = client_for(owner)
    panel = c.get(reverse("boards:task-panel", args=[task.pk])).content.decode()
    tag = panel.split('id="task-activity-section"', 1)[1].split(">", 1)[0]
    assert "hidden" in tag and "hx-swap-oob" not in tag

    upload(c, fake_vupload, task)
    panel = c.get(reverse("boards:task-panel", args=[task.pk])).content.decode()
    tag = panel.split('id="task-activity-section"', 1)[1].split(">", 1)[0]
    assert "hidden" not in tag and "hx-swap-oob" not in tag
