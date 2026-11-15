import json
import pytest
from datetime import date, timedelta
from django.urls import reverse
from django.utils import timezone

from apps.boards.models import Board, Column
from apps.boards.views import _render_markdown
from apps.tasks.models import Task, TaskStatus
from apps.users.models import User


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def user_with_board(db):
    user = User.objects.create_user()
    return user


@pytest.fixture
def logged_in_client(client, user_with_board):
    client.force_login(user_with_board)
    return client, user_with_board


# ---------------------------------------------------------------------------
# Board task search
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(("title", "notes", "query"), [
    ("Plan release", "", "release"),
    ("Planning", "Prepare the release checklist", "release"),
    ("Plan RELEASE", "", "ReLeAsE"),
    ("Planning", "Prepare the RELEASE checklist", "ReLeAsE"),
])
def test_board_search_matches_title_or_notes(logged_in_client, title, notes, query):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    matching = Task.objects.create(user=user, title=title, notes=notes, status="todo")
    Task.objects.create(user=user, title="Unrelated", status="todo")

    response = client.post(reverse("boards:board-filter"), {"board_id": board.pk, "q": f"  {query}  "})

    assert response.status_code == 200
    tasks = [task for lane in response.context["lanes"] for task in lane["tasks"]]
    assert tasks == [matching]
    assert client.session["board_filter"][str(board.pk)]["q"] == query
    assert response.context["active_filter_count"] == 1
    assert response.context["hidden_task_count"] == 1
    html = response.content.decode()
    assert 'hx-swap-oob="true"' in html
    assert "HX-Trigger-After-Swap" not in response
    assert 'hx-preserve' in html
    assert 'filter-count-badge">1</span>' in html
    assert "1 of 2 hidden" in html

    response = client.get(reverse("boards:board"))
    assert response.context["visible_task_count"] == 1
    assert response.context["active_filter"]["q"] == query


@pytest.mark.django_db
def test_board_search_combines_with_tag_filter(logged_in_client):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    matching = Task.objects.create(user=user, title="Release bug", tags=["bug"], status="todo")
    Task.objects.create(user=user, title="Release feature", tags=["feature"], status="todo")
    Task.objects.create(user=user, title="Other bug", tags=["bug"], status="todo")

    response = client.post(reverse("boards:board-filter"), {
        "board_id": board.pk, "q": "release", "tags": ["bug"],
    })

    tasks = [task for lane in response.context["lanes"] for task in lane["tasks"]]
    assert tasks == [matching]
    assert response.context["active_filter_count"] == 2
    assert response.context["hidden_task_count"] == 2


@pytest.mark.django_db
@pytest.mark.parametrize("query", ["", "   "])
def test_board_empty_search_is_not_an_active_filter(logged_in_client, query):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    Task.objects.create(user=user, title="First", status="todo")
    Task.objects.create(user=user, title="Second", status="todo")

    response = client.post(reverse("boards:board-filter"), {"board_id": board.pk, "q": query})

    assert response.context["visible_task_count"] == 2
    assert response.context["active_filter_count"] == 0
    assert response.context["hidden_task_count"] == 0
    assert client.session["board_filter"][str(board.pk)]["q"] == ""


@pytest.mark.django_db
def test_board_clear_filters_clears_search(logged_in_client):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    Task.objects.create(user=user, title="Release", status="todo")
    Task.objects.create(user=user, title="Other", status="todo")
    response = client.post(reverse("boards:board-filter"), {"board_id": board.pk, "q": "release"})
    assert "Clear filters" in response.content.decode()
    assert "Save view" in response.content.decode()

    response = client.post(reverse("boards:board-filter"), {"board_id": board.pk})

    assert client.session["board_filter"][str(board.pk)]["q"] == ""
    assert response.context["active_filter_count"] == 0
    assert response.context["visible_task_count"] == 2
    assert json.loads(response["HX-Trigger-After-Swap"]) == {"boardSearchSync": {"q": ""}}
    assert 'value=""' in response.content.decode()


@pytest.mark.django_db
def test_board_search_input_renders_in_header(logged_in_client):
    client, _ = logged_in_client
    response = client.get(reverse("boards:board"))
    html = response.content.decode()
    slot = html[html.index('id="board-filter"'):]
    assert slot.index('id="board-filter-q"') < slot.index("filter-bar-trigger")
    assert 'placeholder="Search tasks"' in slot
    assert 'aria-label="Search tasks"' in slot
    assert 'form="board-filter-form"' in slot
    assert 'hx-include="#board-filter-form"' in slot
    assert 'hx-trigger="input changed delay:300ms"' in slot
    assert "hx-preserve" in slot
    assert 'hx-sync="this:replace"' in slot


@pytest.mark.django_db
@pytest.mark.parametrize("url_name", ["boards:board-filter-add-tag", "boards:board-filter-exclude-tag"])
def test_board_tag_shortcuts_preserve_search(logged_in_client, url_name):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    client.post(reverse("boards:board-filter"), {"board_id": board.pk, "q": "release"})

    response = client.post(reverse(url_name), {"board_id": board.pk, "tag": "bug"})

    assert response.status_code == 200
    assert client.session["board_filter"][str(board.pk)]["q"] == "release"
    assert response.context["active_filter_count"] == 2


