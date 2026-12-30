#!/usr/bin/env python3
"""Seeds the check_pages.ini fixture into the throwaway Django Postgres database.

Made-up data only. Writes meta.json into CHECK_PAGES_WORK for check_pages.py.
"""
import datetime as dt
import hashlib
import json
import os
import secrets
import uuid
from pathlib import Path

import django
from psycopg.types.json import Jsonb

django.setup()

from django.contrib.auth import HASH_SESSION_KEY, SESSION_KEY, BACKEND_SESSION_KEY  # noqa: E402
from django.contrib.sessions.backends.db import SessionStore  # noqa: E402
from django.contrib.messages import Message  # noqa: E402
from django.contrib.messages.storage.cookie import MessageEncoder  # noqa: E402
from django.db import connection  # noqa: E402
from apps.users.models import User  # noqa: E402

WORK = Path(os.environ["CHECK_PAGES_WORK"])
UTC = dt.timezone.utc
NOW = dt.datetime(2026, 11, 1, 7, 45, 0, tzinfo=UTC)  # near Denver midnight, 15 min before DST ends


def ts(y, mo, d, h=0, mi=0, s=0, us=0):
    return dt.datetime(y, mo, d, h, mi, s, us, tzinfo=UTC)


def date(y, mo, d):
    return dt.date(y, mo, d)


def time(h, mi=0, s=0, us=0):
    return dt.time(h, mi, s, us)


users = {
    "owner": (1, "owner", "Aaron O'Crowder 🚀", "America/Denver", "human", None, "owner@example.test"),
    "member": (2, "member", "Māra Éclair 🧪", "Europe/Berlin", "human", None, "member@example.test"),
    "viewer": (3, "viewer", "Zoë 🪷", "Asia/Tokyo", "human", None, "viewer@example.test"),
    "outsider": (4, "outsider", "Sam Stranger", "Pacific/Honolulu", "human", None, "outsider@example.test"),
    "agent": (5, "owner-agent", "Aaron's Helper", "America/Denver", "agent", 1, "owner-agent@example.test"),
    "vhub_agent": (8, "agent-vhub", "vHub", "America/Denver", "agent", 1, None),
    "webstead_agent": (9, "agent-webstead", "Webstead", "America/Denver", "agent", 1, None),
    "books_agent": (10, "agent-books", "📚 Book List", "America/Denver", "agent", 1, None),
    "health_agent": (11, "agent-health", "Health", "America/Denver", "agent", 1, None),
    "eclair_agent": (12, "agent-eclair", "Éclair", "America/Denver", "agent", 1, None),
    "eagle_agent": (13, "agent-eagle", "Eagle", "America/Denver", "agent", 1, None),
    "asa_a_agent": (14, "agent-asa-acute", "Ása", "America/Denver", "agent", 1, None),
    "asa_g_agent": (15, "agent-asa-grave", "Àsa", "America/Denver", "agent", 1, None),
}

