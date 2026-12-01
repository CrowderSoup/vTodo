"""What keeps clicking around fast: few round trips to the database per page,
no session write when nothing changed, and compressed pages.

Production Postgres is a managed cluster across the network, so every query
is a round trip. These pin the counts that matter rather than every query."""

import gzip

import pytest
from django.conf import settings
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.boards.models import Board
from apps.tasks import lifecycle
from apps.tasks.models import Project, Task
from apps.users.models import User
from apps.workspaces import access
from apps.workspaces.models import Membership
from apps.workspaces.services import create_shared_workspace


@pytest.fixture
def user(db):
    return User.objects.create_user()


@pytest.fixture
def logged_in(client, user):
    client.force_login(user)
    return client


@pytest.fixture
def busy(user):
    """Two workspaces, projects in both, and some tasks."""
    shared = create_shared_workspace(user=user, name="Family")
    other = User.objects.create_user()
    Membership.objects.create(workspace=shared, user=other, role=Membership.ROLE_MEMBER)
    for workspace in (access.workspace_for(user), shared):
        projects = [Project.objects.create(workspace=workspace, name=f"P{i}") for i in range(3)]
        for i in range(6):
            task = Task.objects.create(
                user=user, workspace=workspace, title=f"T{i}", status="todo",
                project=projects[i % 3], assignee=user if i % 2 else other,
            )
            lifecycle.start(task)
    return shared


def _queries(client, url, **headers):
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(url, **headers)
    assert response.status_code == 200
    return [q["sql"] for q in ctx.captured_queries]


def _membership_reads(sqls):
    return [q for q in sqls if 'FROM "workspaces_membership"' in q and '"workspaces_membership"."role"' in q]


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["list:list", "boards:board", "calendar:calendar", "my_work:home", "users:settings"])
def test_a_page_reads_your_memberships_once(logged_in, busy, name):
    url = reverse(name)
    logged_in.get(url)

    sqls = _queries(logged_in, url)

    assert len(_membership_reads(sqls)) == 1


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["list:list", "boards:board"])
def test_a_page_reads_the_board_once(logged_in, busy, name):
    url = reverse(name)
    logged_in.get(url)

    sqls = _queries(logged_in, url)

    assert len([q for q in sqls if 'FROM "boards_board"' in q]) == 1


@pytest.mark.django_db
def test_the_task_panel_loads_project_and_assignee_with_the_task(logged_in, user, busy):
    task = Task.objects.filter(workspace=access.workspace_for(user), project__isnull=False).first()
    url = reverse("boards:task-panel", args=[task.pk])

    sqls = _queries(logged_in, url, HTTP_HX_REQUEST="true")

    # The sidebar's project list is the only read of projects; the task's
    # own project and assignee come with it.
    assert len([q for q in sqls if q.startswith('SELECT "tasks_project"')]) == 1
    assert len([q for q in sqls if q.startswith('SELECT "users_user"')]) <= 1


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["list:list", "boards:board"])
def test_viewing_a_page_again_writes_no_session(logged_in, busy, name):
    url = reverse(name)
    logged_in.get(url)

    sqls = _queries(logged_in, url)

    assert not [q for q in sqls if "django_session" in q and not q.startswith("SELECT")]


@pytest.mark.django_db
def test_switching_views_is_still_remembered(logged_in, user, busy):
    from apps.boards.views_projects import LAST_VIEW_KEY

    logged_in.get(reverse("list:list"))
    logged_in.get(reverse("boards:board"))

    assert logged_in.session[LAST_VIEW_KEY] == "board"


@pytest.mark.django_db
def test_a_change_during_a_request_is_seen_by_the_rest_of_it(rf, user, busy):
    request = rf.get("/")
    request.user = user
    token = access.bind_request(request)
    try:
        before = access.memberships_for(user)
        board = Board.objects.get(workspace=busy)
        from apps.boards.selectors import board_for_workspace

        assert board_for_workspace(busy.pk) == board
        Membership.objects.filter(workspace=busy, user=user).get().delete()

        assert len(access.memberships_for(user)) == len(before) - 1
        assert access.membership_on(user, busy.pk) is None
    finally:
        access.reset_request(token)


@pytest.mark.django_db
def test_memberships_for_hands_out_its_own_list(rf, user, busy):
    request = rf.get("/")
    request.user = user
    token = access.bind_request(request)
    try:
        first = access.memberships_for(user)
        first.clear()

        assert access.memberships_for(user)
    finally:
        access.reset_request(token)


@pytest.mark.django_db
def test_pages_are_gzipped(logged_in, busy):
    response = logged_in.get(reverse("list:list"), HTTP_ACCEPT_ENCODING="gzip")

    assert response["Content-Encoding"] == "gzip"
    assert b"<html" in gzip.decompress(response.content)


def test_database_connections_are_kept_between_requests():
    database = settings.DATABASES["default"]

    # Postgres under uvicorn reuses connections through a pool, which Django
    # requires CONN_MAX_AGE=0 for; anything else keeps them per thread.
    if settings.DB_POOL:
        assert database["OPTIONS"]["pool"]
        assert database["CONN_MAX_AGE"] == 0
    else:
        assert database["CONN_MAX_AGE"] > 0
    assert database["CONN_HEALTH_CHECKS"] is True


def test_sessions_are_read_from_the_cache():
    assert settings.SESSION_ENGINE == "django.contrib.sessions.backends.cached_db"