@pytest.mark.django_db
def test_board_saved_view_includes_search(logged_in_client):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    client.post(reverse("boards:board-filter"), {"board_id": board.pk, "q": "release", "tags": ["bug"]})
    response = client.post(reverse("boards:filter-save"), {"board_id": board.pk, "name": "Release bugs"})
    saved_filter = board.saved_filters.get(name="Release bugs")
    assert saved_filter.filter_config["q"] == "release"
    assert response.context["active_saved_filter_name"] == "Release bugs"

    response = client.post(reverse("boards:board-filter"), {"board_id": board.pk, "q": "other", "tags": ["bug"]})
    assert response.context["active_saved_filter_name"] is None

    response = client.post(reverse("boards:filter-load", args=[saved_filter.pk]))
    assert client.session["board_filter"][str(board.pk)]["q"] == "release"
    assert response.context["active_saved_filter_name"] == "Release bugs"
    assert json.loads(response["HX-Trigger-After-Swap"]) == {"boardSearchSync": {"q": "release"}}
    assert 'value="release"' in response.content.decode()


def _set_session_filter(client, board, config):
    session = client.session
    session["board_filter"] = {str(board.pk): config}
    session.save()


@pytest.mark.django_db
def test_saved_view_keeps_the_list_layout(logged_in_client):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    layout = {"sort": "due", "sort_dir": "desc", "group": "tag", "show_done": False}
    _set_session_filter(client, board, {"tags": ["bug"], **layout})

    client.post(reverse("boards:filter-save"), {"board_id": board.pk, "name": "Bugs by tag"})
    saved_filter = board.saved_filters.get(name="Bugs by tag")
    assert saved_filter.filter_config | layout == saved_filter.filter_config

    _set_session_filter(client, board, {})
    client.post(reverse("boards:filter-load", args=[saved_filter.pk]))
    stored = client.session["board_filter"][str(board.pk)]
    assert stored | layout == stored


@pytest.mark.django_db
def test_board_filter_bar_keeps_the_layout_and_show_done(logged_in_client):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    _set_session_filter(client, board, {"sort": "title", "group": "status", "show_done": False})

    response = client.post(reverse("boards:board-filter"), {
        "board_id": board.pk, "tags": ["bug"], "show_done": "0",
    })

    stored = client.session["board_filter"][str(board.pk)]
    assert (stored["tags"], stored["sort"], stored["group"], stored["show_done"]) == (
        ["bug"], "title", "status", False,
    )
    # The board shows done tasks in their lane whatever show_done says, and
    # layout isn't a filter: only the tag counts.
    assert response.context["active_filter_count"] == 1
    assert 'name="show_done" value="0"' in response.content.decode()


@pytest.mark.django_db
def test_board_saved_view_selection_ignores_the_list_layout(logged_in_client):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    board.saved_filters.create(name="Bugs", filter_config={"tags": ["bug"], "group": "tag"})
    _set_session_filter(client, board, {"tags": ["bug"], "group": "status"})

    response = client.get(reverse("boards:board"))

    assert response.context["active_saved_filter_name"] == "Bugs"


@pytest.mark.django_db
@pytest.mark.parametrize("query", [None, "", 'release "notes" & <tasks>'])
def test_board_saved_view_response_syncs_search(logged_in_client, query):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    client.post(reverse("boards:board-filter"), {"board_id": board.pk, "q": "previous"})
    filter_config = {"tags": ["bug"]}
    if query is not None:
        filter_config["q"] = query
    saved_filter = board.saved_filters.create(name="Saved view", filter_config=filter_config)

    response = client.post(reverse("boards:filter-load", args=[saved_filter.pk]))

    assert response.status_code == 200
    assert response.context["active_filter"]["q"] == (query or "")
    assert json.loads(response["HX-Trigger-After-Swap"]) == {"boardSearchSync": {"q": query or ""}}


@pytest.mark.django_db
def test_calendar_does_not_render_board_search(logged_in_client):
    client, _ = logged_in_client
    response = client.get(reverse("calendar:calendar"))
    assert 'id="board-filter-q"' not in response.content.decode()


# ---------------------------------------------------------------------------
# BoardView — new stat context variables
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_board_context_has_stat_keys(logged_in_client):
    """Board context includes the new stat keys added in the UI pass."""
    client, _ = logged_in_client
    response = client.get(reverse("boards:board"))
    assert response.status_code == 200
    for key in ("today", "total_task_count", "visible_task_count", "done_task_count",
                "due_today_count", "overdue_count", "active_filter_count"):
        assert key in response.context, f"missing context key: {key}"


@pytest.mark.django_db
def test_board_context_counts_with_no_tasks(logged_in_client):
    """All counts are zero when the user has no tasks."""
    client, _ = logged_in_client
    response = client.get(reverse("boards:board"))
    assert response.context["total_task_count"] == 0
    assert response.context["visible_task_count"] == 0
    assert response.context["done_task_count"] == 0
    assert response.context["due_today_count"] == 0
    assert response.context["overdue_count"] == 0
    assert response.context["active_filter_count"] == 0


@pytest.mark.django_db
def test_board_total_task_count(logged_in_client):
    """total_task_count reflects all non-archived tasks."""
    client, user = logged_in_client
    Task.objects.create(user=user, title="T1", status="todo")
    Task.objects.create(user=user, title="T2", status="todo")
    Task.objects.create(user=user, title="Archived", status="todo", is_archived=True)
    response = client.get(reverse("boards:board"))
    assert response.context["total_task_count"] == 2


@pytest.mark.django_db
def test_board_done_task_count(logged_in_client):
    """done_task_count counts tasks that have completed_at set."""
    client, user = logged_in_client
    Task.objects.create(user=user, title="Open", status="todo")
    Task.objects.create(user=user, title="Done", status="done", completed_at=timezone.now())
    response = client.get(reverse("boards:board"))
    assert response.context["done_task_count"] == 1


@pytest.mark.django_db
def test_header_shows_filters_before_archive_done(logged_in_client):
    """The header filter slot lists the Filters trigger first, then Archive done cards."""
    client, user = logged_in_client
    Task.objects.create(user=user, title="Done", status="done", completed_at=timezone.now())
    response = client.get(reverse("boards:board"))
    html = response.content.decode()
    slot = html[html.index('id="board-filter"'):]
    assert slot.index("filter-bar-trigger") < slot.index("Archive done cards")


