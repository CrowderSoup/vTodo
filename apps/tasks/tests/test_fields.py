"""Custom task fields: definitions, values, reasons, presets, and where they
show up (panel, settings, board filter, list, API, move, recurrence)."""

import pytest
from django.core.management import call_command
from django.urls import reverse
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.boards.filtering import TaskFilter
from apps.boards.listing import group_tasks, sort_tasks
from apps.boards.models import Board
from apps.tasks import fields, lifecycle
from apps.tasks.models import Task, TaskActivity, TaskComment, TaskField
from apps.users.models import User
from apps.workspaces.models import Membership, Workspace
from apps.workspaces.services import create_shared_workspace


@pytest.fixture
def avery(db):
    return User.objects.create_user(display_name="Avery")


@pytest.fixture
def aaron(db):
    return User.objects.create_user(display_name="Aaron")


@pytest.fixture
def home(avery, aaron):
    workspace = create_shared_workspace(user=avery, name="Home")
    Membership.objects.create(workspace=workspace, user=aaron, role=Membership.ROLE_MEMBER)
    return workspace


def _field(workspace, name):
    return TaskField.objects.get(workspace=workspace, name=name)


def _task(owner, title="Do it", workspace=None, **kwargs):
    workspace = workspace or Workspace.objects.get(owner=owner)
    task = Task.objects.create(user=owner, workspace=workspace, title=title, status="todo", **kwargs)
    lifecycle.start(task)
    return task


def _option_id(task_field, label):
    return next(o["id"] for o in task_field.options if o["label"] == label)


# ── Defaults and presets ───────────────────────────────────────────────────────


@pytest.mark.django_db
def test_new_workspaces_get_the_default_fields(avery, home):
    for workspace in (Workspace.objects.get(owner=avery), home):
        rows = [(f.name, f.kind, [o["label"] for o in f.options], f.ask_reason)
                for f in TaskField.objects.filter(workspace=workspace)]
        assert rows == [
            ("Priority", "select", ["Critical", "Normal", "Low"], False),
            ("Size", "select", ["S", "M", "L"], False),
            ("Waiting on", "person", [], True),
        ]


@pytest.mark.django_db
def test_a_preset_adds_only_the_fields_missing(home):
    added = fields.apply_preset(home, "planning")

    assert [f.name for f in added] == ["Type", "Firm deadline"]
    assert fields.apply_preset(home, "planning") == []
    assert list(TaskField.objects.filter(workspace=home).values_list("name", flat=True)) == [
        "Priority", "Size", "Waiting on", "Type", "Firm deadline",
    ]


@pytest.mark.django_db
def test_provisioning_never_brings_back_deleted_fields(home):
    for task_field in TaskField.objects.filter(workspace=home).exclude(name="Size"):
        fields.delete_field(task_field)

    assert fields.provision_fields(home) == []
    assert list(TaskField.objects.filter(workspace=home).values_list("name", flat=True)) == ["Size"]


# ── Values ─────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_setting_values_by_label_name_and_text(avery, aaron, home):
    task = _task(avery, workspace=home)
    rating = fields.create_field(home, name="Rating", kind="number")
    firm = fields.create_field(home, name="Firm deadline", kind="checkbox")
    priority = _field(home, "Priority")

    fields.set_fields(task, {priority: "critical", rating: "4.0", firm: "yes"}, actor=avery, source="web")

    task.refresh_from_db()
    assert task.field_values == {priority.key: _option_id(priority, "Critical"), rating.key: 4, firm.key: True}
    assert fields.values_by_name(task) == {"Priority": "Critical", "Rating": "4", "Firm deadline": "Yes"}
    rows = TaskActivity.objects.filter(task=task, action=TaskActivity.UPDATED)
    assert {(r.field_label, r.new_value) for r in rows} == {
        ("Priority", "Critical"), ("Rating", "4"), ("Firm deadline", "Yes"),
    }


@pytest.mark.django_db
def test_bad_values_are_refused(avery, home):
    task = _task(avery, workspace=home)
    priority = _field(home, "Priority")
    outsider = User.objects.create_user(display_name="Outsider")

    with pytest.raises(fields.FieldError, match="Critical, Normal, Low"):
        fields.set_fields(task, {priority: "urgent"}, actor=avery, source="web")
    with pytest.raises(fields.FieldError, match="pick someone"):
        fields.set_fields(
            task, {_field(home, "Waiting on"): str(outsider.pk)}, {_field(home, "Waiting on"): "x"},
            actor=avery, source="web",
        )


