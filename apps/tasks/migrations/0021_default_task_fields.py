"""Give every existing workspace the default fields: Priority, Size and
Waiting on. New workspaces get them from apps.tasks.fields.provision_fields."""

import secrets

from django.db import migrations

DEFAULTS = (
    ("Priority", "select", [("Critical", "rose"), ("Normal", "sky"), ("Low", "slate")], False),
    ("Size", "select", [("S", "sage"), ("M", "teal"), ("L", "plum")], False),
    ("Waiting on", "person", [], True),
)


def add_defaults(apps, schema_editor):
    Workspace = apps.get_model("workspaces", "Workspace")
    TaskField = apps.get_model("tasks", "TaskField")
    for workspace in Workspace.objects.all():
        if TaskField.objects.filter(workspace=workspace).exists():
            continue
        for order, (name, kind, options, ask_reason) in enumerate(DEFAULTS):
            TaskField.objects.create(
                workspace=workspace,
                name=name,
                kind=kind,
                options=[{"id": secrets.token_hex(4), "label": label, "color": color} for label, color in options],
                ask_reason=ask_reason,
                order=order,
            )


class Migration(migrations.Migration):
    dependencies = [
        ("tasks", "0020_custom_fields"),
        ("workspaces", "0003_remove_workspace_default_status"),
    ]

    operations = [migrations.RunPython(add_defaults, migrations.RunPython.noop)]
