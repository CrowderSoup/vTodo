from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import requests

# (connect, read) seconds for each API call. With no timeout, an API call that
# never answered held its worker thread, and the tool call, forever.
REQUEST_TIMEOUT = (5, 60)


class VtodoAPIError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"API error {status_code}: {detail}")


class VtodoClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        scheme: str = "Token",
        on_unauthorized: Callable[[], None] | None = None,
        session: requests.Session | None = None,
    ) -> None:
        """scheme is "Token" for a DRF API token (stdio mode) or "Bearer" for
        a remote caller's OAuth access token (over HTTP).
        on_unauthorized is called when the API answers 401. session is how
        requests reach the API: the network by default, or Django in this
        process (mcp_server/inprocess.py)."""
        self._base = base_url.rstrip("/") + "/api/v1"
        self._on_unauthorized = on_unauthorized
        self._session = session if session is not None else requests.Session()
        # X-Vtodo-Client labels this traffic as MCP in the task activity log.
        self._session.headers.update({"Authorization": f"{scheme} {token}", "X-Vtodo-Client": "mcp"})
        # Sent with each request. Empty means the caller themself, in their
        # personal workspace.
        self._headers: dict[str, str] = {}

    def _with_header(self, name: str, value: str) -> "VtodoClient":
        scoped = copy.copy(self)
        scoped._headers = {**self._headers, name: value}
        return scoped

    def in_workspace(self, workspace_id: int | None) -> "VtodoClient":
        """A client acting in another workspace, sharing this one's session.
        None keeps the personal workspace."""
        if workspace_id is None:
            return self
        return self._with_header("X-Workspace-Id", str(workspace_id))

    def acting_as(self, agent_id: int | None) -> "VtodoClient":
        """A client whose requests run as one of the caller's agents
        (apps/api/authentication.py:act_as). None keeps the caller."""
        if agent_id is None:
            return self
        return self._with_header("X-Vtodo-Act-As", str(agent_id))

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        kwargs.setdefault("timeout", REQUEST_TIMEOUT)
        try:
            r = self._session.request(method, f"{self._base}{path}", headers=self._headers, **kwargs)
        except requests.Timeout:
            raise VtodoAPIError(504, "vtodo took too long to answer. Try again.") from None
        except requests.ConnectionError:
            raise VtodoAPIError(503, "Couldn't reach vtodo. Try again in a moment.") from None
        if r.status_code == 401 and self._on_unauthorized is not None:
            self._on_unauthorized()
        self._raise(r)
        return r

    def _raise(self, response: requests.Response) -> None:
        try:
            response.raise_for_status()
        except requests.HTTPError:
            try:
                body = response.json()
                if isinstance(body, dict):
                    detail = body.get("detail") or str(body)
                else:
                    detail = str(body)
            except Exception:
                detail = response.text or response.reason
            raise VtodoAPIError(response.status_code, detail)

    # ── Tasks ──────────────────────────────────────────────────────────────

    def list_tasks(
        self,
        status: str | None = None,
        tags: list[str] | None = None,
        exclude_tags: list[str] | None = None,
        assignee: str | None = None,
        claimable: bool = False,
        project: int | str | None = None,
        custom_fields: dict[str, Any] | None = None,
    ) -> list[dict]:
        params: dict[str, Any] = {}
        if custom_fields:
            params["field"] = [f"{name}={'' if value is None else value}" for name, value in custom_fields.items()]
        if project is not None:
            params["project"] = project
        if status:
            params["status"] = status
        if tags:
            params["tags"] = tags
        if exclude_tags:
            params["exclude_tags"] = exclude_tags
        if assignee:
            params["assignee"] = assignee
        if claimable:
            params["claimable"] = "true"
        return self._request("GET", "/tasks/", params=params).json()

    def reorder_tasks(self, order: list[int]) -> None:
        self._request("POST", "/tasks/reorder/", json={"order": order})

    def get_task(self, task_id: int) -> dict:
        return self._request("GET", f"/tasks/{task_id}/").json()

    def create_task(
        self,
        title: str,
        notes: str | None = None,
        status: str | None = None,
        due_date: str | None = None,
        due_time: str | None = None,
        duration_minutes: int | None = None,
        tags: list[str] | None = None,
        recurrence_days: int | None = None,
        recurrence_from: str | None = None,
        assignee: int | None = None,
        project: int | None = None,
        custom_fields: dict[str, Any] | None = None,
        field_reasons: dict[str, str] | None = None,
    ) -> dict:
        payload: dict[str, Any] = {"title": title}
        if custom_fields:
            payload["custom_fields"] = custom_fields
        if field_reasons:
            payload["field_reasons"] = field_reasons
        if project is not None:
            payload["project"] = project
        if notes is not None:
            payload["notes"] = notes
        if status is not None:
            payload["status"] = status
        if due_date is not None:
            payload["due_date"] = due_date
        if due_time is not None:
            payload["due_time"] = due_time
        if duration_minutes is not None:
            payload["duration_minutes"] = duration_minutes
        if tags is not None:
            payload["tags"] = tags
        if recurrence_days is not None:
            payload["recurrence_days"] = recurrence_days
        if recurrence_from is not None:
            payload["recurrence_from"] = recurrence_from
        if assignee is not None:
            payload["assignee"] = assignee
        return self._request("POST", "/tasks/", json=payload).json()

    def update_task(self, task_id: int, **fields: Any) -> dict:
        return self._request("PATCH", f"/tasks/{task_id}/", json=fields).json()

    def delete_task(self, task_id: int) -> None:
        self._request("DELETE", f"/tasks/{task_id}/")

    # ── Dependencies ───────────────────────────────────────────────────────
    # direction is "blocked-by" (other blocks task) or "blocks" (task blocks other).

    def add_dependency(self, task_id: int, direction: str, other_id: int) -> dict:
        return self._request("POST", f"/tasks/{task_id}/{direction}/", json={"task": other_id}).json()

    def remove_dependency(self, task_id: int, direction: str, other_id: int) -> dict:
        return self._request("DELETE", f"/tasks/{task_id}/{direction}/{other_id}/").json()

    def claim_task(self, task_id: int, lease_seconds: int | None = None) -> dict:
        payload = {} if lease_seconds is None else {"lease_seconds": lease_seconds}
        return self._request("POST", f"/tasks/{task_id}/claim/", json=payload).json()

    def release_task(self, task_id: int) -> dict:
        return self._request("POST", f"/tasks/{task_id}/release/").json()

    def claim_next_task(self, lease_seconds: int | None = None) -> dict | None:
        """The claimed task, or None when nothing assigned is waiting."""
        payload = {} if lease_seconds is None else {"lease_seconds": lease_seconds}
        r = self._request("POST", "/tasks/claim-next/", json=payload)
        return None if r.status_code == 204 else r.json()

    def move_to_workspace(
        self, task_ids: list[int], workspace_id: int | None = None, project_id: int | None = None
    ) -> dict:
        """File tasks into a project (by id, in any workspace), or into a
        workspace's Inbox when only workspace_id is given."""
        payload: dict[str, Any] = {"ids": task_ids}
        if workspace_id is not None:
            payload["workspace"] = workspace_id
        if project_id is not None:
            payload["project"] = project_id
        return self._request("POST", "/tasks/move-workspace/", json=payload).json()

    def move_task(self, task_id: int, new_status: str) -> dict:
        return self._request("POST", f"/tasks/{task_id}/move/", json={"new_status": new_status}).json()

    def export_tasks(self) -> str:
        """The workspace's tasks as an iCalendar (.ics) document."""
        return self._request("GET", "/tasks/export/").text

    def import_tasks(self, ics: str, dry_run: bool = True) -> dict:
        """Import an iCalendar (.ics) document; with dry_run, only a preview."""
        return self._request("POST", "/tasks/import/", json={"ics": ics, "dry_run": dry_run}).json()

    # ── Projects ───────────────────────────────────────────────────────────

    def list_projects(self, include_archived: bool = False) -> list[dict]:
        params = {"archived": "true"} if include_archived else {}
        return self._request("GET", "/projects/", params=params).json()

    def create_project(self, name: str, color: str | None = None) -> dict:
        payload: dict[str, Any] = {"name": name}
        if color:
            payload["color"] = color
        return self._request("POST", "/projects/", json=payload).json()

    def update_project(self, project_id: int, **fields: Any) -> dict:
        return self._request("PATCH", f"/projects/{project_id}/", json=fields).json()

    def delete_project(self, project_id: int) -> None:
        self._request("DELETE", f"/projects/{project_id}/")

    # ── Statuses ───────────────────────────────────────────────────────────

    def list_statuses(self) -> list[dict]:
        return self._request("GET", "/statuses/").json()

    def update_status(self, slug: str, **fields: Any) -> dict:
        return self._request("PATCH", f"/statuses/{slug}/", json=fields).json()

    # ── Comments ───────────────────────────────────────────────────────────

    def list_comments(self, task_id: int) -> list[dict]:
        return self._request("GET", f"/tasks/{task_id}/comments/").json()

    def add_comment(self, task_id: int, body: str) -> dict:
        return self._request("POST", f"/tasks/{task_id}/comments/", json={"body": body}).json()

    def delete_comment(self, comment_id: int) -> None:
        self._request("DELETE", f"/comments/{comment_id}/")

    # ── Attachments ────────────────────────────────────────────────────────

    def list_attachments(self, task_id: int) -> list[dict]:
        return self._request("GET", f"/tasks/{task_id}/attachments/").json()

    def get_attachment(self, attachment_id: int) -> dict:
        return self._request("GET", f"/attachments/{attachment_id}/").json()

    def attachment_link(self, attachment_id: int) -> str:
        """A signed link to the bytes that works for 5 minutes."""
        return self._request(
            "GET", f"/attachments/{attachment_id}/download/", params={"redirect": "false"}
        ).json()["url"]

    def fetch_attachment(self, attachment_id: int, max_bytes: int) -> bytes:
        """The bytes, straight from the bucket (no vTodo auth on that request)."""
        url = self.attachment_link(attachment_id)
        r = requests.get(url, timeout=30, stream=True)
        self._raise(r)
        data = r.raw.read(max_bytes + 1, decode_content=True)
        if len(data) > max_bytes:
            raise VtodoAPIError(413, f"The file is over {max_bytes} bytes.")
        return data

    def start_attachment_upload(self, task_id: int, filename: str, content_type: str, size: int) -> dict:
        return self._request(
            "POST",
            f"/tasks/{task_id}/attachments/start/",
            json={"filename": filename, "content_type": content_type, "size": size},
        ).json()

    def finish_attachment_upload(self, task_id: int, file_id: str, comment_id: int | None = None) -> dict:
        body: dict[str, Any] = {"file_id": file_id}
        if comment_id is not None:
            body["comment"] = comment_id
        return self._request("POST", f"/tasks/{task_id}/attachments/finish/", json=body).json()

    def upload_attachment(
        self, task_id: int, filename: str, data: bytes, content_type: str, comment_id: int | None = None
    ) -> dict:
        form = {"comment": str(comment_id)} if comment_id is not None else {}
        files = {"file": (filename, data, content_type or "application/octet-stream")}
        return self._request("POST", f"/tasks/{task_id}/attachments/", data=form, files=files).json()

    def delete_attachment(self, attachment_id: int) -> None:
        self._request("DELETE", f"/attachments/{attachment_id}/")

    # ── Activity ───────────────────────────────────────────────────────────

    def list_activity(self, task_id: int) -> list[dict]:
        return self._request("GET", f"/tasks/{task_id}/activity/").json()

    # ── Workspaces ─────────────────────────────────────────────────────────

    def list_workspaces(self) -> list[dict]:
        return self._request("GET", "/workspaces/").json()

    def list_agents(self) -> list[dict]:
        return self._request("GET", "/agents/").json()

    def list_fields(self) -> list[dict]:
        return self._request("GET", "/fields/").json()

    def list_assignees(self) -> list[dict]:
        return self._request("GET", "/assignees/").json()