@pytest.mark.django_db
def test_waiting_on_needs_a_reason(avery, aaron, home):
    task = _task(avery, workspace=home)
    waiting = _field(home, "Waiting on")

    with pytest.raises(fields.FieldError, match="what's needed from Aaron"):
        fields.set_fields(task, {waiting: "Aaron"}, actor=avery, source="mcp")
    task.refresh_from_db()
    assert task.field_values == {}
    assert not TaskComment.objects.exists()

    fields.set_fields(task, {waiting: "aaron"}, {waiting: "Which hotel, A or B?"}, actor=avery, source="mcp")

    task.refresh_from_db()
    assert task.field_values == {waiting.key: aaron.pk}
    assert task.field_reasons == {waiting.key: "Which hotel, A or B?"}
    assert TaskComment.objects.get().body == "**Waiting on: Aaron**: Which hotel, A or B?"
    assert TaskActivity.objects.filter(task=task, action=TaskActivity.COMMENTED).count() == 1


@pytest.mark.django_db
def test_a_new_reason_for_the_same_person_and_clearing_with_an_answer(avery, aaron, home):
    task = _task(avery, workspace=home)
    waiting = _field(home, "Waiting on")
    fields.set_fields(task, {waiting: "Aaron"}, {waiting: "Which hotel?"}, actor=avery, source="web")

    values, reasons = fields.named_changes(task, reasons={"Waiting on": "And which flight?"})
    fields.set_fields(task, values, reasons, actor=avery, source="mcp")
    task.refresh_from_db()
    assert task.field_reasons[waiting.key] == "And which flight?"

    fields.set_fields(task, {waiting: ""}, answers={waiting: "Hotel A, the 8am flight"}, actor=aaron, source="web")
    task.refresh_from_db()
    assert task.field_values == {} and task.field_reasons == {}
    assert list(TaskComment.objects.values_list("body", flat=True)) == [
        "**Waiting on: Aaron**: Which hotel?",
        "**Waiting on: Aaron**: And which flight?",
        "**Waiting on: Aaron** (cleared): Hotel A, the 8am flight",
    ]


@pytest.mark.django_db
def test_clearing_from_the_panel_posts_the_answer(client, avery):
    client.force_login(avery)
    personal = Workspace.objects.get(owner=avery)
    waiting = _field(personal, "Waiting on")
    task = _task(avery, "Pick a pace")
    fields.set_fields(task, {waiting: "Avery"}, {waiting: "A or B?"}, actor=avery, source="web")

    client.post(
        reverse("boards:task-panel-update", args=[task.pk]),
        _panel_post(task, **{f"field_{waiting.key}": "", f"field_reason_{waiting.key}": "B, 2:10"}),
    )

    task.refresh_from_db()
    assert task.field_values == {}
    assert TaskComment.objects.last().body == "**Waiting on: Avery** (cleared): B, 2:10"


@pytest.mark.django_db
def test_renaming_an_option_keeps_it_and_removing_one_clears_it(avery, home):
    priority = _field(home, "Priority")
    low = _option_id(priority, "Low")
    normal = _option_id(priority, "Normal")
    keeps = _task(avery, workspace=home, field_values={priority.key: low})
    loses = _task(avery, workspace=home, field_values={priority.key: normal})

    fields.update_field(priority, options_text="Critical, Someday")

    priority.refresh_from_db()
    assert [o["label"] for o in priority.options] == ["Critical", "Someday"]
    assert _option_id(priority, "Someday") == normal
    keeps.refresh_from_db()
    loses.refresh_from_db()
    assert keeps.field_values == {}
    assert fields.values_by_name(loses) == {"Priority": "Someday"}


@pytest.mark.django_db
def test_deleting_a_field_clears_its_values(avery, home):
    size = _field(home, "Size")
    task = _task(avery, workspace=home, field_values={size.key: _option_id(size, "M")})

    fields.delete_field(size)

    task.refresh_from_db()
    assert task.field_values == {}


@pytest.mark.django_db
def test_field_names_are_unique_in_a_workspace(home):
    with pytest.raises(fields.FieldError, match="already a field"):
        fields.create_field(home, name="priority", kind="text")


