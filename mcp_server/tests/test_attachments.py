import base64
import json
import os

os.environ.setdefault("VTODO_API_TOKEN", "test-token")

from mcp_server import server  # noqa: E402
from mcp_server.client import VtodoAPIError  # noqa: E402


class FakeClient:
    def __init__(self):
        self.calls = []

    def start_attachment_upload(self, task_id, filename, content_type, size):
        self.calls.append(("start", task_id, filename, content_type, size))
        return {
            "file_id": "f-1",
            "upload_url": "https://bucket.test/vtodo/f-1?sig",
            "upload_method": "PUT",
            "upload_headers": {"Content-Type": "application/pdf"},
            "expires_at": "2026-11-13T18:15:00Z",
        }

    def finish_attachment_upload(self, task_id, file_id, comment_id=None):
        self.calls.append(("finish", task_id, file_id, comment_id))
        return {"id": 9, "filename": "r.pdf"}

    def upload_attachment(self, task_id, filename, data, content_type, comment_id=None):
        self.calls.append(("upload", task_id, filename, data, content_type, comment_id))
        return {"id": 10, "filename": filename}

    def get_attachment(self, attachment_id):
        types = {1: ("text/markdown", 5), 2: ("image/png", 100), 3: ("text/plain", 10_000_000)}
        ctype, size = types[attachment_id]
        return {"id": attachment_id, "content_type": ctype, "size": size, "download_url": "x"}

    def fetch_attachment(self, attachment_id, max_bytes):
        return b"# hi\n"

    def attachment_link(self, attachment_id):
        return "https://bucket.test/signed"

    def delete_attachment(self, attachment_id):
        raise VtodoAPIError(403, "Only its uploader or an owner can delete this file.")


def use(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(server, "_current_client", lambda: fake)
    return fake


def test_create_upload_gives_a_curl_command_and_the_next_step(monkeypatch):
    fake = use(monkeypatch)
    out = json.loads(server.create_attachment_upload(4, "r.pdf", 1234))
    assert out["upload_id"] == "f-1"
    assert out["curl"] == "curl -sS --fail -T <path-to-r.pdf> -H 'Content-Type: application/pdf' 'https://bucket.test/vtodo/f-1?sig'"
    assert 'attach(task_id=4, upload_id="f-1")' == out["next"]
    assert fake.calls == [("start", 4, "r.pdf", "", 1234)]
    server.attach(4, "f-1", comment_id=7)
    assert fake.calls[-1] == ("finish", 4, "f-1", 7)


def test_add_attachment_decodes_base64_and_caps_size(monkeypatch):
    fake = use(monkeypatch)
    out = json.loads(server.add_attachment(4, "n.txt", base64.b64encode(b"hello").decode()))
    assert out["filename"] == "n.txt" and fake.calls[-1][3] == b"hello"
    assert server.add_attachment(4, "n.txt", "not base64!").startswith("Error 400")
    big = base64.b64encode(b"x" * (1024 * 1024 + 1)).decode()
    assert server.add_attachment(4, "big.txt", big).startswith("Error 413")


def test_get_attachment_reads_small_text_and_links_the_rest(monkeypatch):
    use(monkeypatch)
    text = json.loads(server.get_attachment(1))
    assert text["text"] == "# hi\n" and "link" not in text and "download_url" not in text
    for id in (2, 3):
        out = json.loads(server.get_attachment(id))
        assert out["link"] == "https://bucket.test/signed" and "text" not in out


def test_errors_are_reported(monkeypatch):
    use(monkeypatch)
    assert server.delete_attachment(9).startswith("Error 403")
