"""Ordering and grouping tasks for the list view.

Done tasks always go below open ones: within each group, whatever the sort.
A task is done when it has `completed_at` (TaskState.DONE; archived tasks
never reach the list).
"""

from datetime import timedelta

from .filtering import GROUP_NONE, SORT_DESC, field_token

NO_DUE_DATE_LABEL = "No due date"


def _manual_key(task):
    return (task.order, task.created_at)


def _assignee_name(task):
    assignee = task.assignee
    return (assignee.display_name or assignee.username).casefold() if assignee else None


def custom_field(key, tasks):
    """The TaskField a "field:<id>" sort or group names, or None."""
    from apps.tasks.fields import workspace_fields

    kind, _, pk = (key or "").partition(":")
    if kind != "field" or not pk.isdigit() or not tasks:
        return None
    return next((f for f in workspace_fields(tasks[0].workspace_id) if f.pk == int(pk)), None)


def _people_names(task_field, tasks):
    from apps.tasks.fields import person_name
    from apps.users.models import User

    if task_field is None or task_field.kind != "person":
        return {}
    ids = {t.field_values.get(task_field.key) for t in tasks if (t.field_values or {}).get(task_field.key)}
    return {u.pk: person_name(u) for u in User.objects.filter(pk__in=ids)}


def _field_sort_value(task, task_field, names):
    value = (task.field_values or {}).get(task_field.key)
    if value is None:
        return None
    if task_field.kind == "select":
        ids = [o["id"] for o in task_field.options]
        return ids.index(value) if value in ids else None
    if task_field.kind == "person":
        return names.get(value, "").casefold() or None
    if task_field.kind == "number":
        return value if isinstance(value, (int, float)) else None
    if task_field.kind == "checkbox":
        return 0
    return str(value).casefold()


def _sort_value(task, sort, status_rank, field_sort=None):
    """The value a task sorts by, or None when it has none (no due date, nobody
    assigned). Those go last in either direction."""
    if field_sort is not None:
        return _field_sort_value(task, *field_sort)
    if sort == "due":
        if task.due_date is None:
            return None
        # A date with no time comes before the same date with a time, as on the calendar.
        return (task.due_date, task.due_time is not None, task.due_time or "")
    if sort == "status":
        return status_rank.get(task.status)
    if sort == "assignee":
        return _assignee_name(task)
    if sort == "title":
        return task.title.casefold()
    if sort == "created":
        return task.created_at
    if sort == "updated":
        return task.updated_at
    return _manual_key(task)


def sort_tasks(tasks, sort, sort_dir, statuses):
    """Open tasks in the chosen order, then done tasks in the same order. Ties,
    and tasks with nothing to sort by, keep the board's order."""
    status_rank = {status.slug: rank for rank, status in enumerate(statuses)}
    descending = sort_dir == SORT_DESC
    tasks = list(tasks)
    task_field = custom_field(sort, tasks)
    field_sort = (task_field, _people_names(task_field, tasks)) if task_field else None
    if field_sort is None and sort.startswith("field:"):
        sort = "manual"  # a field that's gone

    def value(task):
        return _sort_value(task, sort, status_rank, field_sort)

    def ordered(group):
        group = sorted(group, key=_manual_key)
        valued = [t for t in group if value(t) is not None]
        missing = [t for t in group if value(t) is None]
        # sorted() is stable, so equal values keep the manual order above.
        valued.sort(key=value, reverse=descending)
        return valued + missing

    open_tasks = [t for t in tasks if not t.completed_at]
    done_tasks = [t for t in tasks if t.completed_at]
    return ordered(open_tasks) + ordered(done_tasks)


def _due_bucket(task, today):
    if task.completed_at:
        # A finished task isn't overdue or due today any more.
        return "done"
    if task.due_date is None:
        return "none"
    if task.due_date < today:
        return "overdue"
    if task.due_date == today:
        return "today"
    if task.due_date <= today + timedelta(days=7):
        return "this_week"
    return "later"