@pytest.mark.django_db
def test_recurrence_copies_values_but_not_who_it_waited_on(avery, aaron, home):
    priority, waiting = _field(home, "Priority"), _field(home, "Waiting on")
    task = _task(avery, workspace=home, recurrence_days=7)
    fields.set_fields(
        task, {priority: "Low", waiting: "Aaron"}, {waiting: "Need the van"}, actor=avery, source="web"
    )
    task.refresh_from_db()

    following = task.spawn_recurrence(task.created_at.date())

    assert following.field_values == {priority.key: _option_id(priority, "Low")}
    assert following.field_reasons == {}


@pytest.mark.django_db
def test_moving_to_another_workspace_keeps_matching_fields(avery, aaron, home):
    from apps.tasks.moving import move_to_workspace

    personal = Workspace.objects.get(owner=avery)
    priority, waiting = _field(personal, "Priority"), _field(personal, "Waiting on")
    fields.update_field(_field(home, "Priority"), options_text="Critical, Low")
    task = _task(avery)
    fields.set_fields(task, {priority: "Low", waiting: "Avery"}, {waiting: "Me later"}, actor=avery, source="web")
    task.refresh_from_db()

    move_to_workspace(avery, [task], home, source="web")

    task.refresh_from_db()
    home_priority = _field(home, "Priority")
    assert task.field_values == {
        home_priority.key: _option_id(home_priority, "Low"),
        _field(home, "Waiting on").key: avery.pk,
    }
    assert fields.reasons_by_name(task) == {"Waiting on": "Me later"}


# ── Board filter and list ──────────────────────────────────────────────────────


@pytest.mark.django_db
def test_filter_sort_and_group_by_a_field(avery, aaron, home):
    priority, waiting = _field(home, "Priority"), _field(home, "Waiting on")
    critical, low = _option_id(priority, "Critical"), _option_id(priority, "Low")
    a = _task(avery, "A", workspace=home, field_values={priority.key: low})
    b = _task(avery, "B", workspace=home, field_values={priority.key: critical, waiting.key: aaron.pk})
    c = _task(avery, "C", workspace=home)

    task_filter = TaskFilter.from_config({"fields": {priority.key: critical}})
    assert [t.title for t in task_filter.apply([a, b, c])] == ["B"]
    assert TaskFilter.from_config({"fields": {waiting.key: str(aaron.pk)}}).apply([a, b, c]) == [b]
    assert task_filter.active_count() == 1

    ordered = sort_tasks([a, b, c], f"field:{priority.pk}", "asc", [])
    assert [t.title for t in ordered] == ["B", "A", "C"]

    groups = group_tasks(ordered, f"field:{priority.pk}", statuses=[], viewer=avery, today=None)
    assert [(g["label"], [t.title for t in g["tasks"]]) for g in groups] == [
        ("Critical", ["B"]), ("Low", ["A"]), ("No priority", ["C"]),
    ]
    by_person = group_tasks(ordered, f"field:{waiting.pk}", statuses=[], viewer=aaron, today=None)
    assert [g["label"] for g in by_person] == ["Me", "No waiting on"]


@pytest.mark.django_db
def test_board_filter_form_sets_a_field_filter(client, avery):
    client.force_login(avery)
    board = Board.objects.get(user=avery)
    priority = _field(board.workspace, "Priority")
    critical = _option_id(priority, "Critical")
    _task(avery, "Urgent", field_values={priority.key: critical})
    _task(avery, "Whenever")

    response = client.post(
        reverse("boards:board-filter"), {"board_id": board.pk, f"field_{priority.key}": critical},
        HTTP_HX_REQUEST="true", HTTP_HX_CURRENT_URL="http://testserver/list/",
    )

    content = response.content.decode()
    assert "Urgent" in content and "Whenever" not in content
    assert "Priority: Critical" in content


# ── The task panel ─────────────────────────────────────────────────────────────


@pytest.fixture
def logged_in(client, avery, aaron):
    client.force_login(avery)
    return client


def _panel_post(task, **extra):
    data = {
        "title": task.title, "notes": "", "due_date": "", "tags": "",
        "recurrence_days": "", "recurrence_from": "completion",
    }
    data.update(extra)
    return data


