"""The board's Display → Columns and Ordering: columns by status or by a
custom field's values, dropping a card on a field's column, and sorting."""

import json

import pytest
from django.http import QueryDict
from django.urls import reverse

from apps.boards.filtering import TaskFilter, lane_key, parse_field_lane, parse_lane_key
from apps.boards.models import Board
from apps.tasks import lifecycle
from apps.tasks.models import Task, TaskField
from apps.users.models import User


@pytest.fixture
def user(db):
    return User.objects.create_user(display_name="Sam")


@pytest.fixture
def board(user):
    return Board.objects.get(user=user)


@pytest.fixture
def logged_in(client, user):
    client.force_login(user)
    return client


@pytest.fixture
def priority(board):
    return TaskField.objects.get(workspace=board.workspace, name="Priority")


def _option(task_field, label):
    return next(o["id"] for o in task_field.options if o["label"] == label)


def _task(user, title, **fields):
    task = Task.objects.create(user=user, title=title, status=fields.pop("status", "todo"), **fields)
    lifecycle.start(task)
    return task


def _set_layout(client, board, config):
    session = client.session
    session["board_filter"] = {str(board.pk): config}
    session.save()


def _lanes(response):
    return [(lane["label"], [t.title for t in lane["tasks"]]) for lane in response.context["lanes"]]


BOARD = "http://testserver/board/"


def test_field_lane_keys():
    key = lane_key("field", "12:a1b2")
    assert parse_lane_key(key) == ("field", 12)
    assert parse_field_lane(key) == (12, "a1b2")
    assert parse_field_lane("field:12:") == (12, "")  # the "No …" lane
    assert parse_lane_key("field:12") == (None, None)
    assert parse_lane_key("field:x:1") == (None, None)
    assert parse_lane_key("field:12:<script>") == (None, None)
    assert parse_field_lane("status:3") is None
    # Collapsed field lanes are kept like status ones.
    assert TaskFilter.from_config({"hidden_lanes": ["field:12:", "status:3", "field:no"]}).hidden_lanes == (
        "field:12:", "status:3",
    )


def test_columns_setting():
    assert TaskFilter.from_config({}).columns == "status"
    assert TaskFilter.from_config({"columns": "field:4"}).columns == "field:4"
    assert TaskFilter.from_config({"columns": "colour"}).columns == "status"
    assert TaskFilter().with_layout_from(QueryDict("columns=field:9")).columns == "field:9"
    # It's layout: not a filter, and Clear filters keeps it.
    laid_out = TaskFilter(columns="field:9")
    assert laid_out.active_count() == 0
    assert laid_out.with_filters_from(QueryDict("")).columns == "field:9"


@pytest.mark.django_db
def test_columns_by_a_choice_field(logged_in, user, board, priority):
    _task(user, "Taxes", field_values={priority.key: _option(priority, "Critical")})
    _task(user, "Bake", field_values={priority.key: _option(priority, "Low")})
    _task(user, "Nap")
    _set_layout(logged_in, board, {"columns": f"field:{priority.pk}"})

    response = logged_in.get(reverse("boards:board"))

    assert _lanes(response) == [
        ("Critical", ["Taxes"]), ("Normal", []), ("Low", ["Bake"]), ("No priority", ["Nap"]),
    ]
    html = response.content.decode()
    assert f'data-field-lane="field:{priority.pk}:"' in html
    display = html[html.index('data-popover="display"'):html.index('class="filter-chips"')]
    assert f'<option value="field:{priority.pk}" selected>Priority</option>' in display
    assert 'name="sort"' in display and "Board order" in display


@pytest.mark.django_db
def test_columns_by_a_person_field_show_you_and_whoever_holds_a_task(logged_in, user, board):
    waiting = TaskField.objects.get(workspace=board.workspace, name="Waiting on")
    _task(user, "Reply", field_values={waiting.key: user.pk})
    _set_layout(logged_in, board, {"columns": f"field:{waiting.pk}"})
    assert _lanes(logged_in.get(reverse("boards:board"))) == [("Me", ["Reply"]), ("No waiting on", [])]


