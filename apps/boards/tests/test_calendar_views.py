import calendar as calendar_module
import re
from datetime import date, time, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.boards.models import Board
from apps.tasks.models import Task
from apps.users.models import User

from .test_views import logged_in_client, user_with_board  # noqa: F401


# ---------------------------------------------------------------------------
# CalendarView -- context shape, month math
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_calendar_view_200s_with_expected_context_keys(logged_in_client):
    client, _ = logged_in_client
    response = client.get(reverse("calendar:calendar"))
    assert response.status_code == 200
    for key in (
        "weeks", "undated_count", "undated_url", "month_label", "year", "month",
        "prev_link", "today_link", "next_link", "scope", "everyone", "scope_groups",
    ):
        assert key in response.context, f"missing context key: {key}"


@pytest.mark.django_db
def test_calendar_view_defaults_to_current_month(logged_in_client):
    client, _ = logged_in_client
    today = timezone.localdate()
    response = client.get(reverse("calendar:calendar"))
    assert response.context["year"] == today.year
    assert response.context["month"] == today.month


@pytest.mark.django_db
def test_calendar_view_honors_year_month_query_params(logged_in_client):
    client, _ = logged_in_client
    response = client.get(reverse("calendar:calendar"), {"year": 2026, "month": 2})
    assert response.context["year"] == 2026
    assert response.context["month"] == 2
    assert response.context["prev_link"] == "?year=2026&month=1"
    assert response.context["next_link"] == "?year=2026&month=3"


@pytest.mark.django_db
def test_calendar_view_garbage_month_falls_back_to_today(logged_in_client):
    client, _ = logged_in_client
    today = timezone.localdate()
    response = client.get(reverse("calendar:calendar"), {"year": "nope", "month": "13"})
    assert response.context["year"] == today.year
    assert response.context["month"] == today.month


@pytest.mark.django_db
def test_calendar_row_count_matches_stdlib_month_grid(logged_in_client):
    """weeks length matches calendar.Calendar(firstweekday=6).monthdatescalendar
    (Sunday-start) -- covers both 4/5-row and 6-row months without hardcoding
    which real months those are."""
    client, _ = logged_in_client
    for year, month in ((2026, 2), (2026, 8)):
        expected = calendar_module.Calendar(firstweekday=6).monthdatescalendar(year, month)
        response = client.get(reverse("calendar:calendar"), {"year": year, "month": month})
        assert len(response.context["weeks"]) == len(expected)


@pytest.mark.django_db
def test_calendar_weeks_start_on_sunday(logged_in_client):
    client, _ = logged_in_client
    response = client.get(reverse("calendar:calendar"), {"year": 2026, "month": 4})
    for week in response.context["weeks"]:
        assert week[0]["date"].weekday() == 6  # Sunday
        assert week[-1]["date"].weekday() == 5  # Saturday


@pytest.mark.django_db
def test_task_on_adjacent_month_day_appears_in_its_visible_cell(logged_in_client):
    """A task due on a leading/trailing day from an adjacent month, but still shown
    in the visible grid, appears in that cell (not silently dropped)."""
    client, user = logged_in_client
    weeks = calendar_module.Calendar(firstweekday=6).monthdatescalendar(2026, 4)
    leading_day = weeks[0][0]
    assert leading_day.month != 4  # sanity: actually a leading day from March

    Task.objects.create(user=user, title="Leading day task", status="todo", due_date=leading_day)
    response = client.get(reverse("calendar:calendar"), {"year": 2026, "month": 4})

    first_cell = response.context["weeks"][0][0]
    assert first_cell["date"] == leading_day
    assert first_cell["in_month"] is False
    titles = [t.title for t in first_cell["tasks"]]
    assert "Leading day task" in titles


