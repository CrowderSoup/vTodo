"""Projects: the "what" inside a workspace (the "who")."""

import json
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.boards.filtering import board_filter_for
from apps.boards.models import Board, SavedFilter
from apps.tasks import lifecycle
from apps.tasks.models import Project, Task, TaskActivity
from apps.tasks.projects import (
    ProjectError,
    create_project,
    fold_targets,
    fold_workspace_into_project,
    update_project,
)
from apps.tasks.selectors import move_task
from apps.users.models import User
from apps.workspaces.access import SESSION_KEY
from apps.workspaces.models import Membership, Workspace
from apps.workspaces.services import create_shared_workspace, ensure_personal_workspace


@pytest.fixture
def avery():
    user = User.objects.create_user(username="avery", display_name="Avery")
    personal = ensure_personal_workspace(user)
    chores = create_project(user=user, workspace=personal, name="Chores")
    cars = create_project(user=user, workspace=personal, name="Cars")
    return {"user": user, "personal": personal, "chores": chores, "cars": cars}


def _login(client, user, workspace):
    client.force_login(user)
    session = client.session
    session[SESSION_KEY] = workspace.pk
    session.save()
    return client


def _api(user, workspace):
    token, _ = Token.objects.get_or_create(user=user)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}", HTTP_X_WORKSPACE_ID=str(workspace.pk))
    return client


def _task(avery, title, project=None, workspace=None, **extra):
    return Task.objects.create(
        user=avery["user"], workspace=workspace or avery["personal"], project=project, title=title,
        status=extra.pop("status", "todo"), **extra,
    )


# The model and services ---------------------------------------------------------


@pytest.mark.django_db
def test_names_are_required_and_unique_per_workspace(avery):
    with pytest.raises(ProjectError):
        create_project(user=avery["user"], workspace=avery["personal"], name="   ")
    with pytest.raises(ProjectError):
        create_project(user=avery["user"], workspace=avery["personal"], name="chores")
    other = create_shared_workspace(user=avery["user"], name="Household")
    assert create_project(user=avery["user"], workspace=other, name="Chores").name == "Chores"


@pytest.mark.django_db
def test_new_projects_get_varied_colors(avery):
    colors = {avery["chores"].color, avery["cars"].color}
    assert len(colors) == 2
    with pytest.raises(ProjectError):
        create_project(user=avery["user"], workspace=avery["personal"], name="Garden", color="neon")


@pytest.mark.django_db
def test_deleting_a_project_puts_its_tasks_in_the_inbox(avery):
    task = _task(avery, "Oil change", avery["cars"])
    avery["cars"].delete()
    task.refresh_from_db()
    assert task.project is None
    assert Task.objects.filter(pk=task.pk).exists()


@pytest.mark.django_db
def test_a_recurring_task_comes_back_in_its_project(avery):
    task = _task(avery, "Rotate tires", avery["cars"], recurrence_days=90)
    lifecycle.start(task)
    move_task(avery["user"], task, "done")
    assert task.spawned_recurrence.project_id == avery["cars"].pk


@pytest.mark.django_db
def test_restoring_needs_a_free_name(avery):
    update_project(avery["cars"], is_archived=True)
    create_project(user=avery["user"], workspace=avery["personal"], name="Cars")
    with pytest.raises(ProjectError):
        update_project(avery["cars"], is_archived=False)


# The sidebar and opening a project ---------------------------------------------


@pytest.mark.django_db
def test_the_sidebar_lists_projects_with_open_counts(client, avery):
    _task(avery, "Vacuum", avery["chores"])
    _task(avery, "Mop", avery["chores"])
    _task(avery, "Unfiled")
    done = _task(avery, "Done chore", avery["chores"])
    lifecycle.start(done)
    move_task(avery["user"], done, "done")
    _login(client, avery["user"], avery["personal"])

    page = client.get(reverse("my_work:home")).content.decode()

    chores_link = reverse("projects:open", args=[avery["chores"].pk])
    assert f'href="{chores_link}"' in page
    assert f'href="{reverse("projects:open", args=[avery["cars"].pk])}"' in page
    assert f'href="{reverse("workspaces:inbox", args=[avery["personal"].pk])}"' in page
    chores_row = page[page.index(f'href="{chores_link}"'):]
    assert '<span class="nav-count">2</span>' in chores_row[: chores_row.index("</a>")]
    assert reverse("projects:create") in page


