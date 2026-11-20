"""Custom task fields: what a workspace defines (TaskField) and what each task
holds (Task.field_values, Task.field_reasons).

Every path that sets a value (the web forms, the API, MCP) goes through
`apply_changes`, so the same rules hold everywhere:

- A value is parsed from what a person types: an option's label, a person's
  name or id, a number, a date (YYYY-MM-DD), yes/no.
- A field with `ask_reason` (Waiting on) needs a reason whenever it gets a new
  value. The reason is kept on the task and posted as a comment, so the person
  being waited on sees what's needed.
- Each changed field gets one history row, "field:<id>", with display values.
"""

import secrets
from dataclasses import dataclass, field
from datetime import date

from django.db import transaction

from apps.tasks.models import CUSTOM_FIELD_PREFIX, Project, Task, TaskActivity, TaskComment, TaskField

MAX_REASON = 500
MAX_TEXT = 500

# A select option's color, in the same palette as projects.
COLORS = Project.COLORS


def _option(label, color):
    return {"label": label, "color": color}


# (name, kind, options, ask_reason). Options are (label, color).
PRIORITY = ("Priority", TaskField.SELECT, [("Critical", "rose"), ("Normal", "sky"), ("Low", "slate")], False)
SIZE = ("Size", TaskField.SELECT, [("S", "sage"), ("M", "teal"), ("L", "plum")], False)
WAITING_ON = ("Waiting on", TaskField.PERSON, [], True)

DEFAULT_FIELDS = (PRIORITY, SIZE, WAITING_ON)

PRESETS = {
    "planning": {
        "label": "Planning",
        "help": "Priority, Size, Waiting on, Type and Firm deadline, for projects with a backlog.",
        "fields": (
            PRIORITY,
            SIZE,
            WAITING_ON,
            (
                "Type",
                TaskField.SELECT,
                [
                    ("Feature", "teal"),
                    ("Bug", "rose"),
                    ("Chore", "slate"),
                    ("Decision", "marigold"),
                    ("Plan", "sky"),
                    ("Research", "plum"),
                ],
                False,
            ),
            ("Firm deadline", TaskField.CHECKBOX, [], False),
        ),
    },
    "household": {
        "label": "Household",
        "help": "Where it happens, and who it's waiting on.",
        "fields": (
            (
                "Where",
                TaskField.SELECT,
                [("Home", "sage"), ("Errand", "marigold"), ("Online", "sky"), ("Phone", "plum")],
                False,
            ),
            WAITING_ON,
        ),
    },
    "reading": {
        "label": "Reading list",
        "help": "Author, Format and Rating, for a list of books.",
        "fields": (
            ("Author", TaskField.TEXT, [], False),
            (
                "Format",
                TaskField.SELECT,
                [("Print", "copper"), ("Ebook", "sky"), ("Audiobook", "plum")],
                False,
            ),
            ("Rating", TaskField.NUMBER, [], False),
        ),
    },
}