# ---------------------------------------------------------------------------
# Task bucketing: undated pane, done/overdue, sort order, overflow
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_undated_tasks_are_counted_then_fetched_when_opened(logged_in_client):
    client, user = logged_in_client
    today = timezone.localdate()
    Task.objects.create(user=user, title="No date", status="todo")
    dated = Task.objects.create(user=user, title="Has date", status="todo", due_date=today)

    response = client.get(reverse("calendar:calendar"))
    assert response.context["undated_count"] == 1
    assert "No date" not in response.content.decode()  # only counted
    undated = client.get(response.context["undated_url"]).content.decode()
    assert "No date" in undated and "Has date" not in undated

    all_cell_tasks = [t for week in response.context["weeks"] for cell in week for t in cell["tasks"]]
    assert dated in all_cell_tasks


@pytest.mark.django_db
def test_overdue_tasks_show_and_done_ones_dont(logged_in_client):
    """Like My work: what's still to do, overdue included."""
    client, user = logged_in_client
    today = timezone.localdate()
    yesterday = today - timedelta(days=1)
    Task.objects.create(
        user=user, title="Done yesterday", status="done", due_date=yesterday,
        completed_at=timezone.now(),
    )
    Task.objects.create(user=user, title="Overdue open", status="todo", due_date=yesterday)

    response = client.get(reverse("calendar:calendar"))
    all_cell_tasks = [t for week in response.context["weeks"] for cell in week for t in cell["tasks"]]
    titles = [t.title for t in all_cell_tasks]
    assert "Done yesterday" not in titles
    assert "Overdue open" in titles


@pytest.mark.django_db
def test_day_sort_order_all_day_before_timed_then_chronological(logged_in_client):
    client, user = logged_in_client
    today = timezone.localdate()
    Task.objects.create(user=user, title="Late timed", status="todo", due_date=today, due_time=time(15, 0))
    Task.objects.create(user=user, title="All day", status="todo", due_date=today)
    Task.objects.create(user=user, title="Early timed", status="todo", due_date=today, due_time=time(9, 0))

    response = client.get(reverse("calendar:calendar"))
    today_cell = next(
        cell for week in response.context["weeks"] for cell in week if cell["date"] == today
    )
    titles = [t.title for t in today_cell["tasks"]]
    assert titles == ["All day", "Early timed", "Late timed"]


@pytest.mark.django_db
def test_day_overflow_truncates_and_counts_remainder(logged_in_client):
    client, user = logged_in_client
    today = timezone.localdate()
    for i in range(5):
        Task.objects.create(user=user, title=f"Task {i}", status="todo", due_date=today)

    response = client.get(reverse("calendar:calendar"))
    today_cell = next(
        cell for week in response.context["weeks"] for cell in week if cell["date"] == today
    )
    assert len(today_cell["tasks"]) == 3
    assert len(today_cell["overflow_tasks"]) == 2
    assert today_cell["overflow_count"] == 2


