#!/usr/bin/env python3
"""Builds a made-up Django vTodo database (SQLite) with every table filled and odd values.

This is test data only; it never touches production. Run with the vTodo Django environment
available (the project's .venv) and DATABASE_URL pointing at a throwaway SQLite file.
"""
import argparse
import base64
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # vTodo-blood
sys.path.insert(0, str(ROOT))

TS = "2024-02-29 23:59:59.123456"
TS2 = "2020-02-29 00:00:00.000001"


def sha256(s):
    return hashlib.sha256(s.encode()).hexdigest()


def insert(con, table, row):
    info = list(con.execute(f'PRAGMA table_info("{table}")'))
    cols = []
    vals = []
    for cid, name, typ, notnull, dflt, pk in info:
        if name in row:
            cols.append(name)
            vals.append(row[name])
        elif dflt is not None:
            continue
        elif notnull:
            t = (typ or "").lower()
            if "datetime" in t or name in ("created_at", "updated_at", "applied", "expire_date", "expires", "joined_at"):
                val = TS
            elif "date" in t:
                val = "2024-02-29"
            elif "time" in t:
                val = "09:15:00"
            elif "int" in t or "bool" in t:
                val = 0
            elif name in ("filter_config", "field_values", "field_reasons", "settings", "extra_data", "metadata", "options", "resource", "claims"):
                val = "{}" if name in ("field_values", "field_reasons", "filter_config", "extra_data", "metadata", "settings") else "[]"
            else:
                val = ""
            cols.append(name)
            vals.append(val)
    qs = ",".join("?" for _ in cols)
    collist = ",".join(f'"{c}"' for c in cols)
    con.execute(f'INSERT INTO "{table}" ({collist}) VALUES ({qs})', vals)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    args = ap.parse_args()
    db = Path(args.db).resolve()
    if db.exists():
        db.unlink()
    db.parent.mkdir(parents=True, exist_ok=True)
    os.environ["DATABASE_URL"] = f"sqlite:///{db}"
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    os.environ.setdefault("DB_POOL", "False")  # one connection is enough; the pool's threads hold up the exit by 20 s
    os.environ.setdefault("SECRET_KEY", "ci-only-test-key-not-production")
    os.environ.setdefault("INTEGRATIONS_ENCRYPTION_KEY", "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=")
    import django
    django.setup()
    from django.core.management import call_command
    call_command("migrate", verbosity=0, interactive=False)
    from django.db import connection
    connection.close()

    con = sqlite3.connect(str(db))
    con.execute("PRAGMA foreign_keys=OFF")
    U = 9007199254740993  # big human id (2^53 + 1)
    AG = 42
    CT = 9007199254740991
    MIG = 9007199254740992
    PERM = 9007199254740993
    GROUP = 9007199254740994
    WP = 9007199254740995
    WS = 100
    UI = 0x123456789ABCDEF

    insert(con, "django_content_type", {"id": CT, "app_label": "odd_app", "model": "Mödel✨"})
    insert(con, "django_migrations", {"id": MIG, "app": "odd_app", "name": "0001_✨.py", "applied": TS})
    insert(con, "auth_permission", {"id": PERM, "content_type_id": CT, "codename": "perm_✨", "name": ""})
    insert(con, "auth_group", {"id": GROUP, "name": "Group ✨"})
    insert(con, "auth_group_permissions", {"id": 9007199254740996, "group_id": GROUP, "permission_id": PERM})

    insert(con, "users_user", {
        "id": U, "password": "", "last_login": None, "is_superuser": 0,
        "username": "ada_✨", "display_name": "Ada 🚀", "avatar_url": "",
        "is_active": 1, "is_staff": 0, "date_joined": TS, "timezone": "America/Denver", "kind": "human", "parent_id": None,
    })
    insert(con, "users_user", {
        "id": AG, "password": "!unusable", "last_login": TS2, "is_superuser": 0,
        "username": "agent_λ", "display_name": "", "avatar_url": "https://example.test/ä.png",
        "is_active": 1, "is_staff": 0, "date_joined": TS2, "timezone": "Asia/Tokyo", "kind": "agent", "parent_id": U,
    })
    insert(con, "users_user_groups", {"id": 9007199254740997, "user_id": U, "group_id": GROUP})
    insert(con, "users_user_user_permissions", {"id": 9007199254740998, "user_id": U, "permission_id": PERM})

    insert(con, "workspaces_workspace", {"id": WP, "name": "Équipe 🏠", "kind": "personal", "created_at": TS, "owner_id": U})
    insert(con, "workspaces_workspace", {"id": WS, "name": "", "kind": "shared", "created_at": TS2, "owner_id": None})
    insert(con, "workspaces_membership", {"id": 200, "role": "owner", "joined_at": TS, "user_id": U, "workspace_id": WP})
    insert(con, "workspaces_membership", {"id": 9007199254740999, "role": "member", "joined_at": TS2, "user_id": U, "workspace_id": WS})
    insert(con, "workspaces_membership", {"id": 9007199254741000, "role": "viewer", "joined_at": TS, "user_id": AG, "workspace_id": WS})

    insert(con, "emailauth_emailidentity", {"id": 300, "email": "ada@example.com", "verified": 1, "created_at": TS, "user_id": U})
    insert(con, "boards_board", {"id": 400, "name": "Board ✨", "created_at": TS, "workspace_id": WP, "user_id": U})
    insert(con, "boards_board", {"id": 401, "name": "", "created_at": TS2, "workspace_id": WS, "user_id": None})
    insert(con, "boards_savedfilter", {
        "id": 500, "name": "View ✨", "filter_config": json.dumps({"filters": [{"n": 9007199254740993, "f": 1.0, "i": 1, "b": True, "z": None}], "tags": ["✨", ""]}, ensure_ascii=False),
        "created_at": TS, "board_id": 400,
    })

    insert(con, "tasks_taskstatus", {"id": 600, "name": "To Do ✨", "slug": "todo", "order": 0, "color": "#123456", "is_done": 0, "workspace_id": WP, "user_id": U})
    insert(con, "tasks_taskstatus", {"id": 601, "name": "", "slug": "done", "order": 1, "color": "", "is_done": 1, "workspace_id": WS, "user_id": None})
    insert(con, "tasks_taskfield", {
        "id": 700, "name": "Priority ✨", "kind": "select", "options": json.dumps([{"id": "opt1", "label": "High ✨", "color": "#ff0000"}], ensure_ascii=False),
        "ask_reason": 1, "order": 0, "created_at": TS, "workspace_id": WP,
    })
    insert(con, "tasks_project", {"id": 800, "name": "House 🏠", "color": "teal", "is_archived": 0, "created_at": TS, "created_by_id": U, "workspace_id": WP})

    insert(con, "tasks_task", {
        "id": 900, "title": "A task — ✨", "notes": "", "status": "todo", "order": 2,
        "due_date": "2024-02-29", "due_time": "09:15:00.123456", "duration_minutes": 30,
        "tags": json.dumps(["🏠", "1", "1.0"], ensure_ascii=False),
        "field_values": json.dumps({"f700": "opt1", "n": 9007199254740993, "f": 1.0, "i": 1, "b": True, "z": None}, ensure_ascii=False),
        "field_reasons": json.dumps({"f700": "because ✨"}, ensure_ascii=False),
        "ical_uid": "uid-✨-1", "is_archived": 0, "recurrence_days": 7, "recurrence_from": "completion",
        "previous_status": "", "created_at": TS, "updated_at": TS2, "completed_at": None,
        "workspace_id": WP, "user_id": U, "assignee_id": AG, "project_id": 800,
    })
    insert(con, "tasks_task", {
        "id": 9007199254741001, "title": "", "notes": "Notes with Unicode: 日本語 / emoji 🧪", "status": "done", "order": 0,
        "due_date": None, "due_time": None, "duration_minutes": None, "tags": "[]",
        "field_values": "{}", "field_reasons": "{}", "ical_uid": "uid-2", "is_archived": 1,
        "recurrence_days": None, "recurrence_from": "due_date", "previous_status": "todo",
        "created_at": TS2, "updated_at": TS, "completed_at": TS, "workspace_id": WS, "user_id": None, "project_id": None,
    })
    insert(con, "tasks_taskdependency", {"id": 1000, "created_at": TS, "blocked_id": 9007199254741001, "blocker_id": 900, "created_by_id": U})
    insert(con, "tasks_taskcomment", {"id": 1100, "body": "héllo\nworld ✨", "created_at": TS, "task_id": 900, "author_id": U})
    insert(con, "tasks_taskcomment", {"id": 1101, "body": "", "created_at": TS2, "task_id": 900, "author_id": None})
    insert(con, "tasks_taskactivity", {
        "id": 1200, "task_pk": 900, "source": "web", "action": "CREATED", "field": "title",
        "old_value": "", "new_value": "A task — ✨", "created_at": TS, "actor_id": AG, "task_id": 900, "workspace_id": WP, "user_id": U,
    })
    insert(con, "attachments_attachment", {
        "id": 1300, "file_id": "0123456789abcdef0123456789abcdef", "original_name": "résumé ✨.txt",
        "content_type": "text/plain", "size": 9007199254740993, "created_at": TS, "comment_id": None,
        "task_id": 900, "uploaded_by_id": U, "workspace_id": WP, "vupload_owner": "workspace:9007199254740995",
    })
    insert(con, "attachments_pendingdeletion", {
        "id": 1400, "kind": "file", "target": "vtodo/01234567-89ab-cdef-0123-456789abcdef",
        "attempts": 0, "last_error": "", "created_at": TS,
    })
    insert(con, "integrations_externallink", {
        "id": 1500, "provider": "google_calendar", "external_id": "evt_✨",
        "external_url": "https://example.test/événement", "synced_at": None,
        "metadata": json.dumps({"n": 9007199254740993, "f": 1.0, "i": 1, "b": True, "z": None, "title": "Événement"}, ensure_ascii=False),
        "task_id": 900,
    })
    insert(con, "integrations_googlecalendarconnection", {
        "id": 1600, "calendar_id": "cal_✨", "refresh_token_encrypted": "gAAAAABmadeup_ciphertext==",
        "is_active": 1, "created_at": TS, "last_synced_at": None, "last_sync_error": "", "user_id": U,
    })

    insert(con, "account_emailaddress", {"id": 1700, "verified": 1, "primary": 1, "user_id": U, "email": "ada@example.com"})
    insert(con, "account_emailconfirmation", {"id": 1800, "created": TS, "sent": None, "key": "conf-key-✨", "email_address_id": 1700})

    site_id = con.execute("SELECT id FROM django_site ORDER BY id LIMIT 1").fetchone()
    if site_id is None:
        insert(con, "django_site", {"id": 1, "name": "example", "domain": "example.test"})
        site_id = 1
    else:
        site_id = site_id[0]
    insert(con, "django_site", {"id": 9007199254741002, "name": "Site ✨", "domain": "example.test"})
    insert(con, "socialaccount_socialapp", {
        "id": 1900, "provider": "google", "name": "Google ✨", "client_id": "cid-✨", "secret": "sec-✨",
        "key": "", "provider_id": "google", "settings": json.dumps({"scope": ["email", "profile"], "n": 1.0}, ensure_ascii=False),
    })
    insert(con, "socialaccount_socialapp_sites", {"id": 1901, "socialapp_id": 1900, "site_id": site_id})
    insert(con, "socialaccount_socialaccount", {
        "id": 2000, "provider": "google", "uid": "uid_✨", "last_login": TS, "date_joined": TS2, "user_id": U,
        "extra_data": json.dumps({"picture": "https://example.test/ä.png", "n": 1.0, "i": 1, "big": 9007199254740993, "ok": True, "no": None}, ensure_ascii=False),
    })
    insert(con, "socialaccount_socialtoken", {
        "id": 2100, "token": "tok_✨", "token_secret": "sec_✨", "expires_at": None, "account_id": 2000, "app_id": 1900,
    })

    access_token = "access-✨"
    refresh_token = "refresh-✨"
    public_secret_hash = "pbkdf2_sha256$600000$publicsalt$" + base64.b64encode(hashlib.pbkdf2_hmac("sha256", b"public-fixture-secret", b"publicsalt", 600000)).decode()
    insert(con, "oauth2_provider_application", {
        "id": 2200, "redirect_uris": "https://client.example/cb", "client_type": "public",
        "authorization_grant_type": "authorization-code", "client_secret": public_secret_hash, "name": "Client ✨",
        "user_id": None, "skip_authorization": 0, "created": TS, "updated": TS, "algorithm": "",
        "post_logout_redirect_uris": "", "hash_client_secret": 1, "allowed_origins": "https://client.example",
        "registration_source": "dynamic", "cimd_expires_at": None, "client_id": "client-✨",
    })
    insert(con, "oauth2_provider_grant", {
        "id": 2300, "code": "code-✨", "expires": TS, "redirect_uri": "https://client.example/cb",
        "scope": "tasks", "application_id": 2200, "user_id": U, "created": TS, "updated": TS,
        "code_challenge": "challenge✨", "code_challenge_method": "S256", "nonce": "",
        "claims": "{}", "resource": "[]",
    })
    insert(con, "oauth2_provider_accesstoken", {
        "id": 2400, "token": access_token, "expires": TS, "scope": "tasks",
        "application_id": 2200, "user_id": U, "created": TS, "updated": TS,
        "source_refresh_token_id": None, "id_token_id": None, "token_checksum": sha256(access_token),
        "resource": json.dumps(["https://todo.crowder.cloud/mcp"]),
    })
    insert(con, "oauth2_provider_refreshtoken", {
        "id": 2500, "token": refresh_token, "access_token_id": None, "application_id": 2200,
        "user_id": U, "created": TS, "updated": TS, "revoked": None,
        "token_family": "fedcba9876543210fedcba9876543210", "token_checksum": sha256(refresh_token),
        "resource": json.dumps(["https://todo.crowder.cloud/mcp"]),
    })
    # A renewed sign-in, as every real client makes: the new access token names the old refresh token,
    # which comes in a later table, and the new refresh token names the new access token.
    insert(con, "oauth2_provider_accesstoken", {
        "id": 2401, "token": access_token + "-renewed", "expires": TS, "scope": "tasks",
        "application_id": 2200, "user_id": U, "created": TS, "updated": TS,
        "source_refresh_token_id": 2500, "id_token_id": None, "token_checksum": sha256(access_token + "-renewed"),
        "resource": json.dumps(["https://todo.crowder.cloud/mcp"]),
    })
    insert(con, "oauth2_provider_refreshtoken", {
        "id": 2501, "token": refresh_token + "-renewed", "access_token_id": 2401, "application_id": 2200,
        "user_id": U, "created": TS, "updated": TS, "revoked": None,
        "token_family": "fedcba9876543210fedcba9876543210", "token_checksum": sha256(refresh_token + "-renewed"),
        "resource": json.dumps(["https://todo.crowder.cloud/mcp"]),
    })
    insert(con, "oauth2_provider_devicegrant", {
        "id": 2600, "device_code": "dev-✨", "user_code": "USER✨", "interval": 5,
        "expires": TS, "status": "pending", "client_id": "vchat", "last_checked": TS,
        "user_id": None, "scope": "tasks",
    })
    insert(con, "oauth2_provider_idtoken", {
        "id": 2700, "jti": "00112233445566778899aabbccddeeff", "expires": TS, "scope": "tasks",
        "created": TS, "updated": TS, "application_id": 2200, "user_id": U,
    })

    insert(con, "django_session", {
        "session_key": "sess-✨-123", "session_data": "eyJtZXNzYWdlcyI6IiJ9:madeup", "expire_date": TS,
    })
    insert(con, "authtoken_token", {"key": "t" * 40, "created": TS, "user_id": U})
    device_raw = "vtd_madeup_✨"
    insert(con, "api_devicetoken", {
        "id": 2800, "name": "Phone 📱", "key_hash": sha256(device_raw), "created_at": TS,
        "last_used_at": None, "user_id": U,
    })
    insert(con, "waitlist_waitlistentry", {"id": 7, "email": "wait@example.com", "joined_at": TS})
    insert(con, "waitlist_waitlistentry", {"id": 9007199254740995, "email": "waiter+✨@example.com", "joined_at": TS2})
    # Delete the newest row so the max id is below the Postgres/SQLite sequence value.
    insert(con, "waitlist_waitlistentry", {"id": 9007199254740999, "email": "deleted-newest@example.com", "joined_at": TS2})
    con.execute("DELETE FROM waitlist_waitlistentry WHERE id = 9007199254740999")
    insert(con, "siteadmin_sitesettings", {"id": 1, "signup_mode": "open"})
    insert(con, "siteadmin_siteinvite", {
        "id": 3000, "email": "invite+✨@example.com", "created_at": TS, "expires_at": TS2,
        "accepted_at": None, "invited_by_id": U,
    })
    con.commit()

    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    empty = []
    counts = {}
    for t in tables:
        n = con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
        counts[t] = n
        if n == 0:
            empty.append(t)
    if empty:
        print("EMPTY TABLES: " + ", ".join(empty), file=sys.stderr)
        sys.exit(1)
    print(f"fixture: {len(tables)} tables filled ({sum(counts.values())} rows) -> {db}")


if __name__ == "__main__":
    main()
