"""What the Filter menu and its chips show.

The menu lists one entry per thing you can filter by (Due date, each custom
field that has choices, Tags). Each opens a list of checkboxes, so a filter
can take several values: "Priority is Critical or Normal". The chips below the
toolbar read the same way: field, "is" or "is any of", the values, and ×.
"""

from apps.tasks.fields import person_name, workspace_fields
from apps.tasks.models import TaskField

from .filtering import DUE_OVERDUE, DUE_THIS_WEEK, DUE_TODAY

DUE_OPTIONS = (
    (DUE_OVERDUE, "Overdue"),
    (DUE_TODAY, "Due today"),
    (DUE_THIS_WEEK, "Due this week"),
)


def _people(workspace_id):
    from apps.tasks.templatetags.task_fields import _people as people

    return people(workspace_id)


def _entry(key, name, label, icon, choices, picked):
    """One menu entry. `name` is the form input's name; `choices` are
    (value, label, color) triples; `picked` the values ticked now, in the order
    they were picked."""
    picked = list(picked)
    labels = dict((value, choice_label) for value, choice_label, _ in choices)
    colors = dict((value, color) for value, _, color in choices)
    return {
        "key": key,
        "name": name,
        "label": label,
        "icon": icon,
        "options": [
            {"value": value, "label": choice_label, "color": color, "checked": value in picked}
            for value, choice_label, color in choices
        ],
        # Values no longer offered (an option since deleted) still show on
        # their chip, so they can be removed.
        "picked": [
            {"value": value, "label": labels.get(value, value), "color": colors.get(value, "")}
            for value in picked
        ],
    }


def filter_menu(task_filter, workspace_id, viewer, tags=(), include_due=True):
    """The Filter menu's entries, in menu order. `tags` are the tags on the
    tasks in view, offered under Tags."""
    entries = []
    if include_due:
        entries.append(_entry(
            "due", "due", "Due date", "i-clock",
            [(value, label, "") for value, label in DUE_OPTIONS], task_filter.due,
        ))

    active = dict(task_filter.fields)
    for task_field in workspace_fields(workspace_id):
        if task_field.kind == TaskField.SELECT:
            choices = [(o["id"], o["label"], o.get("color", "")) for o in task_field.options]
            icon = "i-sort"
        elif task_field.kind == TaskField.PERSON:
            people = sorted(
                _people(workspace_id),
                key=lambda p: (viewer is None or p.pk != viewer.pk, person_name(p).casefold()),
            )
            choices = [
                (str(p.pk), "Me" if viewer is not None and p.pk == viewer.pk else person_name(p), "")
                for p in people
            ]
            icon = "i-user"
        elif task_field.kind == TaskField.CHECKBOX:
            choices = [("yes", "Yes", "")]
            icon = "i-checkbox"
        else:
            continue
        entries.append(_entry(
            task_field.key, f"field_{task_field.key}", task_field.name, icon,
            choices, active.get(task_field.key, ()),
        ))

    offered = sorted(set(tags) | set(task_filter.tags), key=str.casefold)
    entries.append(_entry(
        "tags", "tags", "Tags", "i-tag", [(tag, f"#{tag}", "") for tag in offered], task_filter.tags,
    ))
    return entries
