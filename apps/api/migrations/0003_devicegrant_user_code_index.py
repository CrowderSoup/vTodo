from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0002_vchat_oauth_application"),
        ("oauth2_provider", "0022_refreshtoken_token_family_index"),
    ]

    operations = [
        migrations.RunSQL(
            sql=(
                "CREATE INDEX IF NOT EXISTS oauth2_provider_devicegrant_user_code_idx "
                "ON oauth2_provider_devicegrant (user_code);"
            ),
            reverse_sql="DROP INDEX IF EXISTS oauth2_provider_devicegrant_user_code_idx;",
        ),
    ]