@pytest.mark.django_db
def test_panel_shows_and_saves_fields(logged_in, avery):
    personal = Workspace.objects.get(owner=avery)
    priority, waiting = _field(personal, "Priority"), _field(personal, "Waiting on")
    task = _task(avery, "Book the hotel")

    form = logged_in.get(reverse("boards:task-panel-edit", args=[task.pk])).content.decode()
    assert f'name="field_{priority.key}"' in form
    assert f'name="field_reason_{waiting.key}"' in form

    response = logged_in.post(
        reverse("boards:task-panel-update", args=[task.pk]),
        _panel_post(task, **{f"field_{priority.key}": _option_id(priority, "Critical")}),
    )

    assert response.status_code == 200
    task.refresh_from_db()
    assert fields.values_by_name(task) == {"Priority": "Critical"}
    view = logged_in.get(reverse("boards:task-panel", args=[task.pk])).content.decode()
    assert "Priority" in view and "Critical" in view


@pytest.mark.django_db
def test_panel_asks_why_and_keeps_what_was_typed(logged_in, avery):
    personal = Workspace.objects.get(owner=avery)
    waiting = _field(personal, "Waiting on")
    task = _task(avery, "Book the hotel")

    response = logged_in.post(
        reverse("boards:task-panel-update", args=[task.pk]),
        _panel_post(task, title="Book the hotel by Friday", **{f"field_{waiting.key}": str(avery.pk)}),
    )

    content = response.content.decode()
    assert "Say why when you set Waiting on" in content
    assert 'value="Book the hotel by Friday"' in content
    task.refresh_from_db()
    assert task.title == "Book the hotel" and task.field_values == {}

    logged_in.post(
        reverse("boards:task-panel-update", args=[task.pk]),
        _panel_post(task, **{f"field_{waiting.key}": str(avery.pk), f"field_reason_{waiting.key}": "Pick dates"}),
    )
    task.refresh_from_db()
    assert task.field_reasons == {waiting.key: "Pick dates"}


@pytest.mark.django_db
def test_create_panel_sets_fields(logged_in, avery):
    personal = Workspace.objects.get(owner=avery)
    size = _field(personal, "Size")

    logged_in.post(
        reverse("boards:task-panel-create"),
        {"title": "Paint", "due_date": "", "tags": "", "recurrence_days": "", "recurrence_from": "completion",
         f"field_{size.key}": _option_id(size, "L")},
        HTTP_HX_CURRENT_URL="http://testserver/board/",
    )

    task = Task.objects.get(title="Paint")
    assert fields.values_by_name(task) == {"Size": "L"}
    assert not TaskActivity.objects.filter(task=task, field__startswith="field:").exists()


@pytest.mark.django_db
def test_cards_show_field_chips(logged_in, avery):
    personal = Workspace.objects.get(owner=avery)
    priority = _field(personal, "Priority")
    _task(avery, "Urgent", field_values={priority.key: _option_id(priority, "Critical")})

    content = logged_in.get(reverse("boards:board")).content.decode()

    assert 'class="field-chip" title="Priority: Critical"' in content


# ── Settings ───────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_owners_manage_fields_in_settings(client, avery, aaron, home):
    from apps.workspaces.access import SESSION_KEY

    client.force_login(avery)
    session = client.session
    session[SESSION_KEY] = home.pk
    session.save()

    page = client.get(reverse("users:settings-board")).content.decode()
    assert "Waiting on" in page and "Add a preset" in page

    client.post(reverse("users:field-create"), {"name": "Effort", "kind": "select", "options": "Easy, Hard"})
    effort = _field(home, "Effort")
    assert [o["label"] for o in effort.options] == ["Easy", "Hard"]

    client.post(reverse("users:field-update", args=[effort.pk]), {"name": "Energy", "options": "Easy, Hard", "ask_reason": "1"})
    effort.refresh_from_db()
    assert (effort.name, effort.ask_reason) == ("Energy", True)

    client.post(reverse("users:field-move", args=[effort.pk]), {"direction": "up"})
    assert list(TaskField.objects.filter(workspace=home).values_list("name", flat=True))[-2] == "Energy"

    client.post(reverse("users:field-preset"), {"preset": "reading"})
    assert _field(home, "Author").kind == "text"

    client.post(reverse("users:field-delete", args=[effort.pk]))
    assert not TaskField.objects.filter(pk=effort.pk).exists()

    client.force_login(aaron)
    session = client.session
    session[SESSION_KEY] = home.pk
    session.save()
    response = client.post(reverse("users:field-create"), {"name": "Nope", "kind": "text"})
    assert response.status_code == 403


