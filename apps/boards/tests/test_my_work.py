import json
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.boards.views_my_work import group_my_work, my_work_tasks
from apps.tasks.models import Task
from apps.users.models import User
from apps.workspaces.access import SESSION_KEY
from apps.workspaces.models import Membership
from apps.workspaces.services import create_shared_workspace, ensure_personal_workspace


@pytest.fixture
def setup():
    avery = User.objects.create_user(username="avery", display_name="Avery")
    aaron = User.objects.create_user(username="aaron", display_name="Aaron")
    personal = ensure_personal_workspace(avery)
    chores = create_shared_workspace(user=avery, name="Chores")  # just her
    family = create_shared_workspace(user=aaron, name="Family")
    Membership.objects.create(workspace=family, user=avery, role=Membership.ROLE_MEMBER)
    return {"avery": avery, "aaron": aaron, "personal": personal, "chores": chores, "family": family}


def _login(client, user, workspace):
    client.force_login(user)
    session = client.session
    session[SESSION_KEY] = workspace.pk
    session.save()
    return client


@pytest.mark.django_db
def test_what_counts_as_your_work(setup):
    avery, aaron = setup["avery"], setup["aaron"]
    mine = [
        Task.objects.create(user=avery, workspace=setup["personal"], title="Personal thing"),
        Task.objects.create(user=avery, workspace=setup["chores"], title="Solo chore"),
        Task.objects.create(user=aaron, workspace=setup["family"], title="Assigned to her", assignee=avery),
        Task.objects.create(user=avery, workspace=setup["family"], title="She added it"),
    ]
    Task.objects.create(user=aaron, workspace=setup["family"], title="Aaron's own")
    Task.objects.create(user=avery, workspace=setup["family"], title="Given to Aaron", assignee=aaron)
    Task.objects.create(user=avery, workspace=setup["personal"], title="Finished", completed_at=timezone.now())
    Task.objects.create(user=avery, workspace=setup["personal"], title="Archived", is_archived=True)
    Task.objects.create(user=aaron, workspace=ensure_personal_workspace(aaron), title="Not hers at all")

    found = my_work_tasks(avery)

    assert {t.title for t in found} == {t.title for t in mine}
    assert all(t.can_write for t in found)


@pytest.mark.django_db
def test_my_work_is_grouped_by_when(setup):
    avery, today = setup["avery"], timezone.localdate()
    personal = setup["personal"]

    def task(title, **fields):
        return Task.objects.create(user=avery, workspace=personal, title=title, **fields)

    task("Late", due_date=today - timedelta(days=2))
    task("Now", due_date=today)
    task("Soon", due_date=today + timedelta(days=3))
    task("Doing", status="in_progress")
    task("Someday")
    task("Far off", due_date=today + timedelta(days=30))

    groups = group_my_work(my_work_tasks(avery), today)

    assert [(g["label"], [t.title for t in g["tasks"]]) for g in groups] == [
        ("Overdue", ["Late"]),
        ("Today", ["Now"]),
        ("Next 7 days", ["Soon"]),
        ("In progress", ["Doing"]),
        ("Later", ["Far off", "Someday"]),
    ]


@pytest.mark.django_db
def test_my_work_is_home_and_completes_across_workspaces(client, setup):
    avery = setup["avery"]
    elsewhere = Task.objects.create(user=avery, workspace=setup["chores"], title="Take out bins",
                                    due_date=timezone.localdate())
    _login(client, avery, setup["personal"])

    assert client.get(reverse("home"))["Location"] == reverse("my_work:home")
    page = client.get(reverse("my_work:home")).content.decode()
    assert "Take out bins" in page and "Chores" in page
    assert f'href="{reverse("workspaces:inbox", args=[setup["chores"].pk])}?task={elsewhere.pk}"' in page

    response = client.post(reverse("my_work:complete", args=[elsewhere.pk]), HTTP_HX_REQUEST="true")

    assert response.status_code == 200
    assert json.loads(response["HX-Trigger"])["vtodoToast"] == "Done: Take out bins"
    elsewhere.refresh_from_db()
    assert elsewhere.status == "done" and elsewhere.completed_at is not None


@pytest.mark.django_db
def test_completing_needs_write_access(client, setup):
    avery, aaron = setup["avery"], setup["aaron"]
    family = setup["family"]
    Membership.objects.filter(workspace=family, user=avery).update(role=Membership.ROLE_VIEWER)
    theirs = Task.objects.create(user=aaron, workspace=family, title="Read only", assignee=avery)
    stranger = Task.objects.create(user=aaron, workspace=ensure_personal_workspace(aaron), title="Private")
    _login(client, avery, setup["personal"])

    assert client.post(reverse("my_work:complete", args=[theirs.pk])).status_code == 403
    assert client.post(reverse("my_work:complete", args=[stranger.pk])).status_code == 404
    page = client.get(reverse("my_work:home")).content.decode()
    assert "Read only" in page
    assert reverse("my_work:complete", args=[theirs.pk]) not in page


@pytest.mark.django_db
def test_opening_a_workspace_goes_to_the_last_view(client, setup):
    avery, chores = setup["avery"], setup["chores"]
    _login(client, avery, setup["personal"])
    client.get(reverse("boards:board"))

    response = client.get(reverse("workspaces:open", args=[chores.pk]) + "?task=12")

    assert response["Location"] == reverse("boards:board") + "?task=12"
    assert client.session[SESSION_KEY] == chores.pk
    assert client.get(reverse("workspaces:open", args=[chores.pk]) + "?view=calendar")["Location"] == reverse(
        "calendar:calendar"
    )
    stranger = create_shared_workspace(user=setup["aaron"], name="Not hers")
    assert client.get(reverse("workspaces:open", args=[stranger.pk])).status_code == 404


@pytest.mark.django_db
def test_the_sidebar_lists_each_workspace_with_its_inbox(client, setup):
    avery = setup["avery"]
    _login(client, avery, setup["chores"])
    client.get(reverse("workspaces:open", args=[setup["chores"].pk]))

    page = client.get(reverse("list:list")).content.decode()

    assert reverse("my_work:home") in page
    for workspace in ("personal", "chores", "family"):
        assert f'href="{reverse("workspaces:open", args=[setup[workspace].pk])}"' in page
        assert f'href="{reverse("workspaces:inbox", args=[setup[workspace].pk])}"' in page
    assert "project-group-link is-active" in page
    assert '<h1 class="page-heading">Chores</h1>' in page
    assert "New shared workspace" in page