with connection.cursor() as cur:
    for name, (uid, username, display, tz, kind, parent, email) in users.items():
        cur.execute(
            'INSERT INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) '
            'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
            [uid, "!", None, False, username, display, "", True, False, ts(2024, 1, 1, 0, 0, 0, 123456), tz, kind, parent],
        )
        if kind == "human":
            cur.execute(
                "INSERT INTO emailauth_emailidentity (id,email,verified,created_at,user_id) VALUES (%s,%s,%s,%s,%s)",
                [uid, email, True, ts(2024, 1, 1, 0, 0, 1, 123456), uid],
            )

    # Workspaces, boards, memberships
    ws_rows = [
        (10, "ZMARKOWNER9137 Personal", "personal", 1, ts(2024, 1, 1, 0, 0, 2)),
        (11, "Member Personal", "personal", 2, ts(2024, 1, 1, 0, 0, 3)),
        (12, "ZMARKVIEWER5512 Personal", "personal", 3, ts(2024, 1, 1, 0, 0, 4)),
        (13, "Outsider Personal", "personal", 4, ts(2024, 1, 1, 0, 0, 5)),
        (14, "Team", "shared", None, ts(2024, 1, 2, 3, 4, 5, 654321)),
        (17, "vHub", "shared", None, ts(2024, 1, 10)),
        (18, "Webstead", "shared", None, ts(2024, 1, 11)),
        (19, "📚 Book List", "shared", None, ts(2024, 1, 12)),
        (20, "Health", "shared", None, ts(2024, 1, 13)),
        (21, "Éclair", "shared", None, ts(2024, 1, 14)),
        (22, "Eagle", "shared", None, ts(2024, 1, 15)),
        (23, "Ása", "shared", None, ts(2024, 1, 16)),
        (24, "Àsa", "shared", None, ts(2024, 1, 17)),
    ]
    for wid, name, kind, owner, created in ws_rows:
        cur.execute(
            "INSERT INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (%s,%s,%s,%s,%s)",
            [wid, name, kind, created, owner],
        )
        cur.execute(
            "INSERT INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (%s,%s,%s,%s,%s)",
            [wid, f"{name} Board", created, wid, owner or 1],
        )
    memberships = [
        (1, 10, 1, "owner", ts(2024, 1, 3, 10, 20, 30, 123456)),
        (2, 11, 2, "owner", ts(2024, 1, 3, 10, 20, 31, 123456)),
        (3, 12, 3, "owner", ts(2024, 1, 3, 10, 20, 32, 123456)),
        (4, 13, 4, "owner", ts(2024, 1, 3, 10, 20, 33, 123456)),
        (5, 14, 1, "owner", ts(2024, 1, 3, 10, 20, 34, 123456)),
        (6, 14, 2, "member", ts(2024, 1, 3, 10, 20, 35, 123456)),
        (7, 14, 3, "viewer", ts(2024, 1, 3, 10, 20, 36, 123456)),
        (10, 17, 1, "owner", ts(2024, 1, 3, 10, 20, 37, 123456)),
        (11, 17, 2, "member", ts(2024, 1, 3, 10, 20, 38, 123456)),
        (12, 18, 1, "owner", ts(2024, 1, 3, 10, 20, 39, 123456)),
        (13, 18, 2, "member", ts(2024, 1, 3, 10, 20, 40, 123456)),
        (14, 19, 1, "owner", ts(2024, 1, 3, 10, 20, 41, 123456)),
        (15, 19, 2, "member", ts(2024, 1, 3, 10, 20, 42, 123456)),
        (16, 20, 1, "owner", ts(2024, 1, 3, 10, 20, 43, 123456)),
        (17, 20, 2, "member", ts(2024, 1, 3, 10, 20, 44, 123456)),
        (18, 21, 1, "owner", ts(2024, 1, 3, 10, 20, 45, 123456)),
        (19, 21, 2, "member", ts(2024, 1, 3, 10, 20, 46, 123456)),
        (20, 22, 1, "owner", ts(2024, 1, 3, 10, 20, 47, 123456)),
        (21, 22, 2, "member", ts(2024, 1, 3, 10, 20, 48, 123456)),
        (22, 23, 1, "owner", ts(2024, 1, 3, 10, 20, 49, 123456)),
        (23, 23, 2, "member", ts(2024, 1, 3, 10, 20, 50, 123456)),
        (24, 24, 1, "owner", ts(2024, 1, 3, 10, 20, 51, 123456)),
        (25, 24, 2, "member", ts(2024, 1, 3, 10, 20, 52, 123456)),
    ]
    for mid, wid, uid, role, joined in memberships:
        cur.execute(
            "INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (%s,%s,%s,%s,%s)",
            [mid, role, joined, uid, wid],
        )

    # Statuses: four per workspace. Team ids 17-20.
    status_defs = [
        ("Backlog", "backlog", 0, "", False), ("To Do", "todo", 1, "", False),
        ("In Progress", "in_progress", 2, "#123456", False), ("Done", "done", 3, "#00aa00", True),
    ]
    all_ws_ids = [10, 11, 12, 13, 14, 17, 18, 19, 20, 21, 22, 23, 24]
    for wi, wid in enumerate(all_ws_ids):
        base = wi * 4 + 1
        for si, (name, slug, order, color, is_done) in enumerate(status_defs):
            cur.execute(
                'INSERT INTO tasks_taskstatus (id,user_id,workspace_id,name,slug,"order",color,is_done) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
                [base + si, 1 if wid == 10 else (2 if wid == 11 else (3 if wid == 12 else (4 if wid == 13 else None))), wid, name, slug, order, color, is_done],
            )

    # Custom fields (Team + owner personal)
    fields = [
        (10, 14, "Priority", "select", [
            {"id": "opt-critical", "label": "Critical", "color": "rose"},
            {"id": "opt-normal", "label": "Normal", "color": "sky"},
            {"id": "opt-low", "label": "Low", "color": "slate"},
        ], False, 0),
        (11, 14, "Size", "select", [
            {"id": "opt-s", "label": "S", "color": "sage"},
            {"id": "opt-m", "label": "M", "color": "teal"},
            {"id": "opt-l", "label": "L", "color": "plum"},
        ], False, 1),
        (12, 14, "Waiting on", "person", [], True, 2),
        (13, 14, "Score", "number", [], False, 3),
        (14, 14, "Flag", "checkbox", [], False, 4),
        (15, 14, "When", "date", [], False, 5),
        (16, 14, "Notes", "text", [], False, 6),
        (17, 14, "Picks", "select", [
            {"id": "opt-vhub", "label": "vHub", "color": "rose"},
            {"id": "opt-webstead", "label": "Webstead", "color": "sky"},
            {"id": "opt-books", "label": "📚 Book List", "color": "sage"},
            {"id": "opt-health", "label": "Health", "color": "teal"},
            {"id": "opt-eclair", "label": "Éclair", "color": "plum"},
            {"id": "opt-eagle", "label": "Eagle", "color": "copper"},
            {"id": "opt-asa-a", "label": "Ása", "color": "marigold"},
            {"id": "opt-asa-g", "label": "Àsa", "color": "slate"},
        ], False, 7),
        (20, 10, "Priority", "select", [
            {"id": "p-high", "label": "High", "color": "rose"},
            {"id": "p-low", "label": "Low", "color": "slate"},
        ], False, 0),
        (21, 10, "Waiting on", "person", [], True, 1),
        (22, 10, "Picks", "select", [
            {"id": "opt-vhub", "label": "vHub", "color": "rose"},
            {"id": "opt-webstead", "label": "Webstead", "color": "sky"},
            {"id": "opt-books", "label": "📚 Book List", "color": "sage"},
            {"id": "opt-health", "label": "Health", "color": "teal"},
            {"id": "opt-eclair", "label": "Éclair", "color": "plum"},
            {"id": "opt-eagle", "label": "Eagle", "color": "copper"},
            {"id": "opt-asa-a", "label": "Ása", "color": "marigold"},
            {"id": "opt-asa-g", "label": "Àsa", "color": "slate"},
        ], False, 2),
    ]
    for fid, wid, name, kind, opts, ask, order in fields:
        cur.execute(
            'INSERT INTO tasks_taskfield (id,workspace_id,name,kind,options,ask_reason,"order",created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
            [fid, wid, name, kind, Jsonb(opts), ask, order, ts(2024, 1, 4, 0, 0, 0, 222222)],
        )

    projects = [
        (30, 14, "Chores", "marigold", False, 1, ts(2024, 1, 5, 1, 2, 3, 456789)),
        (31, 14, "Old Project", "slate", True, 1, ts(2024, 1, 6)),
        (32, 14, "House", "teal", False, 1, ts(2024, 1, 7)),
        (33, 14, "ZMARKTEAMPROJ4421", "rose", False, 1, ts(2024, 1, 8)),
        (40, 10, "Mine", "teal", False, 1, ts(2024, 1, 9)),
        (42, 11, "Member Stuff", "rose", False, 2, ts(2024, 1, 10)),
        (43, 12, "Viewer Things", "plum", False, 3, ts(2024, 1, 11)),
        (44, 13, "Outsider Things", "sky", False, 4, ts(2024, 1, 12)),
        (45, 14, "vHub", "teal", False, 1, ts(2024, 1, 20)),
        (46, 14, "Webstead", "rose", False, 1, ts(2024, 1, 21)),
        (47, 14, "📚 Book List", "marigold", False, 1, ts(2024, 1, 22)),
        (48, 14, "Health", "sage", False, 1, ts(2024, 1, 23)),
        (49, 14, "Éclair", "plum", False, 1, ts(2024, 1, 24)),
        (50, 14, "Eagle", "sky", False, 1, ts(2024, 1, 25)),
        (51, 14, "Ása", "copper", False, 1, ts(2024, 1, 26)),
        (52, 14, "Àsa", "slate", False, 1, ts(2024, 1, 27)),
        (55, 14, "vHub Archive", "teal", True, 1, ts(2024, 1, 30)),
        (56, 14, "Webstead Archive", "rose", True, 1, ts(2024, 1, 31)),
        (57, 14, "📚 Book List Archive", "marigold", True, 1, ts(2024, 2, 1)),
        (58, 14, "Health Archive", "sage", True, 1, ts(2024, 2, 2)),
        (59, 14, "Éclair Archive", "plum", True, 1, ts(2024, 2, 3)),
        (60, 14, "Eagle Archive", "sky", True, 1, ts(2024, 2, 4)),
        (61, 14, "Ása Archive", "copper", True, 1, ts(2024, 2, 5)),
        (62, 14, "Àsa Archive", "slate", True, 1, ts(2024, 2, 6)),
        (65, 10, "vHub", "teal", False, 1, ts(2024, 2, 10)),
        (66, 10, "Webstead", "rose", False, 1, ts(2024, 2, 11)),
        (67, 10, "📚 Book List", "marigold", False, 1, ts(2024, 2, 12)),
        (68, 10, "Health", "sage", False, 1, ts(2024, 2, 13)),
        (69, 10, "Éclair", "plum", False, 1, ts(2024, 2, 14)),
        (70, 10, "Eagle", "sky", False, 1, ts(2024, 2, 15)),
        (71, 10, "Ása", "copper", False, 1, ts(2024, 2, 16)),
        (72, 10, "Àsa", "slate", False, 1, ts(2024, 2, 17)),
    ]
    for pid, wid, name, color, arch, by, created in projects:
        cur.execute(
            "INSERT INTO tasks_project (id,workspace_id,name,color,is_archived,created_by_id,created_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            [pid, wid, name, color, arch, by, created],
        )

    # Saved filters: Everything (matches default), Urgent (matches member's filter)
    member_filter = {
        "tags": ["home", "urgent"], "exclude_tags": ["old"], "due": ["overdue", "this_week"], "q": "",
        "show_done": True, "sort": "due", "sort_dir": "desc", "group": "none", "collapsed_groups": [],
        "project": "", "fields": {"f10": ["opt-critical", "opt-normal"]}, "hidden_props": ["id"],
        "columns": "field:10", "hidden_lanes": ["field:10:opt-low"],
    }
    viewer_filter = {
        "tags": [], "exclude_tags": [], "due": [], "q": "", "show_done": False,
        "sort": "title", "sort_dir": "desc", "group": "status", "collapsed_groups": ["status:19"],
        "project": "", "fields": {}, "hidden_props": ["tags", "fields"], "columns": "status", "hidden_lanes": [],
    }
    agent_filter = {
        "tags": [], "exclude_tags": [], "due": [], "q": "old", "show_done": True,
        "sort": "updated", "sort_dir": "desc", "group": "assignee", "collapsed_groups": [],
        "project": "31", "fields": {}, "hidden_props": [], "columns": "status", "hidden_lanes": [],
    }
    owner_filter = {"columns": "status"}
    outsider_filter = {}
    filters = [
        (30, 14, "Everything", {}, ts(2024, 2, 1)),
        (31, 14, "Urgent", member_filter, ts(2024, 2, 2)),
        (32, 10, "ZMARKSAVED6633 Personal view", {"tags": ["personal"]}, ts(2024, 2, 3)),
        (60, 14, "vHub", {}, ts(2024, 2, 10)),
        (61, 14, "Webstead", {}, ts(2024, 2, 11)),
        (62, 14, "📚 Book List", {}, ts(2024, 2, 12)),
        (63, 14, "Health", {}, ts(2024, 2, 13)),
        (64, 14, "Éclair", {}, ts(2024, 2, 14)),
        (65, 14, "Eagle", {}, ts(2024, 2, 15)),
        (66, 14, "Ása", {}, ts(2024, 2, 16)),
        (67, 14, "Àsa", {}, ts(2024, 2, 17)),
        (70, 10, "vHub", {}, ts(2024, 2, 20)),
        (71, 10, "Webstead", {}, ts(2024, 2, 21)),
        (72, 10, "📚 Book List", {}, ts(2024, 2, 22)),
        (73, 10, "Health", {}, ts(2024, 2, 23)),
        (74, 10, "Éclair", {}, ts(2024, 2, 24)),
        (75, 10, "Eagle", {}, ts(2024, 2, 25)),
        (76, 10, "Ása", {}, ts(2024, 2, 26)),
        (77, 10, "Àsa", {}, ts(2024, 2, 27)),
    ]
    for sid, bid, name, cfg, created in filters:
        cur.execute(
            "INSERT INTO boards_savedfilter (id,board_id,name,filter_config,created_at) VALUES (%s,%s,%s,%s,%s)",
            [sid, bid, name, Jsonb(cfg), created],
        )

    task_cols = (
        "id,user_id,workspace_id,project_id,title,notes,status,\"order\",due_date,due_time,duration_minutes,"
        "tags,field_values,field_reasons,is_archived,assignee_id,claimed_by_id,claim_expires_at,"
        "recurrence_days,recurrence_from,created_at,updated_at,completed_at,previous_status,ical_uid"
    )
    task_sql = f"INSERT INTO tasks_task ({task_cols}) VALUES (" + ",".join(["%s"] * 25) + ")"

    def task_row(**k):
        return [
            k["id"], k.get("user_id", 1), k["workspace_id"], k.get("project_id"),
            k["title"], k.get("notes", ""), k.get("status", "todo"), k.get("order", 0),
            k.get("due_date"), k.get("due_time"), k.get("duration_minutes"),
            Jsonb(k.get("tags", [])), Jsonb(k.get("field_values", {})), Jsonb(k.get("field_reasons", {})),
            k.get("is_archived", False), k.get("assignee_id"), k.get("claimed_by_id"),
            k.get("claim_expires_at"), k.get("recurrence_days"), k.get("recurrence_from", "completion"),
            k.get("created_at", ts(2024, 2, 1)), k.get("updated_at", ts(2024, 2, 2)),
            k.get("completed_at"), k.get("previous_status", ""),
            k.get("ical_uid") or str(uuid.uuid5(uuid.NAMESPACE_DNS, f"vtodo-task-{k['id']}")),
        ]

    rows = [
        task_row(id=100, workspace_id=14, project_id=30, title="Plan the week", notes="line1\nline2 plan", status="todo", order=0,
                 due_date=date(2026, 11, 2), due_time=time(9, 15, 30, 123456), duration_minutes=45,
                 tags=["home", "urgent"], field_values={"f10": "opt-critical", "f11": "opt-m", "f12": 2, "f13": 3.5, "f14": True, "f15": "2026-12-01", "f16": "hello"},
                 field_reasons={"f12": "waiting for the draft"}, assignee_id=2,
                 created_at=ts(2024, 2, 29, 23, 59, 59, 123456), updated_at=ts(2025, 1, 1, 12, 34, 56, 654321)),
        task_row(id=101, workspace_id=14, project_id=30, title="Done already", status="done", order=1,
                 duration_minutes=30, assignee_id=1, completed_at=ts(2025, 3, 1, 10, 5, 7, 123456), previous_status="todo",
                 created_at=ts(2024, 3, 1, 0, 0, 0, 1), updated_at=ts(2025, 3, 1, 10, 5, 7, 123456)),
        task_row(id=102, workspace_id=14, project_id=30, title="Held task", notes="claimed", status="in_progress", order=2,
                 due_date=date(2026, 11, 1), tags=["held"], assignee_id=2, claimed_by_id=1, claim_expires_at=ts(2030, 1, 1, 0, 0, 0, 123456),
                 field_values={"f10": "opt-normal"}, created_at=ts(2024, 4, 1), updated_at=ts(2024, 4, 2)),
        task_row(id=103, workspace_id=14, project_id=None, title="Lapsed claim task", status="todo", order=3,
                 assignee_id=1, claimed_by_id=1, claim_expires_at=ts(2020, 1, 1, 0, 0, 0, 654321),
                 created_at=ts(2024, 5, 1), updated_at=ts(2024, 5, 2)),
        task_row(id=104, workspace_id=14, project_id=31, title="Old project task", status="todo", order=4,
                 due_date=date(2026, 10, 31), tags=["old"], assignee_id=1, created_at=ts(2024, 5, 2), updated_at=ts(2024, 5, 3)),
        task_row(id=105, workspace_id=14, project_id=31, title="ZMARKARCHIVED7788 archived task", status="done", order=5,
                 tags=["old"], is_archived=True, completed_at=ts(2025, 5, 5), previous_status="todo",
                 created_at=ts(2024, 6, 1), updated_at=ts(2025, 5, 5)),
        task_row(id=106, workspace_id=14, project_id=32, title="Recurring weekly", status="todo", order=6,
                 due_date=date(2026, 11, 5), due_time=time(8, 0), tags=["repeat"], recurrence_days=7, recurrence_from="due_date",
                 assignee_id=1, field_values={"f10": "opt-low", "f12": 2}, field_reasons={"f12": "weekly"},
                 created_at=ts(2024, 7, 1), updated_at=ts(2024, 7, 2)),
        task_row(id=107, workspace_id=14, project_id=None, title="Agent task", status="backlog", order=7,
                 assignee_id=5, created_at=ts(2024, 8, 1), updated_at=ts(2024, 8, 2)),
        task_row(id=108, workspace_id=14, project_id=32, title="Recurring completion", status="backlog", order=8,
                 recurrence_days=2, recurrence_from="completion", assignee_id=1,
                 created_at=ts(2024, 9, 1), updated_at=ts(2024, 9, 2)),
        task_row(id=109, workspace_id=14, project_id=None, title="Blocked task 🚧", status="todo", order=9,
                 due_date=date(2026, 11, 1), due_time=time(23, 59, 59), tags=["home"], assignee_id=2, field_values={"f14": True},
                 created_at=ts(2024, 9, 10), updated_at=ts(2024, 9, 11)),
        task_row(id=110, workspace_id=14, project_id=33,
                 title="ZMARKTEAM4421 Launch 🚀 long title with accents éàü and emoji 🎉🚀🧪 very long so it wraps around the card in the board and row in the list to test layout",
                 status="in_progress", order=10, due_date=date(2026, 11, 3), due_time=time(13, 5), duration_minutes=20,
                 tags=["home", "urgent", "zed"], assignee_id=2,
                 field_values={"f10": "opt-critical", "f11": "opt-l", "f12": 3, "f14": True, "f16": "naïve café"},
                 field_reasons={"f12": "ZMARKTEAM4421 waiting"}, created_at=ts(2024, 10, 1), updated_at=ts(2024, 10, 2)),
        task_row(id=111, workspace_id=14, project_id=33, title="Search plan target", notes="notes contain plan and ZMARKNOTES8899",
                 status="todo", order=11, due_date=date(2026, 11, 1), duration_minutes=15, tags=["home", "urgent"],
                 assignee_id=1, field_values={"f10": "opt-normal"}, created_at=ts(2024, 10, 3), updated_at=ts(2024, 10, 4)),
        task_row(id=112, workspace_id=14, project_id=30, title="Overdue task", status="todo", order=12,
                 due_date=date(2026, 10, 30), tags=["old", "urgent"], assignee_id=2, created_at=ts(2024, 10, 5), updated_at=ts(2024, 10, 6)),
        task_row(id=113, workspace_id=14, project_id=None, title="This week task", status="backlog", order=13,
                 due_date=date(2026, 11, 7), tags=["home"], created_at=ts(2024, 10, 7), updated_at=ts(2024, 10, 8)),
        task_row(id=114, workspace_id=14, project_id=32, title="Later task", status="todo", order=14,
                 due_date=date(2026, 12, 15), tags=["home", "urgent"], assignee_id=1, created_at=ts(2024, 10, 9), updated_at=ts(2024, 10, 10)),
        task_row(id=115, workspace_id=14, project_id=30, title="No due done", status="done", order=15,
                 completed_at=ts(2026, 10, 31, 20, 0), previous_status="in_progress", tags=["home"],
                 created_at=ts(2024, 10, 11), updated_at=ts(2026, 10, 31, 20, 0)),
        task_row(id=116, workspace_id=14, project_id=30, title="Café ☕ résumé", status="todo", order=16,
                 due_date=date(2026, 11, 2), due_time=time(12, 0), tags=["home", "urgent"], assignee_id=2,
                 field_values={"f16": "naïve café"}, created_at=ts(2024, 10, 13), updated_at=ts(2024, 10, 14)),
        task_row(id=117, workspace_id=14, project_id=None, title="Emoji 🧵 task 👩‍👩‍👧‍👦", status="in_progress", order=17,
                 due_date=date(2026, 11, 8), due_time=time(0, 0), tags=["urgent"], assignee_id=1,
                 created_at=ts(2024, 10, 15), updated_at=ts(2024, 10, 16)),
        task_row(id=118, workspace_id=14, project_id=None, title="Excluded old tag task", status="todo", order=18,
                 tags=["old"], due_date=date(2026, 11, 1), field_values={"f10": "opt-low"}, created_at=ts(2024, 10, 17), updated_at=ts(2024, 10, 18)),
    ]
    # Personal workspace tasks (markers)
    rows += [
        task_row(id=200, user_id=1, workspace_id=10, project_id=40, title="ZMARKOWNER9137 Personal plan", status="todo", order=0, tags=["personal"], created_at=ts(2024, 11, 1), updated_at=ts(2024, 11, 2)),
        task_row(id=201, user_id=1, workspace_id=10, project_id=None, title="Personal done", status="done", order=1, completed_at=ts(2024, 11, 3), previous_status="todo", created_at=ts(2024, 11, 2), updated_at=ts(2024, 11, 3)),
        task_row(id=202, user_id=1, workspace_id=10, project_id=40, title="Owner inbox errand", status="backlog", order=2, created_at=ts(2024, 11, 3), updated_at=ts(2024, 11, 4)),
        task_row(id=203, user_id=2, workspace_id=11, project_id=42, title="Member personal", status="todo", order=0, created_at=ts(2024, 11, 4), updated_at=ts(2024, 11, 5)),
        task_row(id=204, user_id=3, workspace_id=12, project_id=43, title="ZMARKVIEWER5512 Viewer task", status="todo", order=0, created_at=ts(2024, 11, 5), updated_at=ts(2024, 11, 6)),
        task_row(id=205, user_id=3, workspace_id=12, project_id=None, title="Viewer second", status="done", order=1, completed_at=ts(2024, 11, 7), previous_status="todo", created_at=ts(2024, 11, 6), updated_at=ts(2024, 11, 7)),
        task_row(id=206, user_id=4, workspace_id=13, project_id=44, title="Outsider task", status="todo", order=0, created_at=ts(2024, 11, 7), updated_at=ts(2024, 11, 8)),
        task_row(id=207, user_id=4, workspace_id=13, project_id=None, title="Outsider backlog", status="backlog", order=1, created_at=ts(2024, 11, 8), updated_at=ts(2024, 11, 9)),
        task_row(id=300, user_id=1, workspace_id=17, project_id=None, title="Later in vHub", status="todo", order=0, assignee_id=1, created_at=ts(2024, 12, 1), updated_at=ts(2024, 12, 2)),
        task_row(id=301, user_id=1, workspace_id=18, project_id=None, title="Later in Webstead", status="todo", order=0, assignee_id=1, created_at=ts(2024, 12, 3), updated_at=ts(2024, 12, 4)),
        task_row(id=302, user_id=1, workspace_id=19, project_id=None, title="Later in 📚 Book List", status="todo", order=0, assignee_id=1, created_at=ts(2024, 12, 5), updated_at=ts(2024, 12, 6)),
        task_row(id=303, user_id=1, workspace_id=20, project_id=None, title="Later in Health", status="todo", order=0, assignee_id=1, created_at=ts(2024, 12, 7), updated_at=ts(2024, 12, 8)),
        task_row(id=304, user_id=1, workspace_id=21, project_id=None, title="Later in Éclair", status="todo", order=0, assignee_id=1, created_at=ts(2024, 12, 9), updated_at=ts(2024, 12, 10)),
        task_row(id=305, user_id=1, workspace_id=22, project_id=None, title="Later in Eagle", status="todo", order=0, assignee_id=1, created_at=ts(2024, 12, 11), updated_at=ts(2024, 12, 12)),
        task_row(id=306, user_id=1, workspace_id=23, project_id=None, title="Later in Ása", status="todo", order=0, assignee_id=1, created_at=ts(2024, 12, 13), updated_at=ts(2024, 12, 14)),
        task_row(id=307, user_id=1, workspace_id=24, project_id=None, title="Later in Àsa", status="todo", order=0, assignee_id=1, created_at=ts(2024, 12, 15), updated_at=ts(2024, 12, 16)),
    ]

    # Team tasks in total: the 19 specific ones above plus generated ids 1000...;
    # PAGES_TASKS sets the count (default 2000, benchmark uses 20000).
    # Keep a deterministic mix of statuses, projects, tags, due dates, times, fields and assignees.
    total_team = int(os.environ.get("PAGES_TASKS", "2000"))
    titles_words = ["Review", "Prepare", "Water", "Email", "Clean", "Fix", "Plan", "Write", "Call", "Book"]
    for i in range(max(0, total_team - 19)):
        tid = 1000 + i
        k = i % 4
        status = ["backlog", "todo", "in_progress", "done"][k]
        done = status == "done"
        proj_choices = [None, 30, 32, 33]
        project = proj_choices[i % 4]
        tag_choices = [
            ["home"], ["urgent"], ["home", "urgent"], ["home", "urgent", "zed"], ["old"], ["repeat"], [], ["home", "zed"],
        ]
        tags = tag_choices[i % len(tag_choices)]
        due_sel = i % 7
        due_date = None
        due_time = None
        if due_sel == 0: due_date = date(2026, 10, 29)
        elif due_sel == 1: due_date = date(2026, 10, 30)
        elif due_sel == 2: due_date = date(2026, 11, 1)
        elif due_sel == 3: due_date = date(2026, 11, 2)
        elif due_sel == 4: due_date = date(2026, 11, 7)
        elif due_sel == 5: due_date = date(2026, 11, 8)
        if due_date and i % 5 == 0:
            due_time = time((i * 3) % 24, (i * 7) % 60, (i * 11) % 60)
        fv = {}
        if i % 3 != 0:
            fv["f10"] = ["opt-critical", "opt-normal", "opt-low"][i % 3]
        if i % 4 == 0:
            fv["f11"] = ["opt-s", "opt-m", "opt-l"][i % 3]
        if i % 9 == 0:
            fv["f12"] = 1 + (i % 3)
        if i % 11 == 0:
            fv["f14"] = True
        if i % 13 == 0:
            fv["f13"] = (i % 100) / 10.0
        fr = {"f12": "waiting on it"} if (i % 9 == 0 and i % 2 == 0) else {}
        assignee = [None, 1, 2, 5][i % 4]
        recurrence_days = 7 if (tags == ["repeat"] and i % 21 == 0) else None
        accent = ["", " é", " 🚀", " 🧪", " — café"][i % 5]
        title = f"{titles_words[i % len(titles_words)]} task #{i}{accent}"
        order = 100 + i
        created = ts(2024, 1, 1) + dt.timedelta(minutes=i * 7)
        updated = ts(2024, 6, 1) + dt.timedelta(minutes=i * 11)
        completed = ts(2026, 10, 31, 12, 0) if done else None
        rows.append(task_row(
            id=tid, user_id=1, workspace_id=14, project_id=project, title=title,
            notes=f"generated notes {i}" + (" plan" if i % 17 == 0 else ""),
            status=status, order=order, due_date=due_date, due_time=due_time,
            duration_minutes=(15 if i % 16 == 0 else None), tags=tags,
            field_values=fv, field_reasons=fr, assignee_id=assignee,
            claimed_by_id=(1 if (status == "in_progress" and i % 16 == 7) else None),
            claim_expires_at=(ts(2030, 1, 1) if (status == "in_progress" and i % 16 == 7) else None),
            recurrence_days=recurrence_days, recurrence_from="due_date" if recurrence_days else "completion",
            created_at=created, updated_at=updated, completed_at=completed,
            previous_status=("todo" if done else ""),
        ))
    cur.executemany(task_sql, rows)

    # Dependencies (open blockers count)
    deps = [
        (300, ts(2024, 2, 1), 109, 100, 1),
        (301, ts(2024, 2, 2), 109, 107, 1),
        (302, ts(2024, 2, 3), 106, 110, 1),
        (303, ts(2024, 2, 4), 115, 110, 1),  # done blocker doesn't block
    ]
    for did, created, blocked, blocker, by in deps:
        cur.execute(
            "INSERT INTO tasks_taskdependency (id,created_at,blocked_id,blocker_id,created_by_id) VALUES (%s,%s,%s,%s,%s)",
            [did, created, blocked, blocker, by],
        )

    # Comment with a marker: comments are not part of the Board/List pages (panel partials later).
    cur.execute(
        "INSERT INTO tasks_taskcomment (id,body,created_at,task_id,author_id) VALUES (%s,%s,%s,%s,%s)",
        [600, "Comment ZMARKCOMMENT3311 on a task panel", ts(2024, 2, 5, 1, 2, 3, 111111), 100, 2],
    )

    # Attachments (counts on cards/rows)
    atts = [
        (500, "11111111-1111-4111-8111-111111111111", "brief.txt", "text/plain", 120, ts(2024, 2, 4, 1, 2, 3, 111111), None, 100, 1, 14, "workspace:14"),
        (501, "22222222-2222-4222-8222-222222222222", "photo.png", "image/png", 4567, ts(2024, 2, 4, 1, 2, 4, 111111), None, 100, 2, 14, "workspace:14"),
        (502, "33333333-3333-4333-8333-333333333333", "launch.pdf", "application/pdf", 89012, ts(2024, 10, 1, 1, 2, 3, 111111), None, 110, 1, 14, "workspace:14"),
        (503, "44444444-4444-4444-8444-444444444444", "personal.txt", "text/plain", 10, ts(2024, 11, 1), None, 200, 1, 10, "workspace:10"),
    ]
    for row in atts:
        cur.execute(
            "INSERT INTO attachments_attachment (id,file_id,original_name,content_type,size,created_at,comment_id,task_id,uploaded_by_id,workspace_id,vupload_owner) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            list(row),
        )

    # T21/T22 fixture rows: devices, API tokens, social accounts, OAuth apps, calendar connections, waitlist.
    from rest_framework.authtoken.models import Token
    from allauth.socialaccount.models import SocialAccount
    from oauth2_provider.models import Application, AccessToken, RefreshToken
    from apps.api.models import DeviceToken
    from apps.integrations.models import GoogleCalendarConnection
    from apps.siteadmin.models import SiteSettings, SiteInvite
    from apps.waitlist.models import WaitlistEntry

    def sha(s):
        return hashlib.sha256(s.encode()).hexdigest()

    device_defs = [
        (700, 1, "ZMARKDEVICE9911", ts(2025, 6, 1, 12, 0, 0, 123456), ts(2026, 10, 31, 23, 0, 0)),
        (701, 1, "", ts(2024, 1, 1, 0, 0, 0, 500000), None),
        (702, 2, "Member phone", ts(2026, 11, 1, 6, 50, 0), ts(2026, 11, 1, 7, 44, 30)),
        (703, 5, "Agent token", ts(2025, 1, 1, 0, 0, 0), ts(2026, 9, 1, 10, 0, 0)),
    ]
    for did, uid, name, created, last_used in device_defs:
        DeviceToken.objects.create(id=did, user_id=uid, name=name, key_hash=sha(f"device-{did}"), last_used_at=last_used)
        DeviceToken.objects.filter(pk=did).update(created_at=created)

    for uid, role in [(1, "owner"), (2, "member"), (3, "viewer"), (4, "outsider"), (5, "agent")]:
        key = (f"token-{role}-" + "a" * 40)[:40]
        Token.objects.create(key=key, user_id=uid)
        Token.objects.filter(key=key).update(created=ts(2024, 1, 1, 0, 0, 2, 345678))

    sa_defs = [
        (750, 1, "google", "google-owner-1"),
        (751, 2, "google", "google-member-1"),
        (752, 3, "oidc", "oidc-viewer-1"),
        (753, 1, "pocket-id", "pocket-owner-1"),
    ]
    for sid, uid, provider, suid in sa_defs:
        sa = SocialAccount.objects.create(id=sid, user_id=uid, provider=provider, uid=suid, extra_data={})
        SocialAccount.objects.filter(pk=sid).update(last_login=ts(2024, 5, 1, 0, 0, 0), date_joined=ts(2024, 5, 1, 0, 0, 0))

    app1 = Application.objects.create(
        id=710, client_id="owner-mcp-client", name="ZMARKOAUTH7722", user_id=1,
        client_type=Application.CLIENT_PUBLIC, authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
        redirect_uris="https://client.example.test/cb", post_logout_redirect_uris="", allowed_origins="",
        skip_authorization=False, registration_source="manual",
    )
    app2 = Application.objects.create(
        id=711, client_id="owner-nameless-client", name="", user_id=1,
        client_type=Application.CLIENT_PUBLIC, authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
        redirect_uris="https://client2.example.test/cb", post_logout_redirect_uris="", allowed_origins="",
        skip_authorization=False, registration_source="manual",
    )
    Application.objects.filter(id__in=[710, 711]).update(created=ts(2025, 1, 1), updated=ts(2025, 1, 1))
    Application.objects.filter(pk=710).update(created=ts(2025, 1, 1), updated=ts(2026, 10, 20, 12, 0, 0))
    Application.objects.filter(pk=711).update(created=ts(2025, 2, 1), updated=ts(2025, 2, 1))
    app3 = Application.objects.create(
        id=712, client_id="member-app-client", name="Member App", user_id=2,
        client_type=Application.CLIENT_PUBLIC, authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
        redirect_uris="https://member.example.test/cb", post_logout_redirect_uris="", allowed_origins="",
        skip_authorization=False, registration_source="manual",
    )
    Application.objects.filter(pk=712).update(created=ts(2025, 3, 1), updated=ts(2025, 3, 1))

    at1 = AccessToken.objects.create(id=760, token="owner-at-1", application=app1, user_id=1, expires=ts(2027, 1, 1), scope="tasks", resource=[])
    AccessToken.objects.filter(pk=760).update(created=ts(2025, 1, 1), updated=ts(2025, 1, 1))
    rt1 = RefreshToken.objects.create(id=770, token="owner-rt-1", application=app1, user_id=1, access_token=at1, token_family="11111111-1111-4111-8111-111111111111", resource=[])
    RefreshToken.objects.filter(pk=770).update(created=ts(2025, 1, 1), updated=ts(2026, 10, 20, 12, 0, 0))
    at2 = AccessToken.objects.create(id=761, token="owner-at-2", application=app2, user_id=1, expires=ts(2027, 1, 1), scope="tasks", resource=[])
    AccessToken.objects.filter(pk=761).update(created=ts(2025, 2, 1), updated=ts(2025, 2, 1))
    rt2 = RefreshToken.objects.create(id=771, token="owner-rt-2", application=app2, user_id=1, access_token=at2, token_family="22222222-2222-4222-8222-222222222222", resource=[])
    RefreshToken.objects.filter(pk=771).update(created=ts(2025, 2, 1), updated=ts(2025, 2, 1))
    # Someone else's app/token to ensure revoke does not touch it.
    at3 = AccessToken.objects.create(id=762, token="member-at-1", application=app3, user_id=2, expires=ts(2027, 1, 1), scope="tasks", resource=[])
    AccessToken.objects.filter(pk=762).update(created=ts(2025, 3, 1), updated=ts(2025, 3, 1))
    rt3 = RefreshToken.objects.create(id=772, token="member-rt-1", application=app3, user_id=2, access_token=at3, token_family="33333333-3333-4333-8333-333333333333", resource=[])
    RefreshToken.objects.filter(pk=772).update(created=ts(2025, 3, 1), updated=ts(2025, 3, 1))

    def gc(uid, cal, active, synced, err):
        row = GoogleCalendarConnection.objects.create(user_id=uid, calendar_id=cal, refresh_token_encrypted="enc-" + cal, is_active=active, last_synced_at=synced, last_sync_error=err)
        GoogleCalendarConnection.objects.filter(pk=row.pk).update(created_at=ts(2026, 1, 1))
    gc(2, "cal-member", True, ts(2026, 10, 31, 23, 15, 0), "")
    gc(3, "", True, None, "")
    gc(4, "cal-old", False, None, "token was revoked by Google")

    SiteSettings.objects.update_or_create(pk=1, defaults={"signup_mode": "invite_only"})
    si1 = SiteInvite.objects.create(id=720, email="pending@example.test", invited_by_id=1, expires_at=ts(2026, 11, 6, 0, 0, 0))
    SiteInvite.objects.filter(pk=720).update(created_at=ts(2026, 10, 30, 12, 0, 0))
    si2 = SiteInvite.objects.create(id=721, email="expired@example.test", invited_by_id=1, expires_at=ts(2026, 10, 1, 0, 0, 0))
    SiteInvite.objects.filter(pk=721).update(created_at=ts(2026, 9, 20, 12, 0, 0))
    si3 = SiteInvite.objects.create(id=722, email="invited@example.test", invited_by_id=1, expires_at=ts(2026, 11, 6, 0, 0, 0))
    SiteInvite.objects.filter(pk=722).update(created_at=ts(2026, 10, 29, 12, 0, 0))
    si4 = SiteInvite.objects.create(id=723, email="before@example.test", invited_by_id=1, expires_at=ts(2026, 9, 1, 0, 0, 0), accepted_at=ts(2026, 8, 31, 0, 0, 0))
    SiteInvite.objects.filter(pk=723).update(created_at=ts(2026, 8, 20, 12, 0, 0))
    for wid, email, joined in [
        (730, "zmarkwaitlist8811@example.test", ts(2026, 10, 27, 8, 0, 0)),
        (731, "before@example.test", ts(2026, 10, 28, 9, 0, 0)),
        (732, "waiting@example.test", ts(2026, 10, 29, 10, 0, 0)),
        (733, "invited@example.test", ts(2026, 10, 30, 11, 0, 0)),
        (734, "member@example.test", ts(2026, 10, 26, 7, 0, 0)),
    ]:
        WaitlistEntry.objects.create(id=wid, email=email, joined_at=joined)
        WaitlistEntry.objects.filter(pk=wid).update(joined_at=joined)

    # Advance every serial sequence past seeded ids so export sequences match max ids.
    cur.execute("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind='r' AND n.nspname='public'")
    tables = [r[0] for r in cur.fetchall()]
    for table in tables:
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