@pytest.mark.django_db
def test_a_deleted_column_field_falls_back_to_statuses(logged_in, user, board, priority):
    _set_layout(logged_in, board, {"columns": f"field:{priority.pk}"})
    priority.delete()
    response = logged_in.get(reverse("boards:board"))
    assert all(lane["kind"] == "status" for lane in response.context["lanes"])
    assert response.context["layout"]["columns"] == "status"


@pytest.mark.django_db
def test_dropping_on_a_field_column_sets_the_field(logged_in, user, board, priority):
    task = _task(user, "Taxes")
    critical = _option(priority, "Critical")
    _set_layout(logged_in, board, {"columns": f"field:{priority.pk}"})

    response = logged_in.post(
        reverse("boards:task-move", args=[task.pk]),
        {"field_lane": f"field:{priority.pk}:{critical}"},
        HTTP_HX_CURRENT_URL=BOARD,
    )

    task.refresh_from_db()
    assert task.field_values == {priority.key: critical}
    assert task.status == "todo"
    html = response.content.decode()
    # Only the two columns it left and joined are redrawn.
    assert f'id="lane-field-{priority.pk}-{critical}"' in html
    assert f'id="lane-field-{priority.pk}-none"' in html
    assert f'id="lane-field-{priority.pk}-{_option(priority, "Low")}"' not in html

    # And onto "No priority" clears it.
    logged_in.post(
        reverse("boards:task-move", args=[task.pk]), {"field_lane": f"field:{priority.pk}:"},
        HTTP_HX_CURRENT_URL=BOARD,
    )
    task.refresh_from_db()
    assert task.field_values == {}


@pytest.mark.django_db
def test_a_drop_cant_give_a_reason(logged_in, user, board):
    waiting = TaskField.objects.get(workspace=board.workspace, name="Waiting on")
    task = _task(user, "Reply")
    response = logged_in.post(
        reverse("boards:task-move", args=[task.pk]),
        {"field_lane": f"field:{waiting.pk}:{user.pk}"},
        HTTP_HX_CURRENT_URL=BOARD,
    )
    task.refresh_from_db()
    assert task.field_values == {}
    assert "Open the task to set it." in json.loads(response["HX-Trigger"])["vtodoToast"]


@pytest.mark.django_db
def test_dropping_on_another_workspaces_field_is_refused(logged_in, user):
    other = User.objects.create_user()
    their_field = TaskField.objects.get(workspace=Board.objects.get(user=other).workspace, name="Priority")
    task = _task(user, "Mine")
    response = logged_in.post(
        reverse("boards:task-move", args=[task.pk]),
        {"field_lane": f"field:{their_field.pk}:{_option(their_field, 'Low')}"},
        HTTP_HX_CURRENT_URL=BOARD,
    )
    assert response.status_code == 404


@pytest.mark.django_db
def test_collapsing_a_field_column(logged_in, user, board, priority):
    _set_layout(logged_in, board, {"columns": f"field:{priority.pk}"})
    key = f"field:{priority.pk}:"
    response = logged_in.post(reverse("boards:lane-hide", args=[key]))
    assert response.status_code == 200
    assert logged_in.session["board_filter"][str(board.pk)]["hidden_lanes"] == [key]
    assert [lane["collapsed"] for lane in response.context["lanes"]][-1] is True


@pytest.mark.django_db
def test_ordering_sorts_each_column_and_stops_drag_reordering(logged_in, user, board):
    _task(user, "Bravo", order=0)
    _task(user, "Alpha", order=1)
    _task(user, "Charlie", order=2)
    response = logged_in.post(
        reverse("list:layout"), {"board_id": board.pk, "sort": "title", "sort_dir": "desc"},
        HTTP_HX_CURRENT_URL=BOARD,
    )
    todo = next(lane for lane in response.context["lanes"] if lane["default_status"] == "todo")
    assert [t.title for t in todo["tasks"]] == ["Charlie", "Bravo", "Alpha"]
    assert "data-sorted" in response.content.decode()

    unsorted = logged_in.post(
        reverse("list:layout"), {"board_id": board.pk, "sort": "manual"}, HTTP_HX_CURRENT_URL=BOARD,
    )
    todo = next(lane for lane in unsorted.context["lanes"] if lane["default_status"] == "todo")
    assert [t.title for t in todo["tasks"]] == ["Bravo", "Alpha", "Charlie"]
    assert "data-sorted" not in unsorted.content.decode()
