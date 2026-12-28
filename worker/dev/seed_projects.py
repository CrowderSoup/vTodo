#!/usr/bin/env python3
"""Extra made-up rows for check_projects.py, on top of seed_pages.py.

Adds workspaces that can be folded, more members, comment files and sessions that
start in those workspaces. Runs before the export, so Django and the Worker load
exactly the same rows.
"""
import datetime as dt
import hashlib
import json
import os
import uuid
from pathlib import Path

import django
from psycopg.types.json import Jsonb

django.setup()

from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY  # noqa: E402
from django.contrib.sessions.backends.db import SessionStore  # noqa: E402
from django.db import connection  # noqa: E402

from apps.users.models import User  # noqa: E402

WORK = Path(os.environ["CHECK_PAGES_WORK"])
UTC = dt.timezone.utc


def ts(y, mo, d, h=0, mi=0, s=0, us=0):
    return dt.datetime(y, mo, d, h, mi, s, us, tzinfo=UTC)


LONG_NAME = "Long " + "n" * 115  # 120 characters: longer than a project name may be

WORKSPACES = [
    # id, name, [(membership id, user, role)]
    (15, "Solo", [(20, 1, "owner")]),
    (16, "Member's club", [(21, 2, "owner"), (22, 1, "viewer")]),
    (17, LONG_NAME, [(23, 1, "owner")]),
    (18, "chores", [(24, 1, "owner")]),
    (19, "Two owners", [(25, 1, "owner"), (26, 2, "owner"), (27, 3, "viewer")]),
]

with connection.cursor() as cur:
    cur.execute(
        "INSERT INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) "
        "VALUES (6,'!',NULL,false,'newcomer','New Comer','',true,false,%s,'UTC','human',NULL)", [ts(2024, 1, 1)])
    for eid, email, verified, uid in (
        (20, "Newcomer@Example.test", True, 6),
        (21, "unverified@example.test", False, 6),
    ):
        cur.execute("INSERT INTO emailauth_emailidentity (id,email,verified,created_at,user_id) VALUES (%s,%s,%s,%s,%s)",
                    [eid, email, verified, ts(2024, 1, 1), uid])
    cur.execute("INSERT INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (20,'Personal','personal',%s,6)", [ts(2024, 1, 1)])
    cur.execute("INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (28,'owner',%s,6,20)", [ts(2024, 1, 1)])

    status_id = 40
    for wid, name, members in WORKSPACES + [(20, "Personal", [])]:
        if wid != 20:
            cur.execute("INSERT INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (%s,%s,'shared',%s,NULL)",
                        [wid, name, ts(2024, 1, 3)])
        cur.execute("INSERT INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (%s,%s,%s,%s,%s)",
                    [wid, name, ts(2024, 1, 3), wid, members[0][1] if members else 6])
        for mid, uid, role in members:
            cur.execute("INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (%s,%s,%s,%s,%s)",
                        [mid, role, ts(2024, 1, 4), uid, wid])
        for si, (sname, slug, done) in enumerate((("Backlog", "backlog", False), ("To Do", "todo", False),
                                                  ("In Progress", "in_progress", False), ("Done", "done", True))):
            cur.execute('INSERT INTO tasks_taskstatus (id,user_id,workspace_id,name,slug,"order",color,is_done) VALUES (%s,NULL,%s,%s,%s,%s,\'\',%s)',
                        [status_id, wid, sname, slug, si, done])
            status_id += 1

    for fid, name, kind, options in (
        (40, "Priority", "select", [{"id": "s-crit", "label": "Critical", "color": "rose"}, {"id": "s-odd", "label": "Odd", "color": "sky"}]),
        (41, "Only here", "text", []),
    ):
        cur.execute('INSERT INTO tasks_taskfield (id,workspace_id,name,kind,options,ask_reason,"order",created_at) VALUES (%s,15,%s,%s,%s,false,%s,%s)',
                    [fid, name, kind, Jsonb(options), fid - 40, ts(2024, 1, 4)])

    for pid, wid, name, color, archived in (
        (50, 15, "Café & Crème 2", "rose", False),
        (51, 15, "Errands", "teal", False),
        (52, 15, "Under_score -- it's", "sky", True),
        (53, 14, "House", "sky", True),  # restoring it clashes with project 32
        (54, 16, "Club things", "plum", False),
        (55, 15, "日本", "plum", False),  # slugify gives ""
    ):
        cur.execute("INSERT INTO tasks_project (id,workspace_id,name,color,is_archived,created_by_id,created_at) VALUES (%s,%s,%s,%s,%s,1,%s)",
                    [pid, wid, name, color, archived, ts(2024, 1, 5)])

    # Manual order deliberately differs from the id order (T6).
    for tid, project, title, order, tags, extra in (
        (300, 50, "Solo third", 3, ["cafe-creme-2", "x"], {}),
        (301, 51, "Solo first", 1, ["y"], {"field_values": {"f40": "s-crit", "f41": "text"}}),
        (302, None, "Solo second", 2, [], {"assignee_id": 1}),
        (303, 52, "Solo done", 1, [], {"status": "done", "completed_at": ts(2025, 1, 1), "previous_status": "todo"}),
        (304, 55, "Solo archived", 0, ["old"], {"is_archived": True}),
        (305, 51, "Solo claimed", 4, [], {"assignee_id": 5, "claimed_by_id": 5, "claim_expires_at": ts(2030, 1, 1), "field_values": {"f40": "s-odd"}}),
    ):
        row = {
            "id": tid, "user_id": 1, "workspace_id": 15, "project_id": project, "title": title, "notes": "", "status": "todo",
            "order": order, "tags": Jsonb(tags), "field_values": Jsonb(extra.pop("field_values", {})), "field_reasons": Jsonb({}),
            "is_archived": False, "recurrence_from": "completion", "previous_status": "",
            "created_at": ts(2024, 3, 1) + dt.timedelta(minutes=tid), "updated_at": ts(2024, 3, 2),
            "ical_uid": str(uuid.uuid5(uuid.NAMESPACE_DNS, f"vtodo-task-{tid}")), **extra,
        }
        cur.execute("INSERT INTO tasks_task (%s) VALUES (%s)" % (",".join(f'"{c}"' for c in row), ",".join(["%s"] * len(row))), list(row.values()))
    cur.execute("INSERT INTO tasks_taskdependency (id,created_at,blocked_id,blocker_id,created_by_id) VALUES (320,%s,300,301,1)", [ts(2024, 3, 3)])
    for aid, tpk, action, new in ((900, 300, "created", ""), (901, 301, "attached", "solo.txt")):
        cur.execute(
            "INSERT INTO tasks_taskactivity (id,action,field,old_value,new_value,source,created_at,actor_id,task_id,task_pk,user_id,workspace_id) "
            "VALUES (%s,%s,'','',%s,'web',%s,1,%s,%s,1,15)", [aid, action, new, ts(2024, 3, 3), tpk, tpk])
    cur.execute("INSERT INTO tasks_taskcomment (id,body,created_at,task_id,author_id) VALUES (610,'Solo comment',%s,300,1)", [ts(2024, 3, 4)])
    cur.execute("INSERT INTO tasks_taskcomment (id,body,created_at,task_id,author_id) VALUES (611,'',%s,100,1)", [ts(2024, 3, 4)])

    for row in (
        (510, "55555555-5555-4555-8555-555555555555", "solo.txt", "text/plain", 5, None, 301, 1, 15, "workspace:15"),
        (511, "66666666-6666-4666-8666-666666666666", "from-team.txt", "text/plain", 6, 610, 300, 1, 15, "workspace:14"),
        (512, "77777777-7777-4777-8777-777777777777", "note <b>&\"'.pdf", "application/pdf", 2048, 600, 100, 2, 14, "workspace:14"),
        (513, "88888888-8888-4888-8888-888888888888", "shot.webp", "image/webp", 3000000, 611, 100, 1, 14, "workspace:14"),
        (514, "99999999-9999-4999-8999-999999999999", "orphan.csv", "text/csv", 1, None, 100, None, 14, "workspace:14"),
    ):
        cur.execute(
            "INSERT INTO attachments_attachment (id,file_id,original_name,content_type,size,created_at,comment_id,task_id,uploaded_by_id,workspace_id,vupload_owner) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", [*row[:5], ts(2024, 3, 5), *row[5:]])

    cur.execute("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind='r' AND n.nspname='public'")
    for (table,) in cur.fetchall():
        cur.execute("SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name=%s AND column_name='id'", [table])
        if cur.fetchone() is None:
            continue
        cur.execute("SELECT pg_get_serial_sequence(%s,'id')", [table])
        seq = cur.fetchone()[0]
        if not seq:
            continue
        cur.execute(f'SELECT COALESCE(MAX(id),0) FROM "{table}"')
        top = int(cur.fetchone()[0])
        if top > 0:
            cur.execute("SELECT setval(%s,%s,true)", [seq, top])

