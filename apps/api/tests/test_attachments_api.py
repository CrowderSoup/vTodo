import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.attachments import services
from apps.attachments.models import Attachment
from apps.tasks.models import Task, TaskActivity, TaskComment
from apps.users.models import User
from apps.workspaces.models import Membership
from apps.workspaces.services import create_shared_workspace

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 40


@pytest.fixture
def relay(fake_vupload, monkeypatch):
    """upload_bytes PUTs to the signed URL; route that into the fake bucket."""

    class Resp:
        status_code = 200

    def put(url, data, headers, timeout):
        fake_vupload.put(url.split("/vtodo/")[1].split("?")[0], data, headers["Content-Type"])
        return Resp()

    monkeypatch.setattr(services.requests, "put", put)
    return fake_vupload


@pytest.fixture
def user(db):
    return User.objects.create_user()


@pytest.fixture
def api(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


@pytest.fixture
def task(user):
    return Task.objects.create(user=user, title="Receipts")


def test_multipart_upload_list_get_download_delete(relay, api, task):
    resp = api.post(
        f"/api/v1/tasks/{task.pk}/attachments/",
        {"file": SimpleUploadedFile("cat.png", PNG, content_type="image/png")},
        format="multipart",
    )
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["filename"] == "cat.png" and body["size"] == len(PNG) and body["is_image"]
    assert body["download_url"].endswith(f"/api/v1/attachments/{body['id']}/download/")

    listed = api.get(f"/api/v1/tasks/{task.pk}/attachments/").json()
    assert [a["id"] for a in listed] == [body["id"]]
    assert api.get(f"/api/v1/attachments/{body['id']}/").json()["filename"] == "cat.png"

    dl = api.get(f"/api/v1/attachments/{body['id']}/download/")
    assert dl.status_code == 302 and "disposition=attachment" in dl["Location"]
    assert "disposition=inline" in api.get(f"/api/v1/attachments/{body['id']}/download/?inline=1")["Location"]
    as_json = api.get(f"/api/v1/attachments/{body['id']}/download/?redirect=false").json()
    assert as_json["url"].startswith("https://bucket.test/")

    assert api.delete(f"/api/v1/attachments/{body['id']}/").status_code == 204
    assert not Attachment.objects.exists()
    assert TaskActivity.objects.filter(action=TaskActivity.ATTACHMENT_DELETED).exists()


def test_direct_upload_start_then_finish(fake_vupload, api, task):
    resp = api.post(
        f"/api/v1/tasks/{task.pk}/attachments/start/",
        {"filename": "notes.md", "content_type": "", "size": 5},
        format="json",
    )
    assert resp.status_code == 201
    up = resp.json()
    assert up["upload_method"] == "PUT" and up["upload_headers"] == {"Content-Type": "text/markdown"}
    fake_vupload.put(up["file_id"], b"# hi\n")
    resp = api.post(f"/api/v1/tasks/{task.pk}/attachments/finish/", {"file_id": up["file_id"]}, format="json")
    assert resp.status_code == 201 and resp.json()["content_type"] == "text/markdown"


def test_errors_carry_vuploads_reason(relay, api, task):
    resp = api.post(
        f"/api/v1/tasks/{task.pk}/attachments/",
        {"file": SimpleUploadedFile("evil.png", b"MZ" + b"x" * 30, content_type="image/png")},
        format="multipart",
    )
    assert resp.status_code == 422 and "isn't what its name says" in resp.json()["detail"]
    resp = api.post(
        f"/api/v1/tasks/{task.pk}/attachments/start/",
        {"filename": "a.zip", "content_type": "application/zip", "size": 5},
        format="json",
    )
    assert resp.status_code == 415
    assert api.post(f"/api/v1/tasks/{task.pk}/attachments/", {}, format="multipart").status_code == 400


def test_comment_with_files_multipart_and_by_id(relay, api, task):
    resp = api.post(
        f"/api/v1/tasks/{task.pk}/comments/",
        {"body": "", "files": [SimpleUploadedFile("a.txt", b"hello", content_type="text/plain")]},
        format="multipart",
    )
    assert resp.status_code == 201, resp.content
    assert [a["filename"] for a in resp.json()["attachments"]] == ["a.txt"]

    up = api.post(
        f"/api/v1/tasks/{task.pk}/attachments/start/",
        {"filename": "b.png", "content_type": "image/png", "size": len(PNG)},
        format="json",
    ).json()
    relay.put(up["file_id"], PNG)
    resp = api.post(
        f"/api/v1/tasks/{task.pk}/comments/", {"body": "see", "file_ids": [up["file_id"]]}, format="json"
    )
    assert resp.status_code == 201 and resp.json()["attachments"][0]["filename"] == "b.png"
    assert TaskComment.objects.count() == 2


def test_plain_comments_still_work_and_empty_ones_are_refused(api, task):
    assert api.post(f"/api/v1/tasks/{task.pk}/comments/", {"body": "hi"}, format="json").status_code == 201
    assert api.post(f"/api/v1/tasks/{task.pk}/comments/", {"body": ""}, format="json").status_code == 400


def test_finish_onto_a_comment_of_another_task_is_refused(fake_vupload, api, task, user):
    other = Task.objects.create(user=user, title="Other")
    comment = TaskComment.objects.create(task=other, body="x", author=user)
    up = api.post(
        f"/api/v1/tasks/{task.pk}/attachments/start/",
        {"filename": "a.txt", "content_type": "text/plain", "size": 2},
        format="json",
    ).json()
    fake_vupload.put(up["file_id"], b"hi")
    resp = api.post(
        f"/api/v1/tasks/{task.pk}/attachments/finish/",
        {"file_id": up["file_id"], "comment": comment.pk},
        format="json",
    )
    assert resp.status_code == 400


def test_roles_and_workspace_isolation(relay, user):
    workspace = create_shared_workspace(user=user, name="Home")
    task = Task.objects.create(user=user, workspace=workspace, title="Shared")
    owner = APIClient()
    owner.force_authenticate(user)
    owner.credentials(HTTP_X_WORKSPACE_ID=str(workspace.pk))
    a = owner.post(
        f"/api/v1/tasks/{task.pk}/attachments/",
        {"file": SimpleUploadedFile("cat.png", PNG, content_type="image/png")},
        format="multipart",
    ).json()

    viewer_user = User.objects.create_user()
    Membership.objects.create(workspace=workspace, user=viewer_user, role=Membership.ROLE_VIEWER)
    viewer = APIClient()
    viewer.force_authenticate(viewer_user)
    viewer.credentials(HTTP_X_WORKSPACE_ID=str(workspace.pk))
    assert viewer.get(f"/api/v1/attachments/{a['id']}/download/").status_code == 302
    assert viewer.delete(f"/api/v1/attachments/{a['id']}/").status_code == 403
    assert viewer.post(
        f"/api/v1/tasks/{task.pk}/attachments/start/",
        {"filename": "b.png", "content_type": "image/png", "size": 3},
        format="json",
    ).status_code == 403

    member_user = User.objects.create_user()
    Membership.objects.create(workspace=workspace, user=member_user, role=Membership.ROLE_MEMBER)
    member = APIClient()
    member.force_authenticate(member_user)
    member.credentials(HTTP_X_WORKSPACE_ID=str(workspace.pk))
    assert member.delete(f"/api/v1/attachments/{a['id']}/").status_code == 403  # not the uploader

    # Personal workspace: the shared file isn't visible there.
    stranger = APIClient()
    stranger.force_authenticate(User.objects.create_user())
    assert stranger.get(f"/api/v1/attachments/{a['id']}/").status_code == 404


def test_oauth_token_can_attach(relay, user, task, oauth_client_for):
    client = oauth_client_for(user)
    resp = client.post(
        f"/api/v1/tasks/{task.pk}/attachments/",
        {"file": SimpleUploadedFile("a.txt", b"hello", content_type="text/plain")},
        format="multipart",
    )
    assert resp.status_code == 201
    assert TaskActivity.objects.get(action=TaskActivity.ATTACHED).source == "mcp"


def test_attachments_off(api, task, settings):
    settings.VUPLOAD_URL = ""
    assert api.get(f"/api/v1/tasks/{task.pk}/attachments/").json() == []
    resp = api.post(
        f"/api/v1/tasks/{task.pk}/attachments/start/",
        {"filename": "a.png", "content_type": "image/png", "size": 3},
        format="json",
    )
    assert resp.status_code == 400 and "aren't available" in str(resp.json())
