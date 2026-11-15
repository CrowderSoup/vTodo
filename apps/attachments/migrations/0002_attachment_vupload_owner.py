from django.db import migrations, models
from django.db.models import Value
from django.db.models.functions import Cast, Concat


def backfill(apps, schema_editor):
    # Until now a file's owner was always its workspace.
    Attachment = apps.get_model("attachments", "Attachment")
    Attachment.objects.update(
        vupload_owner=Concat(Value("workspace:"), Cast("workspace_id", models.CharField()))
    )


class Migration(migrations.Migration):
    dependencies = [
        ("attachments", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="attachment",
            name="vupload_owner",
            field=models.CharField(default="", max_length=64),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