# Sessions that start somewhere else than the shared fixture's.
meta = json.loads((WORK / "meta.json").read_text())
for role, uid, active, extra in (
    ("owner-solo", 1, 15, {"vtodo_last_view": "board"}),
    ("owner-long", 1, 17, {}),
    ("owner-chores", 1, 18, {}),
    ("owner-personal", 1, 10, {"board_filter": {"10": {"q": "plan", "project": "40"}}}),
    ("owner-club", 1, 16, {}),
    ("owner-two", 1, 19, {}),
    ("member-two", 2, 19, {}),
    ("viewer-two", 3, 19, {}),
    ("agent-solo", 5, 15, {}),
    ("owner-stale", 1, 13, {"vtodo_last_view": "calendar"}),  # not a member: falls back to Personal
    ("owner-unset", 1, None, {}),
):
    store = SessionStore()
    store[SESSION_KEY] = str(uid)
    store[BACKEND_SESSION_KEY] = "django.contrib.auth.backends.ModelBackend"
    store[HASH_SESSION_KEY] = User.objects.get(pk=uid).get_session_auth_hash()
    data = dict(extra)
    if active is not None:
        data["active_workspace_id"] = active
    for k, v in data.items():
        store[k] = v
    store.save()
    token = "port-session-" + role + "-" + "z" * 16
    meta["sessions"][role] = {"django": store.session_key, "port": token}
    meta["worker_sessions"].append({
        "key": hashlib.sha256(token.encode()).hexdigest(),
        "data": json.dumps({"user_id": uid, **data}, ensure_ascii=False, separators=(",", ":")),
        "expires": "2030-01-01T00:00:00.000000Z",
    })
(WORK / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
print(f"extra seed: {len(WORKSPACES)} workspaces, {len(meta['sessions'])} sessions in all")