@pytest.mark.django_db
def test_opening_a_project_scopes_every_view(client, avery):
    _task(avery, "Vacuum", avery["chores"])
    _task(avery, "Oil change", avery["cars"])
    _task(avery, "Unfiled")
    _login(client, avery["user"], avery["personal"])

    response = client.get(reverse("projects:open", args=[avery["chores"].pk]))
    assert response.status_code == 302

    # Calendar isn't a view of one workspace any more, so it's List and Board.
    for name in ("list:list", "boards:board"):
        page = client.get(reverse(name)).content.decode()
        assert '<h1 class="page-heading">Chores</h1>' in page, name
        assert "Vacuum" in page
        assert "Oil change" not in page and "Unfiled" not in page

    client.get(reverse("workspaces:inbox", args=[avery["personal"].pk]))
    page = client.get(reverse("list:list")).content.decode()
    assert '<h1 class="page-heading">Inbox</h1>' in page
    assert "Unfiled" in page and "Vacuum" not in page

    client.get(reverse("workspaces:open", args=[avery["personal"].pk]))
    page = client.get(reverse("list:list")).content.decode()
    assert "Unfiled" in page and "Vacuum" in page and "Oil change" in page
    # Looking at everything, rows say which project they're in.
    assert 'class="project-chip"' in page


@pytest.mark.django_db
def test_you_cant_open_someone_elses_project(client, avery):
    stranger = User.objects.create_user(username="stranger")
    _login(client, stranger, ensure_personal_workspace(stranger))
    assert client.get(reverse("projects:open", args=[avery["chores"].pk])).status_code == 404


@pytest.mark.django_db
def test_clearing_filters_and_loading_a_view_keep_the_project(client, avery):
    board = Board.objects.get(workspace=avery["personal"])
    saved = SavedFilter.objects.create(board=board, name="Tagged", filter_config={"tags": ["home"]})
    _login(client, avery["user"], avery["personal"])
    client.get(reverse("projects:open", args=[avery["cars"].pk]))

    client.post(reverse("boards:board-filter"), {"board_id": board.pk}, HTTP_HX_REQUEST="true")
    assert board_filter_for(board, client.session).project == str(avery["cars"].pk)

    client.post(reverse("boards:filter-load", args=[saved.pk]), HTTP_HX_REQUEST="true")
    loaded = board_filter_for(board, client.session)
    assert loaded.project == str(avery["cars"].pk) and loaded.tags == ("home",)


# Creating and refiling tasks ----------------------------------------------------


@pytest.mark.django_db
def test_a_new_task_lands_in_the_open_project(client, avery):
    _login(client, avery["user"], avery["personal"])
    client.get(reverse("projects:open", args=[avery["cars"].pk]))

    panel = client.get(reverse("boards:task-panel-create")).content.decode()
    assert f'<option value="{avery["cars"].pk}" selected>Cars</option>' in panel

    response = client.post(
        reverse("boards:task-panel-create"),
        {"title": "Wash the car", "project": avery["cars"].pk},
        HTTP_HX_REQUEST="true",
    )
    assert response.status_code == 200
    assert Task.objects.get(title="Wash the car").project == avery["cars"]

    client.post(reverse("boards:task-panel-create"), {"title": "Loose end", "project": ""}, HTTP_HX_REQUEST="true")
    assert Task.objects.get(title="Loose end").project is None


@pytest.mark.django_db
def test_a_task_cant_go_in_another_workspaces_project(client, avery):
    other = create_shared_workspace(user=avery["user"], name="Household")
    elsewhere = create_project(user=avery["user"], workspace=other, name="Garden")
    _login(client, avery["user"], avery["personal"])

    response = client.post(
        reverse("boards:task-panel-create"), {"title": "Sneaky", "project": elsewhere.pk}, HTTP_HX_REQUEST="true"
    )
    assert response.status_code == 422
    assert not Task.objects.filter(title="Sneaky").exists()