@pytest.mark.django_db
def test_board_due_today_count(logged_in_client):
    """due_today_count counts incomplete tasks due today."""
    client, user = logged_in_client
    today = timezone.localdate()
    Task.objects.create(user=user, title="Due today", status="todo", due_date=today)
    Task.objects.create(user=user, title="Due tomorrow", status="todo", due_date=today + timedelta(days=1))
    Task.objects.create(user=user, title="Done today", status="done", due_date=today, completed_at=timezone.now())
    response = client.get(reverse("boards:board"))
    assert response.context["due_today_count"] == 1


@pytest.mark.django_db
def test_board_overdue_count(logged_in_client):
    """overdue_count counts incomplete tasks with a past due date."""
    client, user = logged_in_client
    yesterday = timezone.localdate() - timedelta(days=1)
    Task.objects.create(user=user, title="Overdue", status="todo", due_date=yesterday)
    Task.objects.create(user=user, title="No due date", status="todo")
    Task.objects.create(user=user, title="Overdue but done", status="done", due_date=yesterday, completed_at=timezone.now())
    response = client.get(reverse("boards:board"))
    assert response.context["overdue_count"] == 1


@pytest.mark.django_db
def test_task_matches_column_overdue_uses_users_local_today():
    """A task due "today" in the user's local timezone must not be flagged
    overdue just because UTC has already rolled over to the next calendar day
    (e.g. evening in a UTC-negative zone)."""
    from datetime import datetime, timezone as dt_timezone
    from unittest.mock import patch
    from zoneinfo import ZoneInfo

    from apps.boards.filtering import task_matches_column

    user = User.objects.create_user(timezone="America/Chicago")
    # 9pm on Jan 1 in America/Chicago (UTC-6) is already Jan 2 in UTC.
    now_utc = datetime(2026, 1, 2, 3, 0, tzinfo=dt_timezone.utc)
    task = Task.objects.create(user=user, title="Due tonight", status="todo", due_date=date(2026, 1, 1))

    with timezone.override(ZoneInfo("America/Chicago")):
        with patch("apps.boards.filtering.timezone.now", return_value=now_utc):
            assert task_matches_column(task, {"due": "overdue"}) is False
            assert task_matches_column(task, {"due": "today"}) is True


@pytest.mark.django_db
def test_board_active_filter_count_with_tag_filter(logged_in_client):
    """active_filter_count increments for each active tag filter."""
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    session = client.session
    session["board_filter"] = {str(board.pk): {"tags": ["urgent", "bug"], "due": "", "hidden_lanes": []}}
    session.save()
    response = client.get(reverse("boards:board"))
    assert response.context["active_filter_count"] == 2


@pytest.mark.django_db
def test_board_active_filter_count_with_due_filter(logged_in_client):
    """active_filter_count increments by 1 when a due filter is set."""
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    session = client.session
    session["board_filter"] = {str(board.pk): {"tags": [], "due": "today", "hidden_lanes": []}}
    session.save()
    response = client.get(reverse("boards:board"))
    assert response.context["active_filter_count"] == 1


@pytest.mark.django_db
def test_board_active_filter_count_combined(logged_in_client):
    """active_filter_count sums tags + due + hidden_lanes."""
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    status_pk = TaskStatus.objects.filter(user=user).first().pk
    session = client.session
    session["board_filter"] = {str(board.pk): {"tags": ["x"], "due": "overdue", "hidden_lanes": [f"status:{status_pk}"]}}
    session.save()
    response = client.get(reverse("boards:board"))
    assert response.context["active_filter_count"] == 3


@pytest.mark.django_db
def test_board_active_filter_count_with_exclude_tag_filter(logged_in_client):
    """active_filter_count increments for each active exclude-tag filter."""
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    session = client.session
    session["board_filter"] = {str(board.pk): {"tags": [], "exclude_tags": ["urgent", "bug"], "due": "", "hidden_lanes": []}}
    session.save()
    response = client.get(reverse("boards:board"))
    assert response.context["active_filter_count"] == 2


@pytest.mark.django_db
def test_board_hidden_task_count_with_tag_filter(logged_in_client):
    """hidden_task_count counts tasks removed by a tag filter."""
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    Task.objects.create(user=user, title="Match", status="todo", tags=["urgent"])
    Task.objects.create(user=user, title="Other", status="todo", tags=["misc"])
    session = client.session
    session["board_filter"] = {str(board.pk): {"tags": ["urgent"], "due": "", "hidden_lanes": []}}
    session.save()
    response = client.get(reverse("boards:board"))
    assert response.context["hidden_task_count"] == 1
    assert "1 of 2 hidden" in response.content.decode()


@pytest.mark.django_db
def test_board_hidden_task_count_with_collapsed_status_lane(logged_in_client):
    """hidden_task_count counts tasks sitting in a collapsed status lane."""
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    status = TaskStatus.objects.get(user=user, slug="todo")
    Task.objects.create(user=user, title="Collapsed", status="todo")
    session = client.session
    session["board_filter"] = {str(board.pk): {"tags": [], "due": "", "hidden_lanes": [f"status:{status.pk}"]}}
    session.save()
    response = client.get(reverse("boards:board"))
    assert response.context["hidden_task_count"] == 1


@pytest.mark.django_db
def test_board_hidden_hint_not_rendered_without_filters(logged_in_client):
    """The hidden-tasks hint is absent when no filters are active."""
    client, user = logged_in_client
    Task.objects.create(user=user, title="T1", status="todo")
    response = client.get(reverse("boards:board"))
    assert response.context["hidden_task_count"] == 0
    assert "filter-hidden-hint" not in response.content.decode()


