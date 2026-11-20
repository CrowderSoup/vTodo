"""Custom field values on cards, rows, the task panel and its forms."""

from django import template

from apps.tasks.fields import display, person_name, workspace_fields
from apps.tasks.models import TaskField

register = template.Library()


def _people(workspace_id):
    from apps.tasks.claims import assignable_users
    from apps.workspaces.access import request_memo
    from apps.workspaces.models import Workspace

    def load():
        workspace = Workspace.objects.filter(pk=workspace_id).first()
        return list(assignable_users(workspace)) if workspace else []

    return request_memo(("field_people", workspace_id), load)


def _names(workspace_id, fields):
    if not any(f.kind == TaskField.PERSON for f in fields):
        return {}
    return {p.pk: person_name(p) for p in _people(workspace_id)}


def field_rows(task):
    """[{field, value, label, color, reason}] for the fields this task has set."""
    fields = workspace_fields(task.workspace_id)
    values = task.field_values or {}
    if not values:
        return []
    names = _names(task.workspace_id, fields)
    rows = []
    for task_field in fields:
        value = values.get(task_field.key)
        if value is None:
            continue
        label = display(task_field, value, names)
        if not label:
            continue
        option = task_field.option(value) if task_field.kind == TaskField.SELECT else None
        rows.append({
            "field": task_field,
            "value": value,
            "label": label,
            "color": (option or {}).get("color", ""),
            "reason": (task.field_reasons or {}).get(task_field.key, ""),
        })
    return rows


@register.inclusion_tag("partials/_task_field_chips.html")
def task_field_chips(task):
    return {"rows": field_rows(task)}


@register.simple_tag
def task_field_rows(task):
    return field_rows(task)


@register.simple_tag
def task_field_inputs(task=None, workspace_id=None, posted=None):
    """What the edit and create forms show for each field: its current (or
    just-posted) value, and the choices a select or person field offers."""
    workspace_id = workspace_id or task.workspace_id
    fields = workspace_fields(workspace_id)
    values = (task.field_values if task is not None else None) or {}
    reasons = (task.field_reasons if task is not None else None) or {}
    posted = posted or {}
    people = None
    inputs = []
    for task_field in fields:
        key = task_field.key
        if key in posted:
            current = posted[key]
        else:
            stored = values.get(key)
            if stored is None:
                current = ""
            elif task_field.kind == TaskField.CHECKBOX:
                current = "yes"
            else:
                current = str(stored)
        choices = []
        if task_field.kind == TaskField.SELECT:
            choices = [(o["id"], o["label"]) for o in task_field.options]
        elif task_field.kind == TaskField.PERSON:
            if people is None:
                people = _people(workspace_id)
            choices = [(str(p.pk), person_name(p) + (" (agent)" if p.is_agent else "")) for p in people]
        inputs.append({
            "field": task_field,
            "name": f"field_{key}",
            "current": current,
            "choices": choices,
            "reason": reasons.get(key, ""),
            "reason_value": posted.get(f"reason_{key}", ""),
        })
    return inputs


@register.simple_tag
def field_filters(workspace_id, active=None, viewer=None):
    """The filter bar's field filters: one select per choice, person or yes/no
    field, with what's chosen now. [{field, name, choices, current, current_label}]"""
    active = active or {}
    out = []
    for task_field in workspace_fields(workspace_id):
        if task_field.kind == TaskField.SELECT:
            choices = [(o["id"], o["label"]) for o in task_field.options]
        elif task_field.kind == TaskField.PERSON:
            people = sorted(
                _people(workspace_id),
                key=lambda p: (viewer is None or p.pk != viewer.pk, person_name(p).casefold()),
            )
            choices = [
                (str(p.pk), "Me" if viewer is not None and p.pk == viewer.pk else person_name(p)) for p in people
            ]
        elif task_field.kind == TaskField.CHECKBOX:
            choices = [("yes", "Yes")]
        else:
            continue
        current = active.get(task_field.key, "")
        out.append({
            "field": task_field,
            "name": f"field_{task_field.key}",
            "choices": choices,
            "current": current,
            "current_label": next((label for value, label in choices if value == current), ""),
        })
    return out