@pytest.mark.django_db
def test_refiling_from_the_panel(client, avery):
    task = _task(avery, "Oil change")
    _login(client, avery["user"], avery["personal"])

    panel = client.get(reverse("boards:task-panel", args=[task.pk])).content.decode()
    assert f'value="project:{avery["cars"].pk}"' in panel
    response = client.post(
        reverse("boards:task-workspace", args=[task.pk]),
        {"destination": f"project:{avery['cars'].pk}"},
        HTTP_HX_REQUEST="true",
    )

    assert response.status_code == 200
    assert json.loads(response["HX-Trigger"])["vtodoToast"] == "Moved 1 task to Cars."
    task.refresh_from_db()
    assert task.project == avery["cars"] and task.workspace == avery["personal"]
    row = TaskActivity.objects.get(task_pk=task.pk, field="project")
    assert (row.old_value, row.new_value) == ("", "Cars")


@pytest.mark.django_db
def test_moving_to_another_workspaces_project(client, avery):
    household = create_shared_workspace(user=avery["user"], name="Household")
    garden = create_project(user=avery["user"], workspace=household, name="Garden")
    task = _task(avery, "Plant bulbs", avery["chores"])
    _login(client, avery["user"], avery["personal"])

    response = client.post(
        reverse("boards:task-workspace", args=[task.pk]),
        {"destination": f"project:{garden.pk}"},
        HTTP_HX_REQUEST="true",
        HTTP_HX_CURRENT_URL="http://testserver/list/",
    )

    assert response.status_code == 200
    assert "Moved to Household" in response.content.decode()
    assert json.loads(response["HX-Trigger"])["vtodoToast"] == "Moved 1 task to Household · Garden."
    task.refresh_from_db()
    assert (task.workspace, task.project) == (household, garden)


@pytest.mark.django_db
def test_moving_to_another_workspace_drops_the_old_project(avery):
    from apps.tasks.moving import move_to_workspace

    household = create_shared_workspace(user=avery["user"], name="Household")
    task = _task(avery, "Plant bulbs", avery["chores"])
    move_to_workspace(avery["user"], [task], household, source="web")
    task.refresh_from_db()
    assert task.project is None


@pytest.mark.django_db
def test_bulk_filing_from_the_list(client, avery):
    tasks = [_task(avery, f"Chore {n}") for n in range(3)]
    board = Board.objects.get(workspace=avery["personal"])
    _login(client, avery["user"], avery["personal"])

    response = client.post(
        reverse("list:move-workspace"),
        {"board_id": board.pk, "destination": f"project:{avery['chores'].pk}", "task_ids": [t.pk for t in tasks]},
        HTTP_HX_REQUEST="true",
    )
    assert json.loads(response["HX-Trigger"])["vtodoToast"] == "Moved 3 tasks to Chores."
    assert Task.objects.filter(project=avery["chores"]).count() == 3


# Managing projects --------------------------------------------------------------


@pytest.mark.django_db
def test_creating_renaming_archiving_and_deleting(client, avery):
    _login(client, avery["user"], avery["personal"])

    response = client.post(reverse("projects:create"), {"workspace": avery["personal"].pk, "name": "Garden"})
    garden = Project.objects.get(name="Garden")
    assert response["Location"] == reverse("projects:open", args=[garden.pk])

    client.post(reverse("projects:update", args=[garden.pk]), {"name": "Yard", "color": "sage"})
    garden.refresh_from_db()
    assert (garden.name, garden.color) == ("Yard", "sage")

    task = _task(avery, "Rake", garden)
    client.post(reverse("projects:archive", args=[garden.pk]))
    garden.refresh_from_db()
    assert garden.is_archived
    page = client.get(reverse("my_work:home")).content.decode()
    assert f'href="{reverse("projects:open", args=[garden.pk])}"' not in page
    settings_page = client.get(reverse("users:settings-board")).content.decode()
    assert "Archived projects" in settings_page and "Yard" in settings_page

    client.post(reverse("projects:archive", args=[garden.pk]), {"archived": "0"})
    garden.refresh_from_db()
    assert not garden.is_archived

    response = client.post(reverse("projects:delete", args=[garden.pk]), HTTP_HX_REQUEST="true")
    assert response["HX-Redirect"] == reverse("workspaces:inbox", args=[avery["personal"].pk])
    task.refresh_from_db()
    assert task.project is None