DUE_GROUPS = (
    ("overdue", "Overdue"),
    ("today", "Today"),
    ("this_week", "Next 7 days"),
    ("later", "Later"),
    ("none", NO_DUE_DATE_LABEL),
    ("done", "Done"),
)


def _group(group, value, label, tasks, color=""):
    return {"key": f"{group}:{value}", "label": label, "color": color, "tasks": tasks}


def group_tasks(tasks, group, *, statuses, viewer, today):
    """`tasks` (already sorted) split into groups, in display order. Each group
    is {key, label, color, tasks}; `key` is what collapsing a group stores.
    Empty groups are left out. With no grouping there is one group, labelled ""."""
    if group == "status":
        known = {status.slug for status in statuses}
        groups = [
            _group("status", status.slug, status.name, [t for t in tasks if t.status == status.slug], status.color)
            for status in statuses
        ]
        groups.append(_group("status", "", "No status", [t for t in tasks if t.status not in known]))
    elif group == "assignee":
        people = {}
        for task in tasks:
            if task.assignee_id is not None:
                people.setdefault(task.assignee_id, task.assignee)
        # The person looking first, then everyone else by name.
        order = sorted(
            people.values(),
            key=lambda u: (u.pk != viewer.pk, (u.display_name or u.username).casefold()),
        )
        groups = [
            _group(
                "assignee", person.pk,
                "Me" if person.pk == viewer.pk else (person.display_name or person.username),
                [t for t in tasks if t.assignee_id == person.pk],
            )
            for person in order
        ]
        groups.append(_group("assignee", "", "Unassigned", [t for t in tasks if t.assignee_id is None]))
    elif group == "due":
        buckets = {}
        for task in tasks:
            buckets.setdefault(_due_bucket(task, today), []).append(task)
        groups = [_group("due", value, label, buckets.get(value, [])) for value, label in DUE_GROUPS]
    elif group == "tag":
        # A task with two tags is in both groups.
        tags = sorted({tag for task in tasks for tag in task.tags}, key=str.casefold)
        groups = [_group("tag", tag, tag, [t for t in tasks if tag in t.tags]) for tag in tags]
        groups.append(_group("tag", "", "Untagged", [t for t in tasks if not t.tags]))
    elif custom_field(group, list(tasks)) is not None:
        groups = _field_groups(group, custom_field(group, list(tasks)), tasks, viewer)
    else:
        return [_group(GROUP_NONE, "", "", list(tasks))]
    return [g for g in groups if g["tasks"]]


def _field_groups(group, task_field, tasks, viewer):
    """One group per option (in order), person or value, then "No <field>"."""
    from apps.tasks.fields import display

    key = task_field.key

    def token(task):
        return field_token((task.field_values or {}).get(key))

    if task_field.kind == "select":
        groups = [
            _group(group, o["id"], o["label"], [t for t in tasks if token(t) == o["id"]], o.get("color", ""))
            for o in task_field.options
        ]
    else:
        names = _people_names(task_field, list(tasks))
        seen = []
        for task in tasks:
            raw = (task.field_values or {}).get(key)
            if raw is not None and field_token(raw) not in [s for s, _ in seen]:
                seen.append((field_token(raw), raw))
        if task_field.kind == "person":
            seen.sort(key=lambda item: (item[1] != viewer.pk, names.get(item[1], "").casefold()))
        else:
            seen.sort(key=lambda item: str(item[1]).casefold())
        groups = []
        for value, raw in seen:
            label = display(task_field, raw, names)
            if task_field.kind == "person" and raw == viewer.pk:
                label = "Me"
            elif task_field.kind == "checkbox":
                label = task_field.name
            groups.append(_group(group, value, label, [t for t in tasks if token(t) == value]))
    groups.append(_group(group, "", f"No {task_field.name.lower()}", [t for t in tasks if not token(t)]))
    return groups