@pytest.mark.django_db
def test_board_exclude_tag_filter_hides_matching_tasks(logged_in_client):
    """Tasks with an excluded tag are hidden from the board, others remain visible."""
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    Task.objects.create(user=user, title="Has tag", status="todo", tags=["urgent"])
    Task.objects.create(user=user, title="No tag", status="todo", tags=["misc"])
    session = client.session
    session["board_filter"] = {str(board.pk): {"tags": [], "exclude_tags": ["urgent"], "due": "", "hidden_lanes": []}}
    session.save()
    response = client.get(reverse("boards:board"))
    assert response.context["visible_task_count"] == 1


@pytest.mark.django_db
def test_task_card_escapes_quotes_in_tags_for_hx_vals(logged_in_client):
    """Regression: a tag containing a double-quote used to render straight into the
    hx-vals JSON attribute unescaped, so the browser-decoded HTML entity produced a
    stray quote that broke the JSON and silently disabled that tag's filter button."""
    client, user = logged_in_client
    Task.objects.create(user=user, title="Quoted", status="todo", tags=['say "hi"'])

    response = client.get(reverse("boards:board"))
    content = response.content.decode()

    assert "hx-vals='{\"tag\": \"say \\u0022hi\\u0022\"" in content
    assert 'hx-vals=\'{"tag": "say "hi""' not in content


@pytest.mark.django_db
def test_board_filter_add_exclude_tag_view_adds_tag(logged_in_client):
    """Posting to board-filter-exclude-tag appends the tag to the session's exclude list."""
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    response = client.post(reverse("boards:board-filter-exclude-tag"), {"tag": "urgent", "board_id": board.pk})
    assert response.status_code == 200
    assert client.session["board_filter"][str(board.pk)]["exclude_tags"] == ["urgent"]


@pytest.mark.django_db
def test_board_filter_add_exclude_tag_removes_from_include(logged_in_client):
    """Excluding a tag that is currently an include-filter removes it from the include list."""
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    session = client.session
    session["board_filter"] = {str(board.pk): {"tags": ["urgent"], "exclude_tags": [], "due": "", "hidden_lanes": []}}
    session.save()
    response = client.post(reverse("boards:board-filter-exclude-tag"), {"tag": "urgent", "board_id": board.pk})
    assert response.status_code == 200
    board_filter = client.session["board_filter"][str(board.pk)]
    assert board_filter["tags"] == []
    assert board_filter["exclude_tags"] == ["urgent"]


@pytest.mark.django_db
def test_board_filter_add_tag_removes_from_exclude(logged_in_client):
    """Including a tag that is currently an exclude-filter removes it from the exclude list."""
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    session = client.session
    session["board_filter"] = {str(board.pk): {"tags": [], "exclude_tags": ["urgent"], "due": "", "hidden_lanes": []}}
    session.save()
    response = client.post(reverse("boards:board-filter-add-tag"), {"tag": "urgent", "board_id": board.pk})
    assert response.status_code == 200
    board_filter = client.session["board_filter"][str(board.pk)]
    assert board_filter["tags"] == ["urgent"]
    assert board_filter["exclude_tags"] == []


# ---------------------------------------------------------------------------
# TaskCreateView — today in task card context
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_task_create_includes_today_in_context(logged_in_client):
    """Creating a task returns a card partial that has today in its context."""
    client, _ = logged_in_client
    response = client.post(reverse("boards:task-create"), {"title": "New task", "status": "todo"})
    assert response.status_code == 200
    assert "today" in response.context


@pytest.mark.django_db
def test_task_create_missing_title_returns_422(logged_in_client):
    """Creating a task without a title returns 422."""
    client, _ = logged_in_client
    response = client.post(reverse("boards:task-create"), {"title": "", "status": "todo"})
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Board columns / TaskPanelCreateView
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_board_columns_have_no_per_lane_add_task_or_actions_menu(logged_in_client):
    """Per-column "Add task" and the "Column actions" popover (with its lane-scoped
    Archive all cards) were removed in favor of the global FAB and the board-wide
    Archive done cards button -- only the collapse/expand toggle remains per column."""
    client, user = logged_in_client
    first_status = TaskStatus.objects.filter(user=user).order_by("order").first()
    response = client.get(reverse("boards:board"))
    content = response.content.decode()
    assert response.status_code == 200
    assert f'{reverse("boards:task-panel-create")}?lane=status:{first_status.pk}' not in content
    assert "Column actions" not in content
    assert "Archive all cards" not in content
    assert 'class="col-actions-btn"' in content


@pytest.mark.django_db
def test_board_header_has_a_new_task_button(logged_in_client):
    client, _ = logged_in_client
    response = client.get(reverse("boards:board"))
    content = response.content.decode()
    assert response.status_code == 200
    assert 'class="btn-primary new-task-btn"' in content
    assert f'hx-get="{reverse("boards:task-panel-create")}"' in content


@pytest.mark.django_db
def test_board_includes_shared_confirm_modal(logged_in_client):
    client, _ = logged_in_client
    response = client.get(reverse("boards:board"))
    content = response.content.decode()

    assert response.status_code == 200
    assert 'id="confirm-modal"' in content
    assert 'id="confirm-modal-confirm"' in content


@pytest.mark.django_db
def test_task_panel_create_renders_without_comments_form(logged_in_client):
    client, user = logged_in_client
    first_status = TaskStatus.objects.filter(user=user).order_by("order").first()
    response = client.get(reverse("boards:task-panel-create"))
    content = response.content.decode()
    assert response.status_code == 200
    assert response.context["selected_lane_param"] == f"status:{first_status.pk}"
    assert response.context["selected_status"] == first_status.slug
    assert 'id="task-comment-form"' not in content
    assert "Create task" in content


