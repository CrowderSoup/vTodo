"""Every workspace gets the same four statuses: Backlog, To Do, In Progress,
Done. Statuses stop being something you build; that also lets a task move
between workspaces without mapping one set of statuses onto another.

For each workspace:
- The four are created if missing, and named, ordered and flagged as the
  defaults are. A status's colour is kept.
- A task in any other status lands in Done if that status meant done, and in
  To Do otherwise. A To Do task keeps what it was as a tag (a "Blocked" task
  gets the tag "blocked"), so nothing is lost.
- previous_status (where a done task goes back to when it's reopened) and the
  board's lane filters are pointed at the four as well.
- The other statuses are deleted. A default status that pointed at one is
  cleared (the FK is SET_NULL).
"""
from django.db import migrations
from django.utils import timezone
from django.utils.text import slugify

FIXED = [
    ("Backlog", "backlog", 0, False),
    ("To Do", "todo", 1, False),
    ("In Progress", "in_progress", 2, False),
    ("Done", "done", 3, True),
]
FIXED_SLUGS = {slug for _, slug, _, _ in FIXED}


def tag_for(name):
    return slugify(name).replace("_", "-")[:50] or "status"


def forwards(apps, schema_editor):
    Workspace = apps.get_model("workspaces", "Workspace")
    TaskStatus = apps.get_model("tasks", "TaskStatus")
    Task = apps.get_model("tasks", "Task")
    try:
        Column = apps.get_model("boards", "Column")
    except LookupError:  # boards.0012 removed custom lanes; tests run this on today's models
        Column = None

    for workspace in Workspace.objects.all():
        existing = {s.slug: s for s in TaskStatus.objects.filter(workspace=workspace)}
        extras = {slug: s for slug, s in existing.items() if slug not in FIXED_SLUGS}

        for name, slug, order, is_done in FIXED:
            row = existing.get(slug)
            if row is None:
                TaskStatus.objects.create(
                    workspace=workspace, name=name, slug=slug, order=order, is_done=is_done, color=""
                )
                continue
            flipped = row.is_done != is_done
            row.name, row.order, row.is_done = name, order, is_done
            row.save(update_fields=["name", "order", "is_done"])
            if flipped:
                # What lifecycle.status_redefined does: the tasks follow the flag.
                tasks = Task.objects.filter(workspace=workspace, status=slug)
                if is_done:
                    tasks.filter(completed_at__isnull=True).update(
                        completed_at=timezone.now(), previous_status="", claimed_by=None, claim_expires_at=None
                    )
                else:
                    tasks.filter(completed_at__isnull=False).update(completed_at=None, previous_status="")

        for slug, row in extras.items():
            for task in Task.objects.filter(workspace=workspace, status=slug):
                if row.is_done:
                    task.status = "done"
                    if task.completed_at is None:
                        task.completed_at = timezone.now()
                else:
                    task.status = "todo"
                    tags = list(task.tags or [])
                    tag = tag_for(row.name)
                    if tag not in tags:
                        tags.append(tag)
                    task.tags = tags
                    task.completed_at = None
                task.save(update_fields=["status", "tags", "completed_at"])

        Task.objects.filter(workspace=workspace, previous_status__in=list(extras)).update(previous_status="todo")

        for column in Column.objects.filter(board__workspace=workspace) if Column else []:
            config = dict(column.filter_config or {})
            statuses = config.get("statuses") or []
            if not any(s in extras for s in statuses):
                continue
            mapped = []
            for s in statuses:
                s = s if s in FIXED_SLUGS else ("done" if extras[s].is_done else "todo")
                if s not in mapped:
                    mapped.append(s)
            config["statuses"] = mapped
            column.filter_config = config
            column.save(update_fields=["filter_config"])

        TaskStatus.objects.filter(pk__in=[s.pk for s in extras.values()]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("tasks", "0017_attachment_activity"),
        ("boards", "0011_alter_board_user"),
        ("workspaces", "0002_workspace_default_status"),
        ("users", "0007_user_default_view"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