# ---------------------------------------------------------------------------
# Filters shared with board (session-keyed by board.pk)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# TaskRescheduleView
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_reschedule_sets_due_date(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Movable", status="todo")
    new_date = timezone.localdate() + timedelta(days=3)

    response = client.post(
        reverse("calendar:task-reschedule", args=[task.pk]),
        {"due_date": new_date.isoformat()},
    )
    task.refresh_from_db()

    assert response.status_code == 200
    assert task.due_date == new_date


@pytest.mark.django_db
def test_reschedule_empty_string_clears_due_date_and_time(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(
        user=user, title="Movable", status="todo",
        due_date=timezone.localdate(), due_time=time(9, 0),
    )

    response = client.post(reverse("calendar:task-reschedule", args=[task.pk]), {"due_date": ""})
    task.refresh_from_db()

    assert response.status_code == 200
    assert task.due_date is None
    assert task.due_time is None


@pytest.mark.django_db
def test_reschedule_malformed_date_returns_422(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Movable", status="todo")

    response = client.post(reverse("calendar:task-reschedule", args=[task.pk]), {"due_date": "not-a-date"})
    assert response.status_code == 422


@pytest.mark.django_db
def test_reschedule_keeps_the_month_being_viewed(logged_in_client):
    """The reschedule POST carries no ?year=&month= of its own -- the response
    must reflect the month named in HX-Current-URL, not silently jump to today's
    month or the new due date's month."""
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Movable", status="todo", due_date=date(2026, 6, 15))

    response = client.post(
        reverse("calendar:task-reschedule", args=[task.pk]),
        {"due_date": ""},
        HTTP_HX_CURRENT_URL="http://testserver/calendar/?year=2026&month=6",
    )
    assert response.status_code == 200
    assert response.context["year"] == 2026
    assert response.context["month"] == 6


# ---------------------------------------------------------------------------
# Cross-cutting fix: page-aware rendering via HX-Current-URL
# ---------------------------------------------------------------------------


def _calendar_current_url(**params):
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    return f"http://testserver/calendar/?{qs}" if qs else "http://testserver/calendar/"


@pytest.mark.django_db
def test_task_move_from_calendar_page_rerenders_calendar_not_board(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Movable status", status="todo")

    response = client.post(
        reverse("boards:task-move", args=[task.pk]),
        {"new_status": "in_progress"},
        HTTP_HX_CURRENT_URL=_calendar_current_url(year=2026, month=6),
    )
    content = response.content.decode()
    assert response.status_code == 200
    assert "calendar-month-grid" in content
    assert "board-column" not in content


@pytest.mark.django_db
def test_task_move_from_board_page_rerenders_board_not_calendar(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Movable status", status="todo")

    response = client.post(
        reverse("boards:task-move", args=[task.pk]),
        {"new_status": "in_progress"},
        HTTP_HX_CURRENT_URL="http://testserver/board/",
    )
    content = response.content.decode()
    assert response.status_code == 200
    assert "board-column" in content
    assert "calendar-month-grid" not in content


@pytest.mark.django_db
def test_mark_complete_from_panel_on_calendar_page_refreshes_calendar(logged_in_client):
    """Regression test for the bug this refactor targets: the panel's 'Mark
    complete' button posts with hx-target=#task-list-content (not
    #task-panel-content), so it must land in TaskMoveView's non-panel branch --
    which, pre-fix, always re-rendered board columns even when viewed from
    /calendar/, silently failing to refresh the visible page."""
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Finish me", status="todo")

    response = client.post(
        reverse("boards:task-move", args=[task.pk]),
        {"new_status": "done"},
        HTTP_HX_TARGET="task-list-content",
        HTTP_HX_CURRENT_URL=_calendar_current_url(),
    )
    task.refresh_from_db()
    content = response.content.decode()

    assert response.status_code == 200
    assert task.completed_at is not None
    assert "calendar-month-grid" in content
    assert "board-column" not in content


# ---------------------------------------------------------------------------
# Task panel: due_date pre-fill, origin-aware responses
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_task_panel_create_get_honors_due_date_param(logged_in_client):
    client, _ = logged_in_client
    response = client.get(reverse("boards:task-panel-create"), {"due_date": "2026-09-20"})
    assert response.status_code == 200
    assert 'value="2026-09-20"' in response.content.decode()


@pytest.mark.django_db
def test_task_panel_create_post_from_calendar_returns_calendar_oob(logged_in_client):
    client, _ = logged_in_client
    response = client.post(
        reverse("boards:task-panel-create"),
        {"title": "Quick add", "due_date": "", "tags": "",
         "recurrence_days": "", "recurrence_from": "completion"},
        HTTP_HX_CURRENT_URL=_calendar_current_url(),
    )
    content = response.content.decode()
    assert response.status_code == 200
    assert "calendar-month-grid" in content
    assert "board-column" not in content


@pytest.mark.django_db
def test_task_panel_create_post_from_board_returns_board_oob(logged_in_client):
    client, _ = logged_in_client
    response = client.post(
        reverse("boards:task-panel-create"),
        {"title": "Quick add", "due_date": "", "tags": "",
         "recurrence_days": "", "recurrence_from": "completion"},
        HTTP_HX_CURRENT_URL="http://testserver/board/",
    )
    content = response.content.decode()
    assert response.status_code == 200
    assert "board-column" in content
    assert "calendar-month-grid" not in content


@pytest.mark.django_db
def test_task_panel_update_from_calendar_oob_uses_compact_card(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Editable", status="todo", due_date=timezone.localdate())

    response = client.post(
        reverse("boards:task-panel-update", args=[task.pk]),
        {"title": "Editable", "notes": "", "due_date": timezone.localdate().isoformat(), "tags": "",
         "recurrence_days": "", "recurrence_from": "completion"},
        HTTP_HX_CURRENT_URL=_calendar_current_url(),
    )
    content = response.content.decode()
    assert response.status_code == 200
    assert "task-card--compact" in content


@pytest.mark.django_db
def test_task_panel_update_from_board_oob_uses_full_card(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Editable", status="todo")

    response = client.post(
        reverse("boards:task-panel-update", args=[task.pk]),
        {"title": "Editable", "notes": "", "due_date": "", "tags": "",
         "recurrence_days": "", "recurrence_from": "completion"},
        HTTP_HX_CURRENT_URL="http://testserver/board/",
    )
    content = response.content.decode()
    assert response.status_code == 200
    assert "task-card--compact" not in content


# ---------------------------------------------------------------------------
# Nav
# ---------------------------------------------------------------------------


def _calendar_nav_link_html(content):
    match = re.search(r'<a class="[^"]*" href="/calendar/"[^>]*>.*?Calendar</span></a>', content)
    assert match, "calendar nav link not found"
    return match.group(0)


@pytest.mark.django_db
def test_calendar_nav_link_active_on_calendar_page(logged_in_client):
    client, _ = logged_in_client
    response = client.get(reverse("calendar:calendar"))
    assert "is-active" in _calendar_nav_link_html(response.content.decode())  # in the sidebar, under My work


@pytest.mark.django_db
def test_calendar_nav_link_inactive_on_board_page(logged_in_client):
    client, _ = logged_in_client
    response = client.get(reverse("boards:board"))
    assert "is-active" not in _calendar_nav_link_html(response.content.decode())


# ---------------------------------------------------------------------------
# Every workspace: yours, everyone's, one scope
# ---------------------------------------------------------------------------


@pytest.fixture
def two_workspaces(db):
    from apps.tasks.models import Project
    from apps.workspaces.models import Membership
    from apps.workspaces.services import create_shared_workspace, ensure_personal_workspace

    me = User.objects.create_user(username="me", display_name="Me")
    avery = User.objects.create_user(username="avery", display_name="Avery")
    personal = ensure_personal_workspace(me)
    family = create_shared_workspace(user=me, name="Family")
    Membership.objects.create(workspace=family, user=avery, role=Membership.ROLE_MEMBER)
    house = Project.objects.create(workspace=family, name="House", created_by=me)
    day = date(2026, 6, 10)
    Task.objects.create(user=me, workspace=personal, title="Dentist", due_date=day)
    Task.objects.create(user=me, workspace=family, project=house, title="Gutters", due_date=day)
    Task.objects.create(user=avery, workspace=family, title="Avery's thing", due_date=day)
    return {"me": me, "avery": avery, "personal": personal, "family": family, "house": house}


def _titles(response):
    return sorted(t.title for week in response.context["weeks"] for cell in week for t in cell["tasks"] + cell["overflow_tasks"])


@pytest.mark.django_db
def test_the_calendar_is_yours_from_every_workspace(client, two_workspaces):
    client.force_login(two_workspaces["me"])
    june = {"year": 2026, "month": 6}
    # Yours, as My work counts it: your Personal task and the Family task you
    # made, not Avery's.
    assert _titles(client.get(reverse("calendar:calendar"), june)) == ["Dentist", "Gutters"]
    # Everyone's adds hers.
    assert _titles(client.get(reverse("calendar:calendar"), {**june, "everyone": "1"})) == [
        "Avery's thing", "Dentist", "Gutters",
    ]
    family, house = two_workspaces["family"], two_workspaces["house"]
    scoped = client.get(reverse("calendar:calendar"), {**june, "everyone": "1", "scope": f"ws:{family.pk}"})
    assert _titles(scoped) == ["Avery's thing", "Gutters"]
    inbox = client.get(reverse("calendar:calendar"), {**june, "everyone": "1", "scope": f"ws:{family.pk}:inbox"})
    assert _titles(inbox) == ["Avery's thing"]
    project = client.get(reverse("calendar:calendar"), {**june, "scope": f"ws:{family.pk}:p:{house.pk}"})
    assert _titles(project) == ["Gutters"]
    # The month links keep the filters.
    assert "scope=ws" in scoped.context["next_link"] and "everyone=1" in scoped.context["next_link"]


@pytest.mark.django_db
def test_a_scope_that_isnt_yours_is_every_workspace(client, two_workspaces):
    from apps.workspaces.services import ensure_personal_workspace

    stranger = User.objects.create_user(username="stranger")
    theirs = ensure_personal_workspace(stranger)
    Task.objects.create(user=stranger, workspace=theirs, title="Not yours", due_date=date(2026, 6, 10))
    client.force_login(two_workspaces["me"])
    page = client.get(reverse("calendar:calendar"), {"year": 2026, "month": 6, "everyone": "1", "scope": f"ws:{theirs.pk}"})
    assert "Not yours" not in _titles(page) and "Dentist" in _titles(page)


@pytest.mark.django_db
def test_a_card_opens_in_its_own_workspace(client, two_workspaces):
    client.force_login(two_workspaces["me"])
    page = client.get(reverse("calendar:calendar"), {"year": 2026, "month": 6}).content.decode()
    gutters = Task.objects.get(title="Gutters")
    assert f'data-panel-task="{gutters.pk}" data-panel-workspace="{two_workspaces["family"].pk}"' in page


@pytest.mark.django_db
def test_dragging_a_task_from_another_workspace(client, two_workspaces):
    """The drag carries no workspace: the task's own decides, and the
    calendar comes back with the filters it had."""
    me, family = two_workspaces["me"], two_workspaces["family"]
    client.force_login(me)
    gutters = Task.objects.get(title="Gutters")
    response = client.post(
        reverse("calendar:task-reschedule", args=[gutters.pk]),
        {"due_date": "2026-06-20"},
        HTTP_HX_REQUEST="true",
        HTTP_HX_CURRENT_URL=f"http://testserver/calendar/?year=2026&month=6&everyone=1&scope=ws:{family.pk}",
    )
    assert response.status_code == 200, response.content
    gutters.refresh_from_db()
    assert gutters.due_date == date(2026, 6, 20)
    assert response.context["everyone"] and response.context["scope"] == f"ws:{family.pk}"

    # A workspace you only view: no.
    from apps.workspaces.models import Membership

    viewer = User.objects.create_user(username="viewer")
    Membership.objects.create(workspace=family, user=viewer, role=Membership.ROLE_VIEWER)
    client.force_login(viewer)
    assert client.post(reverse("calendar:task-reschedule", args=[gutters.pk]), {"due_date": ""}).status_code == 403
    stranger = User.objects.create_user(username="stranger2")
    client.force_login(stranger)
    assert client.post(reverse("calendar:task-reschedule", args=[gutters.pk]), {"due_date": ""}).status_code == 404


@pytest.mark.django_db
def test_list_and_board_no_longer_have_a_calendar_tab(logged_in_client):
    client, _ = logged_in_client
    for name in ("list:list", "boards:board"):
        tabs = client.get(reverse(name)).content.decode().split('class="view-tabs"')[1].split("</nav>")[0]
        assert "/calendar/" not in tabs, name


@pytest.mark.django_db
def test_a_new_task_from_a_day_shows_its_date_in_the_panel(client, two_workspaces):
    """The day's + makes the task in the active workspace, due that day, and
    the panel says so (the date used to come back blank)."""
    client.force_login(two_workspaces["me"])
    response = client.post(
        reverse("boards:task-panel-create"),
        {"title": "Pick up the turkey", "due_date": f"{timezone.localdate().year + 1}-11-25"},
        HTTP_HX_REQUEST="true",
        HTTP_HX_CURRENT_URL=f"http://testserver/calendar/?year={timezone.localdate().year + 1}&month=11",
    )
    assert response.status_code == 200, response.content
    body = response.content.decode()
    # Another year's date says its year.
    assert f"Nov 25, {timezone.localdate().year + 1}" in body
    assert 'data-panel-task="' in body.split('id="task-list-content"')[1]  # the calendar, redrawn
    assert Task.objects.get(title="Pick up the turkey").workspace_id == two_workspaces["personal"].pk


@pytest.mark.django_db
def test_no_due_date_follows_the_calendars_filters_and_pages(client, two_workspaces):
    from apps.boards.views_my_work import LAZY_PAGE

    me, avery, family = two_workspaces["me"], two_workspaces["avery"], two_workspaces["family"]
    Task.objects.create(user=me, workspace=two_workspaces["personal"], title="My undated")
    Task.objects.create(user=avery, workspace=family, title="Avery undated")
    for i in range(LAZY_PAGE):
        Task.objects.create(user=me, workspace=family, title=f"Family undated {i:02d}")
    client.force_login(me)

    mine = client.get(reverse("calendar:calendar"), {"year": 2026, "month": 6})
    assert mine.context["undated_count"] == LAZY_PAGE + 1  # not Avery's
    everyone = client.get(reverse("calendar:calendar"), {"year": 2026, "month": 6, "everyone": "1", "scope": f"ws:{family.pk}"})
    assert everyone.context["undated_count"] == LAZY_PAGE + 1  # Family only, Avery's too
    url = everyone.context["undated_url"]
    assert f"scope=ws%3A{family.pk}" in url and "everyone=1" in url
    first = client.get(url).content.decode()
    assert "My undated" not in first and first.count('class="task-row"') == LAZY_PAGE
    assert 'draggable="true"' in first  # rows drag onto a day
    assert "page=2" in first and "everyone=1" in first
    second = client.get(url + "&page=2").content.decode()
    assert second.count('class="task-row"') == 1


@pytest.mark.django_db
def test_a_phone_gets_the_month_as_a_list(client, two_workspaces):
    """The agenda: this month's days that have tasks, every task (not just
    the three a cell shows), in day order, with the calendar's filters."""
    me = two_workspaces["me"]
    personal = two_workspaces["personal"]
    for i in range(4):
        Task.objects.create(user=me, workspace=personal, title=f"Busy {i}", due_date=date(2026, 6, 12))
    Task.objects.create(user=me, workspace=personal, title="Next month", due_date=date(2026, 7, 1))
    client.force_login(me)

    response = client.get(reverse("calendar:calendar"), {"year": 2026, "month": 6})
    agenda = response.context["agenda"]
    assert [day["date"] for day in agenda] == [date(2026, 6, 10), date(2026, 6, 12)]
    assert [t.title for t in agenda[1]["tasks"]] == ["Busy 0", "Busy 1", "Busy 2", "Busy 3"]
    assert "Next month" not in [t.title for day in agenda for t in day["tasks"]]  # in the grid's last row, not this month
    page = response.content.decode()
    assert 'class="calendar-agenda"' in page and "Fri, Jun 12" in page

    everyone = client.get(reverse("calendar:calendar"), {"year": 2026, "month": 6, "everyone": "1"})
    assert "Avery's thing" in [t.title for day in everyone.context["agenda"] for t in day["tasks"]]

    empty = client.get(reverse("calendar:calendar"), {"year": 2026, "month": 1}).content.decode()
    assert "Nothing due in January 2026." in empty
