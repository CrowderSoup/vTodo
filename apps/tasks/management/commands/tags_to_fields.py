"""Turn tags like "priority-critical" or "size-m" into custom field values.

A tag converts when it reads "<field>-<option>" for one of the workspace's
choice fields: "priority-critical" sets Priority to Critical, "size-m" sets
Size to M, "type-bug" sets Type to Bug where the workspace has Type. Two old
spellings carry over: "priority-polish" is Priority Low and
"priority-high" is Critical. A task that already has a value keeps it.

Dry run by default: it prints what would change. --apply saves the values,
and --remove-tags also takes the converted tags off.
"""

from collections import Counter

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils.text import slugify

from apps.tasks import activity, fields
from apps.tasks.models import Task, TaskActivity, TaskField

ALIASES = {
    ("priority", "polish"): "low",
    ("priority", "high"): "critical",
}


def tag_map(workspace_id):
    """{tag: (TaskField, option id)} for a workspace's choice fields."""
    out = {}
    for task_field in TaskField.objects.filter(workspace_id=workspace_id, kind=TaskField.SELECT):
        prefix = slugify(task_field.name)
        for option in task_field.options:
            out[f"{prefix}-{slugify(option['label'])}"] = (task_field, option["id"])
        for (field_slug, old), new in ALIASES.items():
            if field_slug == prefix:
                match = out.get(f"{prefix}-{new}")
                if match:
                    out[f"{prefix}-{old}"] = match
    return out


class Command(BaseCommand):
    help = "Convert field-like tags (priority-critical, size-m) into custom field values."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", type=int, help="Only this workspace id.")
        parser.add_argument("--apply", action="store_true", help="Save the changes. Without it, a dry run.")
        parser.add_argument("--remove-tags", action="store_true", help="Also remove the tags that were converted.")

    def handle(self, *args, workspace=None, apply=False, remove_tags=False, **options):
        tasks = Task.objects.exclude(tags=[]).select_related("workspace").order_by("workspace_id", "pk")
        if workspace:
            tasks = tasks.filter(workspace_id=workspace)
        maps = {}
        counts = Counter()
        skipped = Counter()
        changed_tasks = 0
        for task in tasks:
            mapping = maps.setdefault(task.workspace_id, tag_map(task.workspace_id))
            values, used = {}, []
            for tag in task.tags or []:
                match = mapping.get(tag.casefold())
                if match is None:
                    continue
                task_field, option_id = match
                if task_field.key in (task.field_values or {}) or task_field in values:
                    # Already set, or a second tag for the same field: leave it.
                    skipped[(task.workspace.name, task_field.name)] += 1
                    continue
                values[task_field] = option_id
                used.append(tag)
                counts[(task.workspace.name, task_field.name, task_field.option(option_id)["label"])] += 1
            if not values:
                continue
            changed_tasks += 1
            if not apply:
                continue
            with transaction.atomic():
                fields.set_fields(task, values, actor=None, source=TaskActivity.SOURCE_SYSTEM)
                if remove_tags:
                    before = activity.snapshot(task)
                    task.tags = [t for t in task.tags if t not in used]
                    task.save(update_fields=["tags", "updated_at"])
                    activity.record_changes(task, before, actor=None, source=TaskActivity.SOURCE_SYSTEM)

        verb = "Set" if apply else "Would set"
        for (workspace_name, field_name, label), n in sorted(counts.items()):
            self.stdout.write(f"{verb} {field_name} = {label} on {n} task(s) in {workspace_name}")
        for (workspace_name, field_name), n in sorted(skipped.items()):
            self.stdout.write(f"Left {n} task(s) in {workspace_name} alone: {field_name} was already set")
        tail = "" if apply else " (dry run: pass --apply to save)"
        removed = " and removed the tags" if apply and remove_tags else ""
        self.stdout.write(self.style.SUCCESS(f"{changed_tasks} task(s){removed}{tail}."))