@pytest.mark.django_db
def test_viewers_cant_manage_projects(client, avery):
    household = create_shared_workspace(user=avery["user"], name="Household")
    garden = create_project(user=avery["user"], workspace=household, name="Garden")
    viewer = User.objects.create_user(username="viewer")
    Membership.objects.create(workspace=household, user=viewer, role=Membership.ROLE_VIEWER)
    _login(client, viewer, household)

    assert client.post(reverse("projects:create"), {"workspace": household.pk, "name": "X"}).status_code == 403
    assert client.post(reverse("projects:update", args=[garden.pk]), {"name": "Y"}).status_code == 403
    assert client.post(reverse("projects:delete", args=[garden.pk])).status_code == 403
    assert Project.objects.filter(pk=garden.pk, name="Garden").exists()


# Turning a workspace into a project ---------------------------------------------


@pytest.mark.django_db
def test_a_workspace_becomes_a_project(client, avery):
    """Avery's private 'Laundry' workspace folds into Personal."""
    laundry = create_shared_workspace(user=avery["user"], name="Laundry")
    sub = create_project(user=avery["user"], workspace=laundry, name="Delicates")
    open_task = _task(avery, "Wash towels", workspace=laundry)
    filed = _task(avery, "Hand wash", sub, workspace=laundry)
    archived = _task(avery, "Old", workspace=laundry, is_archived=True)
    _login(client, avery["user"], laundry)

    page = client.get(reverse("users:settings-board")).content.decode()
    assert "Turn into a project" in page
    response = client.post(reverse("workspaces:fold"), {"target": avery["personal"].pk}, HTTP_HX_REQUEST="true")

    project = Project.objects.get(workspace=avery["personal"], name="Laundry")
    assert response["HX-Redirect"] == reverse("projects:open", args=[project.pk])
    assert not Workspace.objects.filter(pk=laundry.pk).exists()
    for task in (open_task, filed, archived):
        task.refresh_from_db()
        assert (task.workspace, task.project) == (avery["personal"], project)
    assert "delicates" in filed.tags


@pytest.mark.django_db
def test_a_shared_workspace_cant_fold_while_others_are_in_it(avery):
    household = create_shared_workspace(user=avery["user"], name="Household")
    aaron = User.objects.create_user(username="aaron")
    Membership.objects.create(workspace=household, user=aaron, role=Membership.ROLE_MEMBER)

    assert fold_targets(avery["user"], household) == []
    with pytest.raises(ProjectError):
        fold_workspace_into_project(user=avery["user"], source=household, target=avery["personal"])
    assert Workspace.objects.filter(pk=household.pk).exists()


@pytest.mark.django_db
def test_personal_cant_fold(avery):
    other = create_shared_workspace(user=avery["user"], name="Household")
    with pytest.raises(ProjectError):
        fold_workspace_into_project(user=avery["user"], source=avery["personal"], target=other)


@pytest.mark.django_db
def test_folding_into_a_workspace_with_that_name_already(avery):
    laundry = create_shared_workspace(user=avery["user"], name="Chores")
    project = fold_workspace_into_project(user=avery["user"], source=laundry, target=avery["personal"])
    assert project.name == "Chores 2"


# My work --------------------------------------------------------------------------


@pytest.mark.django_db
def test_my_work_says_which_project(client, avery):
    task = _task(avery, "Oil change", avery["cars"], assignee=avery["user"], due_date=timezone.localdate())
    _task(avery, "Unfiled", assignee=avery["user"], due_date=timezone.localdate() + timedelta(days=1))
    _login(client, avery["user"], avery["personal"])

    page = client.get(reverse("my_work:home")).content.decode()

    assert f'href="{reverse("projects:open", args=[avery["cars"].pk])}?task={task.pk}"' in page
    assert "Cars</span>" in page and "Inbox</span>" in page