# Django sessions + worker session specs
role_sessions = {}
role_filters = {
    "owner": owner_filter,
    "member": member_filter,
    "viewer": viewer_filter,
    "agent": agent_filter,
    "outsider": outsider_filter,
}
role_workspace = {"owner": 14, "member": 14, "viewer": 14, "agent": 14, "outsider": 13}
role_user = {"owner": 1, "member": 2, "viewer": 3, "agent": 5, "outsider": 4}
for role, uid in role_user.items():
    store = SessionStore()
    store[SESSION_KEY] = str(uid)
    store[BACKEND_SESSION_KEY] = "django.contrib.auth.backends.ModelBackend"
    store[HASH_SESSION_KEY] = User.objects.get(pk=uid).get_session_auth_hash()
    store["active_workspace_id"] = role_workspace[role]
    store["board_filter"] = {"14": role_filters[role]}
    store["vtodo_last_view"] = "board" if role != "viewer" else "list"
    if role == "member":
        store["_messages"] = json.dumps([Message(20, "Look at these tasks.")], cls=MessageEncoder)
    store.save()
    token = "port-session-" + role + "-" + "z" * 16
    role_sessions[role] = {"django": store.session_key, "port": token}

# Worker session rows (applied into SQLite after the load; Postgres key column is 40 chars)
worker_sessions = []
for role, uid in role_user.items():
    token = role_sessions[role]["port"]
    key = hashlib.sha256(token.encode()).hexdigest()
    data = {
        "user_id": uid,
        "active_workspace_id": role_workspace[role],
        "board_filter": {"14": role_filters[role]},
        "vtodo_last_view": "board" if role != "viewer" else "list",
    }
    if role == "member":
        data["_messages"] = [{"message": "Look at these tasks.", "level": 20, "tags": "info"}]
    worker_sessions.append({"key": key, "data": json.dumps(data, ensure_ascii=False, separators=(",", ":")), "expires": "2030-01-01T00:00:00.000000Z"})

