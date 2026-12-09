from django.db import migrations


def register_vchat_client(apps, schema_editor):
    Application = apps.get_model("oauth2_provider", "Application")
    Application.objects.update_or_create(
        client_id="vchat",
        defaults={
            "name": "vChat",
            "client_type": "public",
            "authorization_grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_secret": "",
            "hash_client_secret": False,
            "redirect_uris": "",
            "skip_authorization": False,
        },
    )


def unregister_vchat_client(apps, schema_editor):
    Application = apps.get_model("oauth2_provider", "Application")
    Application.objects.filter(client_id="vchat").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0001_device_token"),
        ("oauth2_provider", "0022_refreshtoken_token_family_index"),
    ]

    operations = [
        migrations.RunPython(register_vchat_client, unregister_vchat_client),
    ]
