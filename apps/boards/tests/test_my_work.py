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
        ("In progress", ["Doing"]),
        ("Next 7 days", ["Soon"]),
        ("Later", ["Far off", "Someday"]),
    ]


@pytest.mark.django_db
def test_my_work_sections_order_and_collapsible_markup(client, setup):
    avery, today = setup["avery"], timezone.localdate()
    personal = setup["personal"]

    Task.objects.create(user=avery, workspace=personal, title="Late", due_date=today - timedelta(days=1))
    Task.objects.create(user=avery, workspace=personal, title="Now", due_date=today)
    Task.objects.create(user=avery, workspace=personal, title="Doing", status="in_progress")
    Task.objects.create(user=avery, workspace=personal, title="Soon", due_date=today + timedelta(days=3))
    Task.objects.create(user=avery, workspace=personal, title="Someday")
    _login(client, avery, personal)

    page = client.get(reverse("my_work:home")).content.decode()
    positions = [
        page.index('class="list-group my-work-overdue" open data-my-work-group="overdue"'),
        page.index('class="list-group my-work-today" open data-my-work-group="today"'),
        page.index('class="list-group my-work-doing" open data-my-work-group="doing"'),
        page.index('class="list-group my-work-upcoming" open data-my-work-group="upcoming"'),
        page.index('data-lazy-group="later"'),
    ]
    assert positions == sorted(positions)


@pytest.mark.django_db
def test_my_work_is_home_and_completes_across_workspaces(client, setup):
    avery = setup["avery"]
    elsewhere = Task.objects.create(user=avery, workspace=setup["chores"], title="Take out bins",
                                    due_date=timezone.localdate())
    _login(client, avery, setup["personal"])

    assert client.get(reverse("home"))["Location"] == reverse("my_work:home")
    page = client.get(reverse("my_work:home")).content.decode()
    assert "Take out bins" in page and "Chores" in page
    assert f'href="{reverse("workspaces:inbox", args=[setup["chores"].pk])}?task={elsewhere.pk}" data-panel-task="{elsewhere.pk}" data-panel-workspace="{setup["chores"].pk}"' in page

    response = client.post(reverse("my_work:complete", args=[elsewhere.pk]), HTTP_HX_REQUEST="true")

    assert response.status_code == 200
    assert json.loads(response["HX-Trigger"])["vtodoToast"] == "Done: Take out bins"
    body = response.content.decode()
    # The list and counts are redrawn so an emptied group (here, Today) goes away.
    assert 'id="my-work-list" hx-swap-oob="innerHTML"' in body
    assert 'id="my-work-kicker" hx-swap-oob="innerHTML"' in body
    assert "Take out bins" not in body and "due today" not in body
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
    # Undated, it's in Later: counted on the page, its row when opened.
    page = client.get(reverse("my_work:home")).content.decode()
    assert 'data-lazy-group="later"' in page and "Read only" not in page
    later = client.get(reverse("my_work:later")).content.decode()
    assert "Read only" in later
    assert reverse("my_work:complete", args=[theirs.pk]) not in later