markers = [
    {"word": "ZMARKOWNER9137", "allowed": ["owner", "agent"], "where": "owner's personal workspace and task"},
    {"word": "ZMARKVIEWER5512", "allowed": ["viewer"], "where": "viewer's personal workspace and task"},
    {"word": "ZMARKTEAM4421", "allowed": ["owner", "member", "viewer", "agent"], "where": "Team project, task, reason"},
    {"word": "ZMARKTEAMPROJ4421", "allowed": ["owner", "member", "viewer", "agent"], "where": "Team project name in sidebar/chips"},
    {"word": "ZMARKARCHIVED7788", "allowed": [], "where": "archived task title"},
    {"word": "ZMARKNOTES8899", "allowed": [], "where": "task notes (not rendered on board/list)"},
    {"word": "ZMARKSAVED6633", "allowed": [], "where": "saved view on owner's personal board, not active"},
    {"word": "ZMARKCOMMENT3311", "allowed": [], "where": "task comment (not rendered on board/list or partial requests)"},
    {"word": "ZMARKDEVICE9911", "allowed": ["owner"], "where": "owner's device token name on general settings"},
    {"word": "ZMARKOAUTH7722", "allowed": ["owner"], "where": "owner's connected OAuth app name on general settings"},
    {"word": "zmarkwaitlist8811", "allowed": ["owner"], "where": "waitlist entry on admin panel"},
]

meta = {
    "sessions": role_sessions,
    "worker_sessions": worker_sessions,
    "filters": role_filters,
    "workspaces": role_workspace,
    "users": role_user,
    "markers": markers,
    "now": NOW.isoformat().replace("+00:00", "Z"),
    "now_ms": int(NOW.timestamp() * 1000),
}
(WORK / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
print(f"seed: {len(rows)} tasks, {len(users)} users, {len(role_sessions)} sessions -> {WORK / 'meta.json'}")