@pytest.mark.django_db
def test_task_panel_create_includes_known_tags_from_board(logged_in_client):
    client, user = logged_in_client
    Task.objects.create(user=user, title="Existing", status="todo", tags=["work", "urgent"])

    response = client.get(reverse("boards:task-panel-create"))

    assert response.status_code == 200
    assert response.context["known_tags"] == ["urgent", "work"]
    assert 'data-tag-input' in response.content.decode()


@pytest.mark.django_db
def test_task_panel_create_uses_default_status_when_user_has_one(logged_in_client):
    client, user = logged_in_client
    default_status = user.task_statuses.get(slug="in_progress")
    user.default_status = default_status
    user.save(update_fields=["default_status"])

    response = client.get(reverse("boards:task-panel-create"))
    assert response.status_code == 200
    assert response.context["selected_lane_param"] == f"status:{default_status.pk}"
    assert response.context["selected_status"] == "in_progress"


@pytest.mark.django_db
def test_task_panel_create_explicit_column_overrides_default_status(logged_in_client):
    client, user = logged_in_client
    user.default_status = user.task_statuses.get(slug="done")
    user.save(update_fields=["default_status"])
    explicit_status = user.task_statuses.get(slug="todo")

    response = client.get(f'{reverse("boards:task-panel-create")}?lane=status:{explicit_status.pk}')
    assert response.status_code == 200
    assert response.context["selected_lane_param"] == f"status:{explicit_status.pk}"
    assert response.context["selected_status"] == "todo"


@pytest.mark.django_db
def test_task_panel_create_creates_task_and_refreshes_board(logged_in_client):
    client, user = logged_in_client
    default_status = user.task_statuses.get(slug="in_progress")
    user.default_status = default_status
    user.save(update_fields=["default_status"])

    response = client.post(
        reverse("boards:task-panel-create"),
        {
            "title": "Panel created task",
            "notes": "Fresh context",
            "tags": "ops, urgent",
            "due_date": "",
            "recurrence_days": "",
            "recurrence_from": "completion",
        },
    )
    content = response.content.decode()
    task = Task.objects.get(user=user, title="Panel created task")

    assert response.status_code == 200
    assert task.status == "in_progress"
    assert task.notes == "Fresh context"
    assert task.tags == ["ops", "urgent"]
    assert 'hx-swap-oob="innerHTML"' in content
    assert 'id="task-list-content"' in content
    assert 'id="task-comment-form"' in content


@pytest.mark.django_db
def test_task_panel_create_missing_title_returns_422(logged_in_client):
    client, user = logged_in_client
    response = client.post(reverse("boards:task-panel-create"), {"title": ""})
    content = response.content.decode()
    assert response.status_code == 422
    assert "Add a title before creating the task." in content
    assert not Task.objects.filter(user=user).exists()


# ---------------------------------------------------------------------------
# TaskDetailView — today in task card context
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_task_detail_includes_today_in_context(logged_in_client):
    """Task detail partial includes today in context."""
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="My task", status="todo")
    response = client.get(reverse("boards:task-detail", kwargs={"pk": task.pk}))
    assert response.status_code == 200
    assert "today" in response.context


@pytest.mark.django_db
def test_task_detail_hides_status_select(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="My task", status="todo")
    response = client.get(reverse("boards:task-detail", kwargs={"pk": task.pk}))
    content = response.content.decode()
    assert response.status_code == 200
    assert 'class="task-status-select"' not in content


@pytest.mark.django_db
def test_task_detail_for_incomplete_task_shows_complete_edit_and_delete(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="My task", status="todo")
    response = client.get(reverse("boards:task-detail", kwargs={"pk": task.pk}))
    content = response.content.decode()

    assert response.status_code == 200
    assert 'title="Mark complete"' in content
    assert 'title="Edit task"' in content
    assert 'title="Delete task"' in content
    assert f'hx-get="{reverse("boards:task-panel-edit", kwargs={"pk": task.pk})}"' in content
    assert 'hx-target="#task-panel-content"' in content
    assert 'hx-on::after-request="openTaskPanel()"' in content
    assert content.index('title="Mark complete"') < content.index('title="Edit task"')
    assert content.index('title="Edit task"') < content.index('title="Delete task"')


