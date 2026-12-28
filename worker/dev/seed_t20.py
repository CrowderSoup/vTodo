#!/usr/bin/env python3
"""Extra made-up rows for the My work and Calendar comparisons (check_t20.py).

Run after seed_pages.py, before the export. Adds a second shared workspace, a shared
workspace with one person, tasks for every My work group, more than one page of Later and
of No due date, a crowded calendar day, the two DST days and recurring tasks.
"""
import datetime as dt
import uuid

import django
from psycopg.types.json import Jsonb

django.setup()

from django.db import connection  # noqa: E402

UTC = dt.timezone.utc


def ts(y, mo, d, h=0, mi=0, s=0, us=0):
    return dt.datetime(y, mo, d, h, mi, s, us, tzinfo=UTC)


def date(y, mo, d):
    return dt.date(y, mo, d)


with connection.cursor() as cur:
    for wid, name, kind, owner in [
        (15, "allotment <&> \"Garden\"", "shared", None),
        (16, "Émile's Ünit", "shared", None),
    ]:
        cur.execute(
            "INSERT INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (%s,%s,%s,%s,%s)",
            [wid, name, kind, ts(2024, 1, 2, 4, 0, wid), owner],
        )
        cur.execute(
            "INSERT INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (%s,%s,%s,%s,%s)",
            [wid, f"{name} Board", ts(2024, 1, 2, 4, 0, wid), wid, 1],
        )
    # Garden: owner (viewer here!), member owns it. Unit: only the outsider.
    for mid, wid, uid, role in [(8, 15, 2, "owner"), (9, 15, 1, "viewer"), (10, 16, 4, "member")]:
        cur.execute(
            "INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (%s,%s,%s,%s,%s)",
            [mid, role, ts(2024, 1, 3, 11, 0, mid), uid, wid],
        )
    defs = [("Backlog", "backlog", 0, "", False), ("To Do", "todo", 1, "", False),
            ("Doing", "in_progress", 2, "", False), ("Shipped", "shipped", 3, "#00aa00", True),
            ("Done", "done", 4, "", True)]
    sid = 100
    for wid in (15, 16):
        for name, slug, order, color, is_done in defs:
            cur.execute(
                'INSERT INTO tasks_taskstatus (id,user_id,workspace_id,name,slug,"order",color,is_done) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
                [sid, None, wid, name, slug, order, color, is_done],
            )
            sid += 1
    for pid, wid, name, color, arch in [
        (50, 15, "beds & borders", "sage", False),
        (51, 15, "Ärger", "plum", False),
        (52, 15, "Zinnia", "rose", False),
        (53, 16, "Solo project", "sky", False),
    ]:
        cur.execute(
            "INSERT INTO tasks_project (id,workspace_id,name,color,is_archived,created_by_id,created_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            [pid, wid, name, color, arch, 2, ts(2024, 1, 12, 0, 0, pid - 40)],
        )

    cols = (
        "id,user_id,workspace_id,project_id,title,notes,status,\"order\",due_date,due_time,duration_minutes,"
        "tags,field_values,field_reasons,is_archived,assignee_id,claimed_by_id,claim_expires_at,"
        "recurrence_days,recurrence_from,created_at,updated_at,completed_at,previous_status,ical_uid"
    )
    sql = f"INSERT INTO tasks_task ({cols}) VALUES (" + ",".join(["%s"] * 25) + ")"
    rows = []

    def task(tid, ws, title, **k):
        rows.append([
            tid, k.get("user_id", 1), ws, k.get("project_id"), title, k.get("notes", ""),
            k.get("status", "todo"), k.get("order", tid), k.get("due_date"), k.get("due_time"), None,
            Jsonb(k.get("tags", [])), Jsonb({}), Jsonb({}), k.get("is_archived", False),
            k.get("assignee_id"), None, None, k.get("recurrence_days"),
            k.get("recurrence_from", "completion"), ts(2024, 3, 1, 0, 0, 0, tid), ts(2024, 3, 2, 0, 0, 0, tid),
            k.get("completed_at"), k.get("previous_status", ""),
            str(uuid.uuid5(uuid.NAMESPACE_DNS, f"vtodo-task-{tid}")),
        ])

    # Every My work group for the owner, across workspaces.
    task(400, 10, "Own overdue no time", due_date=date(2026, 10, 1))
    task(401, 10, "Own overdue last year", due_date=date(2025, 12, 31), due_time=dt.time(0, 0))
    task(402, 10, "Own today timed", due_date=date(2026, 11, 1), due_time=dt.time(0, 30))
    task(403, 10, "Own today noon", due_date=date(2026, 11, 1), due_time=dt.time(12, 0))
    task(404, 10, "Halloween <b>\"quoted\"</b> & more than twenty eight characters", due_date=date(2026, 10, 31), due_time=dt.time(23, 0), tags=["a<b", "x\"y"])
    task(405, 10, "Own doing undated", status="in_progress")
    task(406, 10, "Own doing far", status="in_progress", due_date=date(2027, 3, 1))
    task(407, 10, "Own soon edge", due_date=date(2026, 11, 8))
    task(408, 10, "Own beyond edge", due_date=date(2026, 11, 9))
    task(409, 10, "Own done column without completed_at", status="done", due_date=date(2026, 11, 1))
    task(410, 10, "Own completed", status="done", due_date=date(2026, 11, 1), completed_at=ts(2026, 10, 30), previous_status="todo")
    task(411, 10, "Own archived", due_date=date(2026, 11, 1), is_archived=True)
    task(412, 10, "Own recurring by completion", due_date=date(2026, 10, 25), due_time=dt.time(7, 0), recurrence_days=3)
    task(413, 10, "Own recurring by due date", due_date=date(2026, 10, 25), recurrence_days=7, recurrence_from="due_date", tags=["r"])
    task(414, 15, "Garden mine but viewer", assignee_id=1, user_id=2, due_date=date(2026, 11, 1), project_id=50)
    task(415, 15, "Garden someone else", assignee_id=2, user_id=2, due_date=date(2026, 11, 1))
    task(416, 15, "Garden unassigned by member", user_id=2, due_date=date(2026, 11, 3), project_id=51)
    task(417, 15, "Garden custom done column", status="shipped", assignee_id=1, user_id=2, due_date=date(2026, 11, 3))
    task(418, 16, "Unit solo unassigned by another", user_id=1, due_date=date(2026, 11, 2), project_id=53)
    task(419, 14, "Team assigned to outsider", assignee_id=4, due_date=date(2026, 11, 2))
    task(420, 14, "Team blocked and doing", status="in_progress", assignee_id=1)
    task(421, 14, "Team agent due", assignee_id=5, due_date=date(2026, 11, 4), due_time=dt.time(9, 0))
    # More than one page of Later and of No due date for the owner, the member and the outsider.
    for i in range(32):
        task(500 + i, 10, f"Owner later {i:02d}", order=100 - i, due_date=date(2027, 1, 1) if i % 3 == 0 else None)
        task(560 + i, 15, f"Garden later {i:02d}", user_id=2, assignee_id=2, order=i % 5,
             due_date=date(2027, 1, 1) if i % 4 == 0 else None)
    for i in range(27):
        task(600 + i, 16, f"Unit undated {i:02d}", user_id=4, order=i)
    # A crowded day (ties in time and title) and the two clock-change days.
    for i, (tm, title) in enumerate([
        (None, "zeta all day"), (None, "Alpha all day"), (None, "alpha all day"), (dt.time(9, 0), "b nine"),
        (dt.time(9, 0), "a nine"), (dt.time(0, 0), "midnight"), (None, "Éclair all day"), (dt.time(23, 59), "last minute"),
    ]):
        task(700 + i, 10, f"Crowded {title}" if i % 2 else title, due_date=date(2026, 11, 12), due_time=tm)
    task(720, 10, "Spring forward 2:30", due_date=date(2026, 3, 8), due_time=dt.time(2, 30))
    task(721, 10, "Europe spring forward", due_date=date(2026, 3, 29), due_time=dt.time(2, 30))
    task(722, 10, "Fall back 1:30", due_date=date(2026, 11, 1), due_time=dt.time(1, 30))
    task(723, 10, "Leap day", due_date=date(2028, 2, 29))
    task(724, 10, "Leading day of March", due_date=date(2026, 3, 1))
    task(725, 10, "Trailing day of March", due_date=date(2026, 4, 4))
    cur.executemany(sql, rows)

    # A blocker on a My work task and one on a calendar card; two on a Later one.
    for did, blocked, blocker in [(400, 420, 421), (401, 700, 400), (402, 503, 400), (403, 503, 401)]:
        cur.execute(
            "INSERT INTO tasks_taskdependency (id,created_at,blocked_id,blocker_id,created_by_id) VALUES (%s,%s,%s,%s,%s)",
            [did, ts(2024, 3, 3, 0, 0, did % 60), blocked, blocker, 1],
        )
    cur.execute(
        "INSERT INTO attachments_attachment (id,file_id,original_name,content_type,size,created_at,comment_id,task_id,uploaded_by_id,workspace_id,vupload_owner) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        [510, "55555555-5555-4555-8555-555555555555", "seeds.txt", "text/plain", 3, ts(2024, 3, 4), None, 700, 1, 10, "workspace:10"],
    )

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
        max_id = int(cur.fetchone()[0])
        if max_id > 0:
            cur.execute("SELECT setval(%s,%s,true)", [seq, max_id])

print(f"seed t20: {len(rows)} tasks more")