class FieldError(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def new_option_id():
    return secrets.token_hex(4)


def build_options(pairs):
    return [{"id": new_option_id(), **_option(label, color)} for label, color in pairs]


# ── Definitions ────────────────────────────────────────────────────────────────


def workspace_fields(workspace_id):
    """The workspace's fields in order, read once per request."""
    from apps.workspaces.access import request_memo

    return request_memo(
        ("task_fields", workspace_id),
        lambda: list(TaskField.objects.filter(workspace_id=workspace_id)),
    )


def _forget_fields(workspace_id):
    from apps.workspaces.access import forget_request_memo

    forget_request_memo()


def _add(workspace, definitions):
    """Add each (name, kind, options, ask_reason) the workspace doesn't have
    a field of that name for. Returns the new fields."""
    existing = {f.name.casefold() for f in TaskField.objects.filter(workspace=workspace)}
    order = TaskField.objects.filter(workspace=workspace).count()
    added = []
    for name, kind, options, ask_reason in definitions:
        if name.casefold() in existing:
            continue
        added.append(
            TaskField.objects.create(
                workspace=workspace,
                name=name,
                kind=kind,
                options=build_options(options),
                ask_reason=ask_reason,
                order=order,
            )
        )
        existing.add(name.casefold())
        order += 1
    _forget_fields(workspace.pk)
    return added


def provision_fields(workspace):
    """A new workspace's default fields: Priority, Size, Waiting on. Only for
    a workspace that has no fields yet, so it never brings back ones an owner
    deleted."""
    if TaskField.objects.filter(workspace=workspace).exists():
        return []
    return _add(workspace, DEFAULT_FIELDS)


def apply_preset(workspace, key):
    preset = PRESETS.get(key)
    if preset is None:
        raise FieldError("Pick one of the presets.")
    return _add(workspace, preset["fields"])


def _clean_name(name, workspace, exclude_pk=None):
    name = (name or "").strip()
    if not name:
        raise FieldError("Give the field a name.")
    if len(name) > 60:
        raise FieldError("Keep the name under 60 characters.")
    taken = TaskField.objects.filter(workspace=workspace, name__iexact=name)
    if exclude_pk is not None:
        taken = taken.exclude(pk=exclude_pk)
    if taken.exists():
        raise FieldError(f"There's already a field called {name}.")
    return name


def _labels(text):
    """Option labels from "Critical, Normal, Low" (commas or new lines)."""
    seen, labels = set(), []
    for raw in (text or "").replace("\n", ",").split(","):
        label = raw.strip()[:60]
        if label and label.casefold() not in seen:
            seen.add(label.casefold())
            labels.append(label)
    return labels


def merge_options(current, labels):
    """`current` options updated to `labels`. An option keeps its id (so
    tasks keep it) when its label is still there, or when it sits where an
    unmatched label is now: that's a rename. New labels get new ids."""
    by_label = {o["label"].casefold(): o for o in current}
    used = {o["id"] for o in current if o["label"].casefold() in {lbl.casefold() for lbl in labels}}
    merged = []
    for index, label in enumerate(labels):
        option = by_label.get(label.casefold())
        if option is None and index < len(current) and current[index]["id"] not in used:
            option = current[index]
            used.add(option["id"])
        if option is None:
            option = {"id": new_option_id(), "color": COLORS[len(merged) % len(COLORS)]}
        merged.append({"id": option["id"], "label": label, "color": option.get("color") or COLORS[0]})
    return merged


def create_field(workspace, *, name, kind, options_text="", ask_reason=False):
    name = _clean_name(name, workspace)
    if kind not in dict(TaskField.KIND_CHOICES):
        raise FieldError("Pick a kind of field.")
    options = []
    if kind == TaskField.SELECT:
        labels = _labels(options_text)
        if not labels:
            raise FieldError("A choice field needs at least one option.")
        options = [
            {"id": new_option_id(), "label": label, "color": COLORS[i % len(COLORS)]}
            for i, label in enumerate(labels)
        ]
    created = TaskField.objects.create(
        workspace=workspace,
        name=name,
        kind=kind,
        options=options,
        ask_reason=bool(ask_reason),
        order=TaskField.objects.filter(workspace=workspace).count(),
    )
    _forget_fields(workspace.pk)
    return created


def update_field(task_field, *, name=None, options_text=None, ask_reason=None):
    with transaction.atomic():
        if name is not None:
            task_field.name = _clean_name(name, task_field.workspace, exclude_pk=task_field.pk)
        removed = set()
        if options_text is not None and task_field.kind == TaskField.SELECT:
            labels = _labels(options_text)
            if not labels:
                raise FieldError("A choice field needs at least one option.")
            merged = merge_options(task_field.options, labels)
            removed = {o["id"] for o in task_field.options} - {o["id"] for o in merged}
            task_field.options = merged
        if ask_reason is not None:
            task_field.ask_reason = bool(ask_reason)
        task_field.save()
        if removed:
            _clear_values(task_field, lambda value: value in removed)
    _forget_fields(task_field.workspace_id)
    return task_field


def move_field(task_field, direction):
    """Swap with its neighbour: direction -1 is up, +1 is down."""
    fields = list(TaskField.objects.filter(workspace_id=task_field.workspace_id))
    index = next(i for i, f in enumerate(fields) if f.pk == task_field.pk)
    other = index + direction
    if 0 <= other < len(fields):
        fields[index], fields[other] = fields[other], fields[index]
        for order, f in enumerate(fields):
            if f.order != order:
                TaskField.objects.filter(pk=f.pk).update(order=order)
    _forget_fields(task_field.workspace_id)


def delete_field(task_field):
    with transaction.atomic():
        _clear_values(task_field, lambda value: True)
        workspace_id = task_field.workspace_id
        task_field.delete()
    _forget_fields(workspace_id)


def _clear_values(task_field, should_clear):
    key = task_field.key
    for task in Task.objects.filter(workspace_id=task_field.workspace_id, field_values__has_key=key):
        if should_clear(task.field_values.get(key)):
            task.field_values.pop(key, None)
            task.field_reasons.pop(key, None)
            Task.objects.filter(pk=task.pk).update(field_values=task.field_values, field_reasons=task.field_reasons)


# ── Values ─────────────────────────────────────────────────────────────────────


def _people(workspace):
    from apps.tasks.claims import assignable_users

    return list(assignable_users(workspace))


def person_name(user):
    return (user.display_name or user.username) if user else ""


_YES = {"yes", "y", "true", "1", "on", "x"}
_NO = {"no", "n", "false", "0", "off", ""}


def parse(task_field, raw, workspace):
    """The value to store for what someone typed or sent. None clears it."""
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = raw.strip()
        if raw == "":
            return None
    kind = task_field.kind
    if kind == TaskField.SELECT:
        text = str(raw)
        for option in task_field.options:
            if text == option["id"] or text.casefold() == option["label"].casefold():
                return option["id"]
        labels = ", ".join(o["label"] for o in task_field.options)
        raise FieldError(f"{task_field.name} is one of: {labels}.")
    if kind == TaskField.PERSON:
        people = _people(workspace)
        if isinstance(raw, int) or str(raw).isdigit():
            match = [p for p in people if p.pk == int(raw)]
        else:
            match = [p for p in people if person_name(p).casefold() == str(raw).casefold()]
        if len(match) == 1:
            return match[0].pk
        if not match:
            raise FieldError(f"{task_field.name}: pick someone who can work in this workspace.")
        raise FieldError(f"{task_field.name}: more than one person is called {raw}. Use their id.")
    if kind == TaskField.NUMBER:
        try:
            number = float(raw)
        except (TypeError, ValueError):
            raise FieldError(f"{task_field.name} is a number.") from None
        return int(number) if number.is_integer() else number
    if kind == TaskField.DATE:
        try:
            return date.fromisoformat(str(raw)).isoformat()
        except ValueError:
            raise FieldError(f"{task_field.name} is a date, like 2026-12-01.") from None
    if kind == TaskField.CHECKBOX:
        if isinstance(raw, bool):
            return True if raw else None
        text = str(raw).casefold()
        if text in _YES:
            return True
        if text in _NO:
            return None
        raise FieldError(f"{task_field.name} is yes or no.")
    return str(raw)[:MAX_TEXT]


def display(task_field, value, names=None):
    """A stored value as text: an option's label, a person's name."""
    if value is None:
        return ""
    if task_field.kind == TaskField.SELECT:
        option = task_field.option(value)
        return option["label"] if option else ""
    if task_field.kind == TaskField.PERSON:
        if names is not None and value in names:
            return names[value]
        from apps.users.models import User

        return person_name(User.objects.filter(pk=value).first())
    if task_field.kind == TaskField.CHECKBOX:
        return "Yes" if value else ""
    return str(value)


def by_name(fields, name):
    """The field called `name` (any case), or by its id."""
    text = str(name).strip()
    for f in fields:
        if f.name.casefold() == text.casefold() or str(f.pk) == text or f.key == text:
            return f
    names = ", ".join(f.name for f in fields) or "none yet"
    raise FieldError(f"No field called {text}. This workspace's fields: {names}.")


@dataclass
class FieldChanges:
    """What apply_changes did, for history and comments once the task is saved."""

    rows: list = field(default_factory=list)  # (TaskField, old display, new display)
    comments: list = field(default_factory=list)  # comment bodies


def apply_changes(task, values, reasons=None, answers=None):
    """Set field values on `task` (unsaved). `values` maps a TaskField to
    what was typed, `reasons` and `answers` map a TaskField to text. A reason
    sent with a cleared value is taken as the answer. Raises
    FieldError and changes nothing if any value is bad or a reason is missing.
    Save the task, then call `record`."""
    reasons = reasons or {}
    answers = answers or {}
    workspace = task.workspace
    new_values = dict(task.field_values or {})
    new_reasons = dict(task.field_reasons or {})
    changes = FieldChanges()
    names = {p.pk: person_name(p) for p in _people(workspace)} if any(
        f.kind == TaskField.PERSON for f in values
    ) else {}

    for task_field, raw in values.items():
        key = task_field.key
        old = new_values.get(key)
        new = parse(task_field, raw, workspace)
        reason = (reasons.get(task_field) or "").strip()
        if new == old:
            # Same value with a new reason: update the reason and say so.
            if task_field.ask_reason and new is not None and reason and reason != new_reasons.get(key):
                new_reasons[key] = reason[:MAX_REASON]
                changes.comments.append(f"**{task_field.name}: {display(task_field, new, names)}**: {reason}")
            continue
        if new is None:
            new_values.pop(key, None)
            new_reasons.pop(key, None)
            # Clearing it, a reason sent along is the answer.
            answer = (answers.get(task_field) or reason).strip()
            if answer:
                changes.comments.append(
                    f"**{task_field.name}: {display(task_field, old, names)}** (cleared): {answer}"
                )
        else:
            if task_field.ask_reason and not reason:
                raise FieldError(
                    f"Say why when you set {task_field.name}: what's needed from "
                    f"{display(task_field, new, names)}?"
                )
            new_values[key] = new
            if task_field.ask_reason:
                new_reasons[key] = reason[:MAX_REASON]
                changes.comments.append(f"**{task_field.name}: {display(task_field, new, names)}**: {reason}")
            else:
                new_reasons.pop(key, None)
        changes.rows.append((task_field, display(task_field, old, names), display(task_field, new, names)))

    task.field_values = new_values
    task.field_reasons = new_reasons
    return changes


def record(task, changes, *, actor, source):
    """History rows and reason comments for what apply_changes did."""
    from apps.tasks import activity

    for task_field, old, new in changes.rows:
        activity.record(
            task, TaskActivity.UPDATED, actor=actor, source=source,
            field=f"{CUSTOM_FIELD_PREFIX}{task_field.pk}", old=old, new=new,
        )
    for body in changes.comments:
        comment = TaskComment.objects.create(task=task, author=actor, body=body)
        activity.record_comment(comment, TaskActivity.COMMENTED, actor=actor, source=source)


def set_fields(task, values, reasons=None, answers=None, *, actor, source, history=True):
    """apply_changes, save and record, for a saved task. Raises FieldError.
    history=False skips the per-field rows (a task just created already says
    so) but still posts the reasons."""
    with transaction.atomic():
        changes = apply_changes(task, values, reasons, answers)
        if changes.rows or changes.comments:
            task.save(update_fields=["field_values", "field_reasons", "updated_at"])
            if not history:
                changes.rows = []
            record(task, changes, actor=actor, source=source)
    return changes


def named_changes(task, values=None, reasons=None):
    """apply_changes' arguments from {name: value} and {name: reason}, as the
    API and MCP send them."""
    fields = workspace_fields(task.workspace_id)
    values = {by_name(fields, name): raw for name, raw in (values or {}).items()}
    reasons = {by_name(fields, name): text for name, text in (reasons or {}).items()}
    # A reason with no new value is for the value the task already has.
    for task_field in reasons:
        values.setdefault(task_field, (task.field_values or {}).get(task_field.key))
    return values, reasons


def _workspace_names(workspace_id):
    """{user id: name} for everyone a person field here can name, once per request."""
    from apps.workspaces.access import request_memo
    from apps.workspaces.models import Workspace

    def load():
        workspace = Workspace.objects.filter(pk=workspace_id).first()
        return {p.pk: person_name(p) for p in _people(workspace)} if workspace else {}

    return request_memo(("field_names", workspace_id), load)


def values_by_name(task, names=None):
    """{field name: display value} for the fields this task has set."""
    out = {}
    fields = workspace_fields(task.workspace_id)
    if names is None and any(f.kind == TaskField.PERSON and f.key in (task.field_values or {}) for f in fields):
        names = _workspace_names(task.workspace_id)
    for task_field in fields:
        value = (task.field_values or {}).get(task_field.key)
        if value is not None:
            out[task_field.name] = display(task_field, value, names)
    return out


def reasons_by_name(task):
    out = {}
    for task_field in workspace_fields(task.workspace_id):
        reason = (task.field_reasons or {}).get(task_field.key)
        if reason:
            out[task_field.name] = reason
    return out


def carry_to_workspace(task, target):
    """Values for `task` moving to `target`: kept where `target` has a field of
    the same name and kind (a select's option by label). The rest are dropped."""
    source = {f.key: f for f in TaskField.objects.filter(workspace_id=task.workspace_id)}
    targets = {f.name.casefold(): f for f in TaskField.objects.filter(workspace=target)}
    values, reasons = {}, {}
    for key, value in (task.field_values or {}).items():
        old = source.get(key)
        new = targets.get(old.name.casefold()) if old else None
        if new is None or new.kind != old.kind:
            continue
        if old.kind == TaskField.SELECT:
            label = (old.option(value) or {}).get("label", "")
            match = next((o for o in new.options if o["label"].casefold() == label.casefold()), None)
            if match is None:
                continue
            value = match["id"]
        values[new.key] = value
        if key in (task.field_reasons or {}):
            reasons[new.key] = task.field_reasons[key]
    return values, reasons
