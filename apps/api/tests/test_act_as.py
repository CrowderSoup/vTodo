"""X-Vtodo-Act-As: a person's own credential acting as one of their agents."""

import pytest
from django.urls import reverse
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.tasks.models import Task, TaskActivity, TaskComment
from apps.users.agents import create_agent
from apps.users.models import User
from apps.workspaces.models import Workspace
from apps.workspaces.services import create_shared_workspace


@pytest.fixture
def avery():
    return User.objects.create_user(display_name="Avery")


@pytest.fixture
def spotter(avery):
    agent, _raw = create_agent(parent=avery, name="Spotter")
    return agent


def _token_api(user, **headers):
    token, _ = Token.objects.get_or_create(user=user)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}", **headers)
    return client


def _task(owner, title="Do it", **kwargs):
    workspace = kwargs.pop("workspace", None) or Workspace.objects.get(owner=owner)
    return Task.objects.create(user=owner, workspace=workspace, title=title, status="todo", **kwargs)


@pytest.mark.django_db
def test_oauth_caller_acting_as_an_agent_is_recorded_as_it(avery, spotter, oauth_client_for):
    task = _task(avery)
    client = oauth_client_for(avery)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_X_VTODO_ACT_AS=str(spotter.pk),
        HTTP_X_VTODO_CLIENT="mcp",
    )

    created = client.post(reverse("task-list"), {"title": "From Spotter"}, format="json")
    comment = client.post(f"/api/v1/tasks/{task.pk}/comments/", {"body": "Shipped"}, format="json")
    claim = client.post(reverse("task-claim", args=[task.pk]), format="json")

    assert created.status_code == 201
    assert comment.status_code == 201
    assert claim.status_code == 200
    assert TaskComment.objects.get().author == spotter
    task.refresh_from_db()
    assert task.claimed_by == spotter
    rows = TaskActivity.objects.filter(source=TaskActivity.SOURCE_MCP)
    assert {row.actor for row in rows} == {spotter}


@pytest.mark.django_db
def test_without_the_header_the_caller_is_themself(avery, spotter):
    response = _token_api(avery).post(reverse("task-list"), {"title": "Mine"}, format="json")

    assert response.status_code == 201
    assert TaskActivity.objects.get().actor == avery


@pytest.mark.django_db
def test_acting_as_an_agent_is_capped_at_member(avery, spotter):
    owned = create_shared_workspace(user=avery, name="Owned")
    client = _token_api(avery, HTTP_X_VTODO_ACT_AS=str(spotter.pk), HTTP_X_WORKSPACE_ID=str(owned.pk))

    rows = {r["name"]: r["role"] for r in client.get(reverse("workspace-list")).data}
    assert rows["Owned"] == "member"
    assert client.post(reverse("task-list"), {"title": "Yes"}, format="json").status_code == 201
    status_id = owned.statuses.first().pk
    patch = client.patch(reverse("taskstatus-detail", args=[status_id]), {"color": "#ff0000"}, format="json")
    assert patch.status_code == 403


@pytest.mark.django_db
def test_claim_next_as_an_agent_takes_its_tasks(avery, spotter):
    _task(avery, "Avery's own", assignee=avery)
    mine = _task(avery, "For Spotter", assignee=spotter)

    response = _token_api(avery, HTTP_X_VTODO_ACT_AS=str(spotter.pk)).post(
        reverse("task-claim-next"), format="json"
    )

    assert response.data["id"] == mine.pk


@pytest.mark.django_db
def test_cannot_act_as_someone_elses_agent(avery):
    aaron = User.objects.create_user(display_name="Aaron")
    coder, _ = create_agent(parent=aaron, name="Coder")

    response = _token_api(avery, HTTP_X_VTODO_ACT_AS=str(coder.pk)).get(reverse("task-list"))

    assert response.status_code == 403
    assert "no agent" in response.data["detail"]


@pytest.mark.django_db
def test_cannot_act_as_a_person(avery):
    aaron = User.objects.create_user(display_name="Aaron")

    response = _token_api(avery, HTTP_X_VTODO_ACT_AS=str(aaron.pk)).get(reverse("task-list"))

    assert response.status_code == 403


@pytest.mark.django_db
def test_an_agent_cannot_act_as_another_agent(avery, spotter):
    other, _ = create_agent(parent=avery, name="Brush")

    response = _token_api(spotter, HTTP_X_VTODO_ACT_AS=str(other.pk)).get(reverse("task-list"))

    assert response.status_code == 403


@pytest.mark.django_db
def test_header_must_be_an_id(avery, spotter):
    response = _token_api(avery, HTTP_X_VTODO_ACT_AS="Spotter").get(reverse("task-list"))

    assert response.status_code == 400


@pytest.mark.django_db
def test_a_browser_session_ignores_the_header(avery, spotter):
    client = APIClient()
    client.force_login(avery)

    response = client.post(
        reverse("task-list"), {"title": "Web"}, format="json", HTTP_X_VTODO_ACT_AS=str(spotter.pk)
    )

    assert response.status_code == 201
    assert TaskActivity.objects.get().actor == avery


@pytest.mark.django_db
def test_agents_lists_your_agents(avery, spotter, oauth_client_for):
    create_agent(parent=User.objects.create_user(), name="Not yours")

    rows = oauth_client_for(avery).get(reverse("agent-list")).data
    as_agent = _token_api(avery, HTTP_X_VTODO_ACT_AS=str(spotter.pk)).get(reverse("agent-list")).data

    assert [(r["id"], r["name"], r["kind"]) for r in rows] == [(spotter.pk, "Spotter", "agent")]
    assert [r["id"] for r in as_agent] == [spotter.pk]


@pytest.mark.django_db
def test_an_agent_setting_waiting_on_is_credited_with_the_reason(avery, spotter):
    task = _task(avery, "Set goal pace")
    client = _token_api(avery, HTTP_X_VTODO_ACT_AS=str(spotter.pk))

    response = client.patch(
        reverse("task-detail", args=[task.pk]),
        {"custom_fields": {"Waiting on": "Avery"}, "field_reasons": {"Waiting on": "A or B?"}},
        format="json",
    )

    assert response.status_code == 200, response.data
    assert response.data["custom_fields"] == {"Waiting on": "Avery"}
    comment = TaskComment.objects.get(task=task)
    assert (comment.author, comment.body) == (spotter, "**Waiting on: Avery**: A or B?")
    assert TaskActivity.objects.filter(task=task, field__startswith="field:").get().actor == spotter