@pytest.mark.django_db
def test_opening_a_workspace_goes_to_the_last_view(client, setup):
    avery, chores = setup["avery"], setup["chores"]
    _login(client, avery, setup["personal"])
    client.get(reverse("boards:board"))

    response = client.get(reverse("workspaces:open", args=[chores.pk]) + "?task=12")

    assert response["Location"] == reverse("boards:board") + "?task=12"
    assert client.session[SESSION_KEY] == chores.pk
    # Calendar isn't a workspace's view any more: a remembered one opens the List.
    assert client.get(reverse("workspaces:open", args=[chores.pk]) + "?view=calendar")["Location"] == reverse(
        "list:list"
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


FROM_MY_WORK = {"HTTP_HX_REQUEST": "true", "HTTP_HX_CURRENT_URL": "http://testserver/my-work/"}


def _in(workspace):
    """What the panel sends for a task opened from My work."""
    return {**FROM_MY_WORK, "HTTP_X_WORKSPACE_ID": str(workspace.pk)}


@pytest.mark.django_db
def test_the_panel_on_my_work_redraws_my_work(client, setup):
    """A task opened from My work stays on My work: what's done in its panel
    answers with My work's list, from any workspace, not a board's lanes."""
    avery = setup["avery"]
    task = Task.objects.create(user=avery, workspace=setup["chores"], title="Sweep porch")
    other = Task.objects.create(user=avery, workspace=setup["personal"], title="Call the vet", due_date=timezone.localdate())
    _login(client, avery, setup["personal"])

    # Opened from My work, a task from another workspace shows in the panel
    # without making that workspace the active one.
    assert client.get(reverse("boards:task-panel", args=[task.pk]), **FROM_MY_WORK).status_code == 404
    panel = client.get(reverse("boards:task-panel", args=[task.pk]), **_in(setup["chores"]))
    assert panel.status_code == 200 and "Sweep porch" in panel.content.decode()
    assert client.session[SESSION_KEY] == setup["personal"].pk

    saved = client.post(
        reverse("boards:task-panel-update", args=[task.pk]),
        {"title": "Sweep the porch", "notes": "", "tags": "", "due_date": timezone.localdate().isoformat()},
        HTTP_HX_TARGET="task-panel-content",
        **_in(setup["chores"]),
    ).content.decode()
    assert 'id="my-work-list" hx-swap-oob="innerHTML"' in saved
    assert 'id="my-work-kicker" hx-swap-oob="innerHTML"' in saved
    assert "2 due today" in saved
    assert "Sweep the porch" in saved and "Call the vet" in saved
    assert "task-panel-header" in saved  # the panel, redrawn
    assert "lane" not in saved.split('id="my-work-list"')[0]

    completed = client.post(
        reverse("boards:task-move", args=[task.pk]), {"new_status": "done"}, **_in(setup["chores"])
    ).content.decode()
    assert "task-panel-header" not in completed  # the panel closes itself
    assert "Sweep the porch" not in completed and "Call the vet" in completed

    deleted = client.post(reverse("boards:task-delete", args=[other.pk]), **_in(setup["personal"])).content.decode()
    assert not Task.objects.filter(pk=other.pk).exists()
    assert "Nothing on your plate" in deleted


@pytest.mark.django_db
def test_moving_a_task_from_my_work_keeps_its_panel_open(client, setup):
    avery = setup["avery"]
    task = Task.objects.create(user=avery, workspace=setup["personal"], title="Fix the gate")
    _login(client, avery, setup["personal"])

    response = client.post(
        reverse("boards:task-workspace", args=[task.pk]),
        {"destination": str(setup["chores"].pk)},
        HTTP_HX_TARGET="task-panel-content",
        **_in(setup["personal"]),
    )

    assert response.status_code == 200, response.content
    body = response.content.decode()
    assert "Moved to" not in body and "task-panel-header" in body
    assert 'id="my-work-list" hx-swap-oob="innerHTML"' in body and "Chores" in body
    task.refresh_from_db()
    assert task.workspace_id == setup["chores"].pk


@pytest.mark.django_db
def test_a_new_task_from_my_work_lands_on_my_work(client, setup):
    """My work has its own New task button. The task goes in the active
    workspace and the answer is My work's list, not a board's lanes."""
    avery = setup["avery"]
    _login(client, avery, setup["personal"])

    page = client.get(reverse("my_work:home")).content.decode()
    assert "data-new-task" in page

    form = client.get(reverse("boards:task-panel-create"), **FROM_MY_WORK).content.decode()
    assert "New task in Personal" in form

    created = client.post(
        reverse("boards:task-panel-create"),
        {"title": "Buy stamps", "due_date": timezone.localdate().isoformat()},
        **FROM_MY_WORK,
    )
    assert created.status_code == 200, created.content
    body = created.content.decode()
    task = Task.objects.get(title="Buy stamps")
    assert task.workspace_id == setup["personal"].pk
    assert 'id="my-work-list" hx-swap-oob="innerHTML"' in body and "Buy stamps" in body
    assert "1 due today" in body
    assert "task-panel-header" in body  # the new task, open in the panel
    assert "lane" not in body.split('id="my-work-list"')[0]


@pytest.mark.django_db
def test_my_work_hides_new_task_without_write_access(client, setup):
    aaron = setup["aaron"]
    family = setup["family"]
    viewer = User.objects.create_user(username="viewer", display_name="Viewer")
    Membership.objects.create(workspace=family, user=viewer, role=Membership.ROLE_VIEWER)
    _login(client, viewer, family)
    assert "data-new-task" not in client.get(reverse("my_work:home")).content.decode()
    _login(client, aaron, family)
    assert "data-new-task" in client.get(reverse("my_work:home")).content.decode()


@pytest.mark.django_db
def test_later_is_counted_and_comes_a_page_at_a_time(client, setup):
    from apps.boards.views_my_work import LAZY_PAGE

    avery, personal = setup["avery"], setup["personal"]
    today = timezone.localdate()
    for i in range(LAZY_PAGE + 3):
        Task.objects.create(user=avery, workspace=personal, title=f"Someday {i:02d}", order=i)
    Task.objects.create(user=avery, workspace=personal, title="Far off", due_date=today + timedelta(days=30))
    Task.objects.create(user=avery, workspace=personal, title="Soon", due_date=today + timedelta(days=2))
    _login(client, avery, personal)

    page = client.get(reverse("my_work:home")).content.decode()
    assert "Soon" in page and "Far off" not in page and "Someday" not in page
    assert f'<span class="column-badge">{LAZY_PAGE + 4}</span>' in page

    first = client.get(reverse("my_work:later")).content.decode()
    assert first.index("Far off") < first.index("Someday 00")  # dated first
    assert first.count('class="task-row"') == LAZY_PAGE
    assert f"{reverse('my_work:later')}?page=2" in first
    second = client.get(reverse("my_work:later"), {"page": 2}).content.decode()
    assert second.count('class="task-row"') == 4 and "?page=3" not in second


@pytest.mark.django_db
def test_the_frame_has_search_and_the_phone_bar(client, setup):
    avery = setup["avery"]
    _login(client, avery, setup["personal"])
    page = client.get(reverse("my_work:home")).content.decode()
    assert 'class="sidebar-search"' in page and 'name="q"' in page
    bar = page.split('class="bottombar"')[1].split("</nav>")[0]
    for name in ("My work", "Calendar", "Search", "Browse"):
        assert f"<span>{name}</span>" in bar, name
    assert "data-new-task" in bar and 'href="/my-work/" aria-current="page"' in bar
    assert 'class="mobile-bar"' not in page  # Browse replaced the top bar's menu


@pytest.mark.django_db
def test_searching_from_the_sidebar_searches_the_workspace_list(client, setup):
    avery, personal = setup["avery"], setup["personal"]
    Task.objects.create(user=avery, workspace=personal, title="Call the vet")
    Task.objects.create(user=avery, workspace=personal, title="Buy stamps")
    _login(client, avery, personal)
    page = client.get(reverse("list:list"), {"q": "vet"}).content.decode()
    main = page.split('id="task-list-content"')[1]
    assert "Call the vet" in main and "Buy stamps" not in main


@pytest.mark.django_db
def test_the_app_switcher_goes_to_vjournal(client, setup, settings):
    _login(client, setup["avery"], setup["personal"])
    settings.VJOURNAL_URL = "https://vjournal.example.test/"
    page = client.get(reverse("my_work:home")).content.decode()
    switcher = page.split('class="user-menu app-switcher"')[1].split("</div>\n        </div>")[0]
    assert 'href="https://vjournal.example.test/"' in switcher and ">vJournal<" in switcher
    assert 'aria-current="true"' in switcher  # vTodo, where you are
    # The other app opens in a new tab, so you keep your place here.
    assert 'href="https://vjournal.example.test/" target="_blank" rel="noopener"' in switcher
    # Without an address there's nowhere to switch to, so no switcher.
    settings.VJOURNAL_URL = "/"
    assert "app-switcher" not in client.get(reverse("my_work:home")).content.decode()
