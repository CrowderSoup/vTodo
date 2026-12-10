"""The MCP's dependency support, end to end: the tools call the real API in
this process (mcp_server/inprocess.py), so the API's rules apply."""

import json
import os

import pytest

os.environ.setdefault("VTODO_API_TOKEN", "test-token")

from mcp_server import inprocess, server  # noqa: E402
from mcp_server.client import VtodoClient  # noqa: E402


@pytest.fixture
def avery(db):
    from apps.users.models import User
    from apps.workspaces.services import ensure_personal_workspace

    user = User.objects.create_user(username="avery")
    ensure_personal_workspace(user)
    return user


@pytest.fixture
def tools(avery, monkeypatch):
    from django.core.signals import request_finished, request_started
    from django.db import close_old_connections
    from rest_framework.authtoken.models import Token

    # inprocess.py calls Django's real WSGI handler, which fires
    # close_old_connections at the start and end of each request. In
    # production that hands the tool thread's connection back to the pool;
    # here the test runs inside a transaction on this same connection, and
    # closing it mid-test throws the test's data away (Postgres refuses the
    # next query: "Cannot open a new connection in an atomic block"; SQLite's
    # in-memory database just never closes). Django's own test client
    # disconnects these signals for the same reason.
    request_started.disconnect(close_old_connections)
    request_finished.disconnect(close_old_connections)
    try:
        token, _ = Token.objects.get_or_create(user=avery)
        client = VtodoClient("http://testserver", token.key, session=inprocess.session())
        monkeypatch.setattr(server, "_current_client", lambda: client)
        yield server
    finally:
        request_started.connect(close_old_connections)
        request_finished.connect(close_old_connections)


def _task(user, title):
    from apps.tasks.models import Task

    return Task.objects.create(user=user, title=title, status="todo")


def test_create_task_with_links(tools, avery):
    design, ship = _task(avery, "Design"), _task(avery, "Ship")

    result = json.loads(tools.create_task("Build", blocked_by=[design.pk], blocks=[ship.pk]))

    assert result["title"] == "Build"
    assert [t["id"] for t in result["blocked_by"]] == [design.pk]
    assert [t["id"] for t in result["blocks"]] == [ship.pk]
    assert result["is_blocked"] is True


def test_get_task_shows_links(tools, avery):
    from apps.tasks.dependencies import add_dependency

    design, build = _task(avery, "Design"), _task(avery, "Build")
    add_dependency(design, build, actor=avery, source="web")

    result = json.loads(tools.get_task(build.pk))

    assert result["blocked_by"] == [{"id": design.pk, "title": "Design", "status": "todo", "is_done": False}]
    assert result["is_blocked"] is True


def test_update_task_adds_and_removes_links(tools, avery):
    from apps.tasks.models import TaskActivity, TaskDependency

    a, b, c = _task(avery, "A"), _task(avery, "B"), _task(avery, "C")

    result = json.loads(tools.update_task(b.pk, add_blocked_by=[a.pk], add_blocks=[c.pk]))
    assert [t["id"] for t in result["blocked_by"]] == [a.pk]
    assert [t["id"] for t in result["blocks"]] == [c.pk]
    assert TaskActivity.objects.filter(task_pk=b.pk, action="linked", source="mcp").count() == 2

    result = json.loads(tools.update_task(b.pk, title="B2", remove_blocked_by=[a.pk]))
    assert result["title"] == "B2"
    assert result["blocked_by"] == []
    assert list(TaskDependency.objects.values_list("blocker_id", "blocked_id")) == [(b.pk, c.pk)]


def test_a_refused_link_comes_back_as_an_error_beside_the_task(tools, avery):
    a, b, c = _task(avery, "A"), _task(avery, "B"), _task(avery, "C")
    tools.update_task(a.pk, add_blocks=[b.pk])

    result = json.loads(tools.update_task(b.pk, add_blocks=[a.pk, c.pk]))

    assert [t["id"] for t in result["task"]["blocks"]] == [c.pk]
    assert len(result["errors"]) == 1
    assert result["errors"][0].startswith(f"blocks #{a.pk}: Error 400")
    assert "loop" in result["errors"][0]


def test_update_task_without_link_changes_is_unchanged(tools, avery):
    task = _task(avery, "Plain")

    result = json.loads(tools.update_task(task.pk, title="Still plain"))

    assert result["title"] == "Still plain"
    assert "errors" not in result