# The API --------------------------------------------------------------------------


@pytest.mark.django_db
def test_projects_over_the_api(avery):
    _task(avery, "Vacuum", avery["chores"])
    _task(avery, "Unfiled")
    api = _api(avery["user"], avery["personal"])

    listed = api.get(reverse("project-list")).json()
    assert [(p["name"], p["open_tasks"]) for p in listed] == [("Cars", 0), ("Chores", 1)]

    created = api.post(reverse("project-list"), {"name": "Garden", "color": "sage"}, format="json")
    assert created.status_code == 201 and created.json()["color"] == "sage"
    dupe = api.post(reverse("project-list"), {"name": "garden"}, format="json")
    assert dupe.status_code == 400

    garden = created.json()["id"]
    archived = api.patch(reverse("project-detail", args=[garden]), {"is_archived": True}, format="json")
    assert archived.json()["is_archived"] is True
    assert "Garden" not in [p["name"] for p in api.get(reverse("project-list")).json()]
    assert "Garden" in [p["name"] for p in api.get(reverse("project-list") + "?archived=1").json()]

    inbox = api.get(reverse("task-list") + "?project=inbox").json()
    assert [t["title"] for t in inbox] == ["Unfiled"]
    chores = api.get(reverse("task-list") + f"?project={avery['chores'].pk}").json()
    assert [(t["title"], t["project_name"]) for t in chores] == [("Vacuum", "Chores")]


@pytest.mark.django_db
def test_api_tasks_stay_in_their_workspaces_projects(avery):
    household = create_shared_workspace(user=avery["user"], name="Household")
    garden = create_project(user=avery["user"], workspace=household, name="Garden")
    api = _api(avery["user"], avery["personal"])

    bad = api.post(reverse("task-list"), {"title": "Nope", "project": garden.pk}, format="json")
    assert bad.status_code == 400
    good = api.post(reverse("task-list"), {"title": "Yes", "project": avery["cars"].pk}, format="json")
    assert good.status_code == 201 and good.json()["project"] == avery["cars"].pk

    moved = api.post(
        reverse("task-move-workspace"), {"ids": [good.json()["id"]], "project": garden.pk}, format="json"
    )
    assert moved.status_code == 200
    assert moved.json()["workspace"] == household.pk and moved.json()["project"] == garden.pk


@pytest.mark.django_db
def test_viewers_cant_change_projects_over_the_api(avery):
    household = create_shared_workspace(user=avery["user"], name="Household")
    viewer = User.objects.create_user(username="viewer")
    Membership.objects.create(workspace=household, user=viewer, role=Membership.ROLE_VIEWER)
    api = _api(viewer, household)

    assert api.get(reverse("project-list")).status_code == 200
    assert api.post(reverse("project-list"), {"name": "X"}, format="json").status_code == 403


@pytest.mark.django_db
def test_the_api_says_which_tasks_are_yours(avery):
    """The phone's "Mine": My work's rule, per task."""
    household = create_shared_workspace(user=avery["user"], name="Household")
    aaron = User.objects.create_user(username="aaron")
    Membership.objects.create(workspace=household, user=aaron, role=Membership.ROLE_MEMBER)
    mine = Task.objects.create(user=aaron, workspace=household, title="Assigned to me", assignee=avery["user"])
    made = Task.objects.create(user=avery["user"], workspace=household, title="I made it")
    theirs = Task.objects.create(user=aaron, workspace=household, title="Aaron's", assignee=aaron)
    loose = Task.objects.create(user=aaron, workspace=household, title="Nobody's")
    solo = _task(avery, "Personal, unassigned")

    shared = {t["id"]: t["is_mine"] for t in _api(avery["user"], household).get(reverse("task-list")).json()}
    assert shared == {mine.pk: True, made.pk: True, theirs.pk: False, loose.pk: False}
    personal = _api(avery["user"], avery["personal"]).get(reverse("task-list")).json()
    assert [t["is_mine"] for t in personal if t["id"] == solo.pk] == [True]

    created = _api(avery["user"], household).post(reverse("task-list"), {"title": "New"}, format="json")
    assert created.json()["is_mine"] is True