@pytest.mark.django_db
def test_task_detail_for_completed_task_hides_edit_and_delete(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Done task", status="done", completed_at=timezone.now())
    response = client.get(reverse("boards:task-detail", kwargs={"pk": task.pk}))
    content = response.content.decode()

    assert response.status_code == 200
    assert 'title="Move back to active"' in content
    assert 'title="Edit task"' not in content
    assert 'title="Delete task"' not in content


# ---------------------------------------------------------------------------
# TaskPanelView — today in panel context
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_task_panel_includes_today_in_context(logged_in_client):
    """Task panel partial includes today in context."""
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Panel task", status="todo")
    response = client.get(reverse("boards:task-panel", kwargs={"pk": task.pk}))
    assert response.status_code == 200
    assert "today" in response.context


@pytest.mark.django_db
def test_task_panel_edit_includes_known_tags_and_existing_chips(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Panel task", status="todo", tags=["design"])
    Task.objects.create(user=user, title="Other", status="todo", tags=["design", "urgent"])

    response = client.get(reverse("boards:task-panel-edit", kwargs={"pk": task.pk}))
    content = response.content.decode()

    assert response.status_code == 200
    assert response.context["known_tags"] == ["design", "urgent"]
    assert 'data-tag-input' in content
    assert 'value="design"' in content


@pytest.mark.django_db
def test_task_edit_form_includes_known_tags(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Card task", status="todo", tags=["home"])

    response = client.get(reverse("boards:task-edit", kwargs={"pk": task.pk}))
    content = response.content.decode()

    assert response.status_code == 200
    assert response.context["known_tags"] == ["home"]
    assert f'data-field-id="task-tags-{task.pk}"' in content


@pytest.mark.django_db
def test_task_panel_renders_status_select(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Panel task", status="todo")
    response = client.get(reverse("boards:task-panel", kwargs={"pk": task.pk}))
    content = response.content.decode()
    assert response.status_code == 200
    assert f'id="task-panel-status-{task.pk}"' in content
    assert 'hx-target="#task-panel-content"' in content


@pytest.mark.django_db
def test_task_move_from_panel_refreshes_panel_and_board(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Panel task", status="todo")
    response = client.post(
        reverse("boards:task-move", kwargs={"pk": task.pk}),
        {"new_status": "in_progress"},
        HTTP_HX_REQUEST="true",
        HTTP_HX_TARGET="task-panel-content",
    )
    content = response.content.decode()
    task.refresh_from_db()

    todo = user.task_statuses.get(slug="todo")
    in_progress = user.task_statuses.get(slug="in_progress")
    done = user.task_statuses.get(slug="done")

    assert response.status_code == 200
    assert task.status == "in_progress"
    assert f'id="lane-status-{todo.pk}"' in content
    assert f'id="lane-status-{in_progress.pk}"' in content
    assert f'id="lane-status-{done.pk}"' not in content
    assert 'hx-swap-oob="outerHTML"' in content
    assert f'id="task-panel-status-{task.pk}"' in content
    assert 'id="task-comment-form"' in content


@pytest.mark.django_db
def test_task_move_redraws_only_lanes_the_card_left_or_joined(logged_in_client):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    urgent = Column.objects.create(board=board, label="Urgent", filter_config={"tags": ["urgent"]}, order=0)
    later = Column.objects.create(board=board, label="Later", filter_config={"tags": ["later"]}, order=1)
    task = Task.objects.create(user=user, title="Carry me", status="todo", tags=["urgent"])
    todo = user.task_statuses.get(slug="todo")
    in_progress = user.task_statuses.get(slug="in_progress")
    backlog = user.task_statuses.get(slug="backlog")

    response = client.post(
        reverse("boards:task-move", kwargs={"pk": task.pk}),
        {"new_status": "in_progress"},
        HTTP_HX_CURRENT_URL="http://testserver/board/",
    )
    content = response.content.decode()

    assert response.status_code == 200
    assert f'id="lane-status-{todo.pk}"' in content
    assert f'id="lane-status-{in_progress.pk}"' in content
    assert f'id="lane-column-{urgent.pk}"' in content
    assert f'id="lane-status-{backlog.pk}"' not in content
    assert f'id="lane-column-{later.pk}"' not in content
    assert f'id="task-{task.pk}-status-{in_progress.pk}"' in content
    assert f'id="task-{task.pk}-column-{urgent.pk}"' in content
    assert 'id="archive-done-slot"' in content


@pytest.mark.django_db
def test_completing_a_recurring_task_includes_the_spawned_card(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Weekly", status="todo", recurrence_days=7)
    backlog = user.task_statuses.get(slug="backlog")
    done = user.task_statuses.get(slug="done")
    in_progress = user.task_statuses.get(slug="in_progress")

    response = client.post(
        reverse("boards:task-move", kwargs={"pk": task.pk}),
        {"new_status": "done"},
        HTTP_HX_CURRENT_URL="http://testserver/board/",
    )
    content = response.content.decode()
    spawned = Task.objects.exclude(pk=task.pk).get(user=user)

    assert response.status_code == 200
    assert spawned.status == "backlog"
    assert f'id="lane-status-{done.pk}"' in content
    assert f'id="lane-status-{backlog.pk}"' in content
    assert f'id="lane-status-{in_progress.pk}"' not in content
    assert f'id="task-{spawned.pk}-status-{backlog.pk}"' in content
    assert "Archive done cards (1)" in content


@pytest.mark.django_db
def test_board_gives_each_lane_occurrence_its_own_card_id(logged_in_client):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    urgent = Column.objects.create(board=board, label="Urgent", filter_config={"tags": ["urgent"]}, order=0)
    task = Task.objects.create(user=user, title="Fix it", status="todo", tags=["urgent"])
    todo = user.task_statuses.get(slug="todo")

    response = client.get(reverse("boards:board"))
    content = response.content.decode()

    assert f'id="task-{task.pk}-status-{todo.pk}"' in content
    assert f'id="task-{task.pk}-column-{urgent.pk}"' in content
    assert f'id="task-{task.pk}"' not in content


@pytest.mark.django_db
def test_marking_a_task_complete_records_its_prior_status(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="In flight", status="in_progress")

    client.post(reverse("boards:task-move", kwargs={"pk": task.pk}), {"new_status": "done"})

    task.refresh_from_db()
    assert task.status == "done"
    assert task.previous_status == "in_progress"


@pytest.mark.django_db
def test_reopening_a_task_restores_its_prior_status(logged_in_client):
    """Regression: reopening used to always drop the task into the board's generic
    first status (e.g. Backlog) instead of the column it was actually completed from."""
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="In flight", status="in_progress")
    client.post(reverse("boards:task-move", kwargs={"pk": task.pk}), {"new_status": "done"})
    task.refresh_from_db()

    client.post(reverse("boards:task-move", kwargs={"pk": task.pk}), {"new_status": task.previous_status})

    task.refresh_from_db()
    assert task.status == "in_progress"
    assert task.completed_at is None
    assert task.previous_status == ""


@pytest.mark.django_db
def test_moving_between_done_statuses_preserves_prior_status(logged_in_client):
    """Regression: boards can have more than one is_done status (e.g. Done + Archived).
    Moving a task between two of them shouldn't discard the previous_status it recorded
    when it was first completed, since it never actually left the completed state."""
    client, user = logged_in_client
    TaskStatus.objects.create(user=user, name="Archived", slug="archived", order=4, is_done=True)
    task = Task.objects.create(user=user, title="In flight", status="in_progress")
    client.post(reverse("boards:task-move", kwargs={"pk": task.pk}), {"new_status": "done"})
    task.refresh_from_db()
    completed_at = task.completed_at

    client.post(reverse("boards:task-move", kwargs={"pk": task.pk}), {"new_status": "archived"})

    task.refresh_from_db()
    assert task.status == "archived"
    assert task.completed_at == completed_at
    assert task.previous_status == "in_progress"


@pytest.mark.django_db
def test_board_reopen_button_targets_the_tasks_prior_status(logged_in_client):
    client, user = logged_in_client
    task = Task.objects.create(
        user=user,
        title="In flight",
        status="done",
        completed_at=timezone.now(),
        previous_status="in_progress",
    )

    response = client.get(reverse("boards:board"))
    content = response.content.decode()

    assert response.status_code == 200
    assert '"new_status": "in_progress"' in content
    assert '"new_status": "backlog"' not in content


@pytest.mark.django_db
def test_render_markdown_wraps_task_list_checkboxes():
    html = _render_markdown("- [x] Ship polish\n- [ ] Follow up")
    assert 'class="rendered-checkbox-line rendered-checkbox-line--checked"' in html
    assert 'class="rendered-checkbox-label">Ship polish</span>' in html
    assert 'class="rendered-checkbox-line">' in html
    assert 'class="rendered-checkbox-label">Follow up</span>' in html


@pytest.mark.parametrize(
    "payload",
    [
        '<img src=x onerror="alert(1)">',
        "<script>alert(1)</script>",
        '<a href="javascript:alert(1)">click</a>',
        "[click](javascript:alert(1))",
        '<iframe src="https://evil.example"></iframe>',
        '<p class="x" onclick="alert(1)" style="position:fixed">hi</p>',
        '<svg onload="alert(1)"></svg>',
    ],
)
def test_render_markdown_strips_scripts_and_handlers(payload):
    html = _render_markdown(payload).lower()
    assert "<script" not in html
    assert "onerror" not in html
    assert "onclick" not in html
    assert "onload" not in html
    assert "javascript:" not in html
    assert "<iframe" not in html
    assert "<svg" not in html
    assert "style=" not in html


def test_render_markdown_checkbox_label_cannot_smuggle_markup():
    html = _render_markdown('- [ ] <img src=x onerror="alert(1)">Pay rent')
    assert "onerror" not in html
    assert 'class="rendered-checkbox-label">' in html
    assert "Pay rent" in html


def test_render_markdown_drops_foreign_classes():
    html = _render_markdown('<span class="rendered-checkbox evil-overlay">x</span>')
    assert "evil-overlay" not in html


def test_render_markdown_keeps_fenced_code_tables_and_links():
    html = _render_markdown(
        "```python\nprint('<b>')\n```\n\n"
        "| a | b |\n|:--|--:|\n| 1 | 2 |\n\n"
        "[docs](https://example.com)"
    )
    assert '<code class="language-python">' in html
    assert "&lt;b&gt;" in html
    assert '<th align="left">a</th>' in html
    assert '<td align="right">2</td>' in html
    assert '<a href="https://example.com" rel="noopener noreferrer">docs</a>' in html


@pytest.mark.django_db
def test_render_markdown_wraps_paragraph_checkboxes():
    html = _render_markdown("[ ] Share the board")
    assert html == (
        '<p class="rendered-checkbox-line">'
        '<span class="rendered-checkbox" aria-hidden="true"></span>'
        '<span class="rendered-checkbox-label">Share the board</span>'
        "</p>"
    )


# ---------------------------------------------------------------------------
# TaskUpdateView — today in task card context
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_task_update_includes_today_in_context(logged_in_client):
    """Updating a task returns a card partial that has today in its context."""
    client, user = logged_in_client
    task = Task.objects.create(user=user, title="Old title", status="todo")
    response = client.post(
        reverse("boards:task-update", kwargs={"pk": task.pk}),
        {"title": "New title", "notes": "", "due_date": "", "tags": ""},
    )
    assert response.status_code == 200
    assert "today" in response.context


# ---------------------------------------------------------------------------
# TaskDeleteView
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_task_delete_redraws_the_lanes_that_showed_it(logged_in_client):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    urgent = Column.objects.create(board=board, label="Urgent", filter_config={"tags": ["urgent"]}, order=0)
    task = Task.objects.create(user=user, title="Bye", status="todo", tags=["urgent"])
    todo = user.task_statuses.get(slug="todo")
    backlog = user.task_statuses.get(slug="backlog")

    response = client.post(
        reverse("boards:task-delete", kwargs={"pk": task.pk}),
        HTTP_HX_CURRENT_URL="http://testserver/board/",
    )
    content = response.content.decode()

    assert response.status_code == 200
    assert not Task.objects.filter(pk=task.pk).exists()
    assert f'id="lane-status-{todo.pk}"' in content
    assert f'id="lane-column-{urgent.pk}"' in content
    assert f'id="lane-status-{backlog.pk}"' not in content
    assert "Bye" not in content


# ---------------------------------------------------------------------------
# Auth — unauthenticated access redirects
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_board_requires_login(client):
    """Anonymous requests to the board are redirected to login."""
    response = client.get(reverse("boards:board"))
    assert response.status_code == 302
    assert "/login" in response["Location"] or "login" in response["Location"]


# ---------------------------------------------------------------------------
# Cross-user isolation
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_task_detail_404s_for_another_users_task(logged_in_client):
    client, _ = logged_in_client
    other = User.objects.create_user()
    task = Task.objects.create(user=other, title="Not yours", status="todo")
    response = client.get(reverse("boards:task-detail", kwargs={"pk": task.pk}))
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Merged lane rendering: statuses are the default lanes, custom columns are
# opt-in supplementary lanes layered on top (never exclusive claims).
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_lanes_are_built_from_statuses_with_no_columns(logged_in_client):
    """A fresh personal board has zero Column rows, yet still renders one lane per
    status (the whole point of the merge)."""
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    assert board.columns.count() == 0

    response = client.get(reverse("boards:board"))
    lanes = response.context["lanes"]

    assert [lane["kind"] for lane in lanes] == ["status"] * 4
    assert [lane["label"] for lane in lanes] == ["Backlog", "To Do", "In Progress", "Done"]


@pytest.mark.django_db
def test_task_appears_in_both_status_lane_and_matching_custom_lane(logged_in_client):
    """A custom lane is a supplementary view, not an exclusive claim -- a task shows
    in its status lane AND any custom lane whose filter also matches it."""
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    Column.objects.create(board=board, label="Urgent", filter_config={"tags": ["urgent"]}, order=0)
    task = Task.objects.create(user=user, title="Fix it", status="todo", tags=["urgent"])

    response = client.get(reverse("boards:board"))
    lanes = {lane["label"]: lane["tasks"] for lane in response.context["lanes"]}

    assert task in lanes["To Do"]
    assert task in lanes["Urgent"]
    # Custom lanes always render after every status lane.
    labels = [lane["label"] for lane in response.context["lanes"]]
    assert labels.index("Urgent") > labels.index("Done")


@pytest.mark.django_db
def test_status_reorder_updates_order(logged_in_client):
    client, user = logged_in_client
    statuses = list(TaskStatus.objects.filter(user=user).order_by("order"))
    reversed_order = [s.pk for s in reversed(statuses)]

    response = client.post(
        reverse("boards:status-reorder"),
        data=json.dumps({"order": reversed_order}),
        content_type="application/json",
    )

    assert response.status_code == 204
    new_order = list(TaskStatus.objects.filter(user=user).order_by("order"))
    assert [s.pk for s in new_order] == reversed_order


@pytest.mark.django_db
def test_status_reorder_rejects_another_users_statuses(logged_in_client):
    """A user can't reorder statuses they don't own."""
    client, user = logged_in_client
    other = User.objects.create_user()
    other_status_pk = TaskStatus.objects.filter(user=other).first().pk

    response = client.post(
        reverse("boards:status-reorder"),
        data=json.dumps({"order": [other_status_pk]}),
        content_type="application/json",
    )

    assert response.status_code == 403


@pytest.mark.django_db
def test_lane_hide_by_status(logged_in_client):
    client, user = logged_in_client
    status = TaskStatus.objects.get(user=user, slug="todo")

    hide_response = client.post(reverse("boards:lane-hide", args=[f"status:{status.pk}"]))
    assert hide_response.status_code == 200
    board = Board.objects.get(user=user)
    session_filter = client.session["board_filter"][str(board.pk)]
    assert f"status:{status.pk}" in session_filter["hidden_lanes"]


@pytest.mark.django_db
def test_board_archive_done_archives_only_completed_tasks(logged_in_client):
    client, user = logged_in_client
    board = Board.objects.get(user=user)
    done_status = TaskStatus.objects.get(user=user, is_done=True)
    done_task = Task.objects.create(user=user, title="Done", status=done_status.slug, completed_at=timezone.now())
    active_task = Task.objects.create(user=user, title="Still going", status="todo")

    response = client.post(reverse("boards:board-archive-done"), data={"board_id": board.pk})

    assert response.status_code == 200
    done_task.refresh_from_db()
    active_task.refresh_from_db()
    assert done_task.is_archived is True
    assert active_task.is_archived is False


@pytest.mark.django_db
def test_lane_hide_collapses_in_place_instead_of_removing_the_lane(logged_in_client):
    """Collapsing a lane keeps it in `lanes` (marked collapsed) rather than
    dropping it entirely -- its tasks stay off the rendered board (no task-list
    markup), but the column itself, and its count, remain visible."""
    client, user = logged_in_client
    status = TaskStatus.objects.get(user=user, slug="todo")
    Task.objects.create(user=user, title="Still counted", status="todo")

    response = client.post(reverse("boards:lane-hide", args=[f"status:{status.pk}"]))

    lanes = {lane["dom_id"]: lane for lane in response.context["lanes"]}
    lane = lanes[f"status:{status.pk}"]
    assert lane["collapsed"] is True
    assert len(lane["tasks"]) == 1
    assert f'id="col-tasks-status:{status.pk}"'.encode() not in response.content
    assert b"is-collapsed" in response.content


@pytest.mark.django_db
def test_lane_hide_toggles_collapsed_state(logged_in_client):
    client, user = logged_in_client
    status = TaskStatus.objects.get(user=user, slug="todo")
    key = f"status:{status.pk}"

    first = client.post(reverse("boards:lane-hide", args=[key]))
    lanes = {lane["dom_id"]: lane for lane in first.context["lanes"]}
    assert lanes[key]["collapsed"] is True

    second = client.post(reverse("boards:lane-hide", args=[key]))
    lanes = {lane["dom_id"]: lane for lane in second.context["lanes"]}
    assert lanes[key]["collapsed"] is False