# ── API ────────────────────────────────────────────────────────────────────────


def _api(user, workspace=None, **headers):
    token, _ = Token.objects.get_or_create(user=user)
    client = APIClient()
    if workspace is not None:
        headers["HTTP_X_WORKSPACE_ID"] = str(workspace.pk)
    client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}", **headers)
    return client


@pytest.mark.django_db
def test_api_reads_and_writes_fields_by_name(avery, aaron, home):
    api = _api(avery, home, HTTP_X_VTODO_CLIENT="mcp")

    created = api.post(reverse("task-list"), {
        "title": "Book flights",
        "custom_fields": {"Priority": "Critical", "Waiting on": "Aaron"},
        "field_reasons": {"Waiting on": "Drive or fly?"},
    }, format="json")

    assert created.status_code == 201, created.data
    assert created.data["custom_fields"] == {"Priority": "Critical", "Waiting on": "Aaron"}
    assert created.data["field_reasons"] == {"Waiting on": "Drive or fly?"}
    task = Task.objects.get(pk=created.data["id"])
    assert TaskComment.objects.get(task=task).body == "**Waiting on: Aaron**: Drive or fly?"

    updated = api.patch(
        reverse("task-detail", args=[task.pk]), {"custom_fields": {"Priority": None, "Size": "S"}}, format="json"
    )
    assert updated.data["custom_fields"] == {"Size": "S", "Waiting on": "Aaron"}

    listed = api.get(reverse("task-list"), {"field": ["Size=S", "Waiting on=Aaron"]}).data
    assert [t["id"] for t in listed] == [task.pk]
    assert api.get(reverse("task-list"), {"field": "Priority=Critical"}).data == []
    assert [t["id"] for t in api.get(reverse("task-list"), {"field": "Priority="}).data] == [task.pk]


@pytest.mark.django_db
def test_api_refuses_a_missing_reason_without_creating_the_task(avery, aaron, home):
    response = _api(avery, home).post(reverse("task-list"), {
        "title": "Book flights", "custom_fields": {"Waiting on": "Aaron"},
    }, format="json")

    assert response.status_code == 400
    assert "Say why" in str(response.data["custom_fields"])
    assert not Task.objects.filter(title="Book flights").exists()


@pytest.mark.django_db
def test_api_unknown_field_and_bad_filter(avery, home):
    api = _api(avery, home)

    response = api.post(reverse("task-list"), {"title": "X", "custom_fields": {"Mood": "Good"}}, format="json")
    assert response.status_code == 400
    assert "Priority, Size, Waiting on" in str(response.data)
    assert api.get(reverse("task-list"), {"field": "Priority"}).status_code == 400


@pytest.mark.django_db
def test_api_lists_the_workspace_fields(avery, aaron, home):
    rows = _api(avery, home).get(reverse("taskfield-list")).data

    assert [(r["name"], r["kind"], r["ask_reason"]) for r in rows] == [
        ("Priority", "select", False), ("Size", "select", False), ("Waiting on", "person", True),
    ]
    assert rows[0]["options"][0] == {"label": "Critical", "color": "rose"}
    # A person field lists who it can name, for the phone's picker.
    assert {o["label"] for o in rows[2]["options"]} == {"Avery", "Aaron"}


# ── Converting tags ────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_tags_to_fields(avery, home):
    fields.apply_preset(home, "planning")
    priority, size, kind = _field(home, "Priority"), _field(home, "Size"), _field(home, "Type")
    old = _task(avery, workspace=home, tags=["priority-polish", "size-m", "type-bug", "sprint-6", "work"])
    kept = _task(avery, workspace=home, tags=["priority-critical"], field_values={priority.key: _option_id(priority, "Low")})

    call_command("tags_to_fields")
    old.refresh_from_db()
    assert old.field_values == {}

    call_command("tags_to_fields", "--apply", "--remove-tags")

    old.refresh_from_db()
    kept.refresh_from_db()
    assert fields.values_by_name(old) == {"Priority": "Low", "Size": "M", "Type": "Bug"}
    assert old.tags == ["sprint-6", "work"]
    assert kept.field_values == {priority.key: _option_id(priority, "Low")}
    assert kept.tags == ["priority-critical"]
    assert size.key in old.field_values and kind.key in old.field_values
