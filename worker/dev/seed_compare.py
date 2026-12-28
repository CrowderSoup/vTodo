#!/usr/bin/env python3
"""Seeds a throwaway Postgres database with made-up vTodo rows and prints a map.

Never connects to production. Uses the Django ORM so every column/constraint is
filled exactly like Django would, but with fixed ids, fixed rows, microsecond
timestamps and explicit sessions for both Django and the Worker.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def utc(y, mo, d, h=0, mi=0, s=0, us=0):
    return dt.datetime(y, mo, d, h, mi, s, us, tzinfo=dt.timezone.utc)


def sha256(s):
    return hashlib.sha256(s.encode()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()

    from django.contrib.sessions.backends.cached_db import SessionStore
    from django.db import connection
    from django.utils import timezone as djtz
    from oauth2_provider.models import Application, AccessToken, RefreshToken, Grant, DeviceGrant
    from apps.users.models import User
    from apps.emailauth.models import EmailIdentity
    from apps.workspaces.models import Workspace, Membership
    from apps.boards.models import Board, SavedFilter
    from apps.tasks.models import (
        Task, TaskStatus, TaskField, Project, TaskDependency, TaskComment, TaskActivity,
    )
    from apps.api.models import DeviceToken

    seed = {"users": {}, "workspaces": {}, "projects": {}, "tasks": {}, "fields": {}, "apps": {}}

    # ── Users ────────────────────────────────────────────────────────────────
    users = [
        (1, "owner", "Owner", "America/Denver", "human", None),
        (2, "member", "Member", "Europe/Berlin", "human", None),
        (3, "viewer", "Viewer", "UTC", "human", None),
        (4, "outsider", "Outsider", "UTC", "human", None),
        (5, "owner-agent", "Owner Agent", "America/Denver", "agent", 1),
        (6, "tzplus", "TZ Plus", "Pacific/Kiritimati", "human", None),
        (7, "tzminus", "TZ Minus", "Pacific/Pago_Pago", "human", None),
        (8, "agent-vhub", "vHub", "America/Denver", "agent", 1),
        (9, "agent-webstead", "Webstead", "America/Denver", "agent", 1),
        (10, "agent-books", "📚 Book List", "America/Denver", "agent", 1),
        (11, "agent-health", "Health", "America/Denver", "agent", 1),
        (12, "agent-eclair", "Éclair", "America/Denver", "agent", 1),
        (13, "agent-eagle", "Eagle", "America/Denver", "agent", 1),
        (14, "agent-asa-acute", "Ása", "America/Denver", "agent", 1),
        (15, "agent-asa-grave", "Àsa", "America/Denver", "agent", 1),
    ]
    # Raw inserts: a normal User post_save creates a personal workspace, board,
    # statuses and fields with auto ids, which would collide with the fixed ids below.
    with connection.cursor() as cur:
        for uid, username, disp, tz, kind, parent in users:
            cur.execute(
                'INSERT INTO users_user (id, password, last_login, is_superuser, username, display_name, '
                'avatar_url, is_active, is_staff, date_joined, timezone, kind, parent_id) '
                'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                [uid, "!compare-unusable", None, False, username, disp, "", True, False,
                 utc(2024, 1, 1, 0, 0, 0, 123456), tz, kind, parent],
            )

    for uid, email in [(1, "owner@example.test"), (2, "member@example.test"),
                       (3, "viewer@example.test"), (4, "outsider@example.test")]:
        ident = EmailIdentity.objects.create(id=uid, email=email, verified=True, user_id=uid)
        EmailIdentity.objects.filter(pk=ident.pk).update(created_at=utc(2024, 1, 1, 0, 0, 1, 123456))

    # ── Workspaces, boards, memberships ──────────────────────────────────────
    # 10 owner personal, 11 member personal, 12 viewer personal, 13 outsider personal, 14 shared
    ws_rows = [
        (10, "Personal", "personal", 1, utc(2024, 1, 1)),
        (11, "Personal", "personal", 2, utc(2024, 1, 1)),
        (12, "Personal", "personal", 3, utc(2024, 1, 1)),
        (13, "Personal", "personal", 4, utc(2024, 1, 1)),
        (14, "Team", "shared", None, utc(2024, 1, 2, 3, 4, 5, 654321)),
        (15, "Personal", "personal", 6, utc(2024, 1, 1)),
        (16, "Personal", "personal", 7, utc(2024, 1, 1)),
        (17, "vHub", "shared", None, utc(2024, 1, 10)),
        (18, "Webstead", "shared", None, utc(2024, 1, 11)),
        (19, "📚 Book List", "shared", None, utc(2024, 1, 12)),
        (20, "Health", "shared", None, utc(2024, 1, 13)),
        (21, "Éclair", "shared", None, utc(2024, 1, 14)),
        (22, "Eagle", "shared", None, utc(2024, 1, 15)),
        (23, "Ása", "shared", None, utc(2024, 1, 16)),
        (24, "Àsa", "shared", None, utc(2024, 1, 17)),
    ]
    for wid, name, kind, owner, created in ws_rows:
        Workspace.objects.create(id=wid, name=name, kind=kind, owner_id=owner)
        Workspace.objects.filter(pk=wid).update(created_at=created)
        Board.objects.create(id=wid, name=f"{name} Board", workspace_id=wid, user_id=owner or 1)
        Board.objects.filter(pk=wid).update(created_at=created)

    memberships = [
        (1, 10, 1, "owner"), (2, 11, 2, "owner"), (3, 12, 3, "owner"), (4, 13, 4, "owner"),
        (5, 14, 1, "owner"), (6, 14, 2, "member"), (7, 14, 3, "viewer"),
        (8, 15, 6, "owner"), (9, 16, 7, "owner"),
        (10, 17, 1, "owner"), (11, 17, 2, "member"),
        (12, 18, 1, "owner"), (13, 18, 2, "member"),
        (14, 19, 1, "owner"), (15, 19, 2, "member"),
        (16, 20, 1, "owner"), (17, 20, 2, "member"),
        (18, 21, 1, "owner"), (19, 21, 2, "member"),
        (20, 22, 1, "owner"), (21, 22, 2, "member"),
        (22, 23, 1, "owner"), (23, 23, 2, "member"),
        (24, 24, 1, "owner"), (25, 24, 2, "member"),
    ]
    for mid, wid, uid, role in memberships:
        Membership.objects.create(id=mid, workspace_id=wid, user_id=uid, role=role)
        Membership.objects.filter(pk=mid).update(joined_at=utc(2024, 1, 3, 10, 20, 30, 123456))

    # ── Statuses (four per workspace) ────────────────────────────────────────
    status_defs = [("Backlog", "backlog", 0, "", False), ("To Do", "todo", 1, "", False),
                   ("In Progress", "in_progress", 2, "#123456", False),
                   ("Done", "done", 3, "#00aa00", True)]
    sid = 1
    for wid, *_ in ws_rows:
        for name, slug, order, color, is_done in status_defs:
            TaskStatus.objects.create(
                id=sid, workspace_id=wid, user_id=1 if wid == 10 else None,
                name=name, slug=slug, order=order, color=color, is_done=is_done,
            )
            sid += 1

    # ── Fields ───────────────────────────────────────────────────────────────
    shared_fields = [
        (10, "Priority", "select", [
            {"id": "opt-critical", "label": "Critical", "color": "rose"},
            {"id": "opt-normal", "label": "Normal", "color": "sky"},
            {"id": "opt-low", "label": "Low", "color": "slate"},
        ], False, 0),
        (11, "Size", "select", [
            {"id": "opt-s", "label": "S", "color": "sage"},
            {"id": "opt-m", "label": "M", "color": "teal"},
        ], False, 1),
        (12, "Waiting on", "person", [], True, 2),
        (13, "Score", "number", [], False, 3),
        (14, "Flag", "checkbox", [], False, 4),
        (15, "When", "date", [], False, 5),
        (16, "Notes", "text", [], False, 6),
        (17, "Picks", "select", [
            {"id": "opt-vhub", "label": "vHub", "color": "rose"},
            {"id": "opt-webstead", "label": "Webstead", "color": "sky"},
            {"id": "opt-books", "label": "📚 Book List", "color": "sage"},
            {"id": "opt-health", "label": "Health", "color": "teal"},
            {"id": "opt-eclair", "label": "Éclair", "color": "plum"},
            {"id": "opt-eagle", "label": "Eagle", "color": "copper"},
            {"id": "opt-asa-a", "label": "Ása", "color": "marigold"},
            {"id": "opt-asa-g", "label": "Àsa", "color": "slate"},
        ], False, 7),
    ]
    for fid, name, kind, opts, ask, order in shared_fields:
        f = TaskField.objects.create(
            id=fid, workspace_id=14, name=name, kind=kind, options=opts,
            ask_reason=ask, order=order,
        )
        TaskField.objects.filter(pk=f.pk).update(created_at=utc(2024, 1, 4, 0, 0, 0, 222222))
    owner_fields = [
        (20, "Priority", "select", [
            {"id": "p-high", "label": "High", "color": "rose"},
            {"id": "p-low", "label": "Low", "color": "slate"},
        ], False, 0),
        (21, "Waiting on", "person", [], True, 1),
        (22, "Picks", "select", [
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
    for fid, name, kind, opts, ask, order in owner_fields:
        TaskField.objects.create(id=fid, workspace_id=10, name=name, kind=kind, options=opts,
                                 ask_reason=ask, order=order)
    seed["fields"] = {f.name: f.id for f in TaskField.objects.filter(workspace_id=14)}

    # ── Projects ─────────────────────────────────────────────────────────────
    projects = [
        (30, 14, "Chores", "marigold", False, 1, utc(2024, 1, 5, 1, 2, 3, 456789)),
        (31, 14, "Old Project", "slate", True, 1, utc(2024, 1, 6)),
        (32, 10, "Mine", "teal", False, 1, utc(2024, 1, 7)),
        (33, 11, "Member Stuff", "rose", False, 2, utc(2024, 1, 8)),
        (45, 14, "vHub", "teal", False, 1, utc(2024, 1, 20)),
        (46, 14, "Webstead", "rose", False, 1, utc(2024, 1, 21)),
        (47, 14, "📚 Book List", "marigold", False, 1, utc(2024, 1, 22)),
        (48, 14, "Health", "sage", False, 1, utc(2024, 1, 23)),
        (49, 14, "Éclair", "plum", False, 1, utc(2024, 1, 24)),
        (50, 14, "Eagle", "sky", False, 1, utc(2024, 1, 25)),
        (51, 14, "Ása", "copper", False, 1, utc(2024, 1, 26)),
        (52, 14, "Àsa", "slate", False, 1, utc(2024, 1, 27)),
        (55, 14, "vHub Archive", "teal", True, 1, utc(2024, 1, 30)),
        (56, 14, "Webstead Archive", "rose", True, 1, utc(2024, 1, 31)),
        (57, 14, "📚 Book List Archive", "marigold", True, 1, utc(2024, 2, 1)),
        (58, 14, "Health Archive", "sage", True, 1, utc(2024, 2, 2)),
        (59, 14, "Éclair Archive", "plum", True, 1, utc(2024, 2, 3)),
        (60, 14, "Eagle Archive", "sky", True, 1, utc(2024, 2, 4)),
        (61, 14, "Ása Archive", "copper", True, 1, utc(2024, 2, 5)),
        (62, 14, "Àsa Archive", "slate", True, 1, utc(2024, 2, 6)),
        (65, 10, "vHub", "teal", False, 1, utc(2024, 2, 10)),
        (66, 10, "Webstead", "rose", False, 1, utc(2024, 2, 11)),
        (67, 10, "📚 Book List", "marigold", False, 1, utc(2024, 2, 12)),
        (68, 10, "Health", "sage", False, 1, utc(2024, 2, 13)),
        (69, 10, "Éclair", "plum", False, 1, utc(2024, 2, 14)),
        (70, 10, "Eagle", "sky", False, 1, utc(2024, 2, 15)),
        (71, 10, "Ása", "copper", False, 1, utc(2024, 2, 16)),
        (72, 10, "Àsa", "slate", False, 1, utc(2024, 2, 17)),
    ]
    for pid, wid, name, color, arch, by, created in projects:
        Project.objects.create(id=pid, workspace_id=wid, name=name, color=color,
                               is_archived=arch, created_by_id=by)
        Project.objects.filter(pk=pid).update(created_at=created)
    seed["projects"] = {"shared": 30, "shared_archived": 31, "owner_personal": 32}

    # ── Saved filters (names exercise PostgreSQL en_US ordering) ──────────────
    filter_names = ["vHub", "Webstead", "📚 Book List", "Health", "Éclair", "Eagle", "Ása", "Àsa"]
    sfid = 60
    for board_id, base in ((10, 60), (14, 70)):
        for i, name in enumerate(filter_names):
            sid = base + i
            SavedFilter.objects.create(id=sid, board_id=board_id, name=name, filter_config={})
            SavedFilter.objects.filter(pk=sid).update(created_at=utc(2024, 2, 20, 0, i))
    seed["saved_filters"] = [60 + i for i in range(len(filter_names))]

    # ── Tasks ────────────────────────────────────────────────────────────────
    task_defs = [
        # id, ws, project, title, notes, status, order, due_date, due_time, duration,
        # tags, field_values, field_reasons, archived, assignee, claimed_by, claim_exp,
        # recurrence_days, recurrence_from, user, created, updated, completed, prev
        dict(id=100, workspace_id=14, project_id=30, title="Plan the week",
             notes="line1\r\nline2", status="todo", order=0,
             due_date=dt.date(2026, 1, 15), due_time=dt.time(9, 15, 30, 123456),
             duration_minutes=45, tags=["home", "urgent"],
             field_values={"f10": "opt-critical", "f11": "opt-m", "f12": 2, "f13": 3.5,
                           "f14": True, "f15": "2026-02-01", "f16": "hello"},
             field_reasons={"f12": "waiting for the draft"},
             is_archived=False, assignee_id=2, claimed_by_id=None, claim_expires_at=None,
             recurrence_days=None, recurrence_from="completion", user_id=1,
             created_at=utc(2024, 2, 29, 23, 59, 59, 123456),
             updated_at=utc(2025, 1, 1, 12, 34, 56, 654321), completed_at=None,
             previous_status="", ical_uid="11111111-1111-4111-8111-111111111100"),
        dict(id=101, workspace_id=14, project_id=30, title="Done already",
             notes="", status="done", order=1, due_date=None, due_time=None,
             duration_minutes=30, tags=[], field_values={}, field_reasons={},
             is_archived=False, assignee_id=1, claimed_by_id=None, claim_expires_at=None,
             recurrence_days=None, recurrence_from="completion", user_id=1,
             created_at=utc(2024, 3, 1, 0, 0, 0, 1),
             updated_at=utc(2025, 3, 1, 10, 5, 7, 123456),
             completed_at=utc(2025, 3, 1, 10, 5, 7, 123456),
             previous_status="todo", ical_uid="11111111-1111-4111-8111-111111111101"),
        dict(id=102, workspace_id=14, project_id=30, title="Held task",
             notes="claimed", status="in_progress", order=2, due_date=dt.date(2026, 1, 20),
             due_time=None, duration_minutes=None, tags=["held"], field_values={},
             field_reasons={}, is_archived=False, assignee_id=2, claimed_by_id=1,
             claim_expires_at=utc(2030, 1, 1, 0, 0, 0, 123456), recurrence_days=None,
             recurrence_from="completion", user_id=2,
             created_at=utc(2024, 4, 1), updated_at=utc(2024, 4, 2),
             completed_at=None, previous_status="",
             ical_uid="11111111-1111-4111-8111-111111111102"),
        dict(id=103, workspace_id=14, project_id=None, title="Lapsed claim task",
             notes="", status="todo", order=3, due_date=None, due_time=None,
             duration_minutes=None, tags=[], field_values={}, field_reasons={},
             is_archived=False, assignee_id=1, claimed_by_id=1,
             claim_expires_at=utc(2020, 1, 1, 0, 0, 0, 654321), recurrence_days=None,
             recurrence_from="completion", user_id=1,
             created_at=utc(2024, 5, 1), updated_at=utc(2024, 5, 2),
             completed_at=None, previous_status="",
             ical_uid="11111111-1111-4111-8111-111111111103"),
        dict(id=104, workspace_id=14, project_id=31, title="Archived thing",
             notes="old", status="done", order=4, due_date=dt.date(2025, 1, 1),
             due_time=None, duration_minutes=None, tags=["old"], field_values={},
             field_reasons={}, is_archived=True, assignee_id=None, claimed_by_id=None,
             claim_expires_at=None, recurrence_days=None, recurrence_from="completion",
             user_id=1, created_at=utc(2024, 6, 1), updated_at=utc(2025, 5, 5),
             completed_at=utc(2025, 5, 5), previous_status="todo",
             ical_uid="11111111-1111-4111-8111-111111111104"),
        dict(id=105, workspace_id=14, project_id=30, title="Recurring weekly",
             notes="", status="todo", order=5, due_date=dt.date(2026, 1, 5),
             due_time=dt.time(8, 0), duration_minutes=None, tags=["repeat"],
             field_values={"f10": "opt-normal", "f12": 2}, field_reasons={"f12": "weekly"},
             is_archived=False, assignee_id=1, claimed_by_id=None, claim_expires_at=None,
             recurrence_days=7, recurrence_from="due_date", user_id=1,
             created_at=utc(2024, 7, 1), updated_at=utc(2024, 7, 2),
             completed_at=None, previous_status="",
             ical_uid="11111111-1111-4111-8111-111111111105"),
        dict(id=106, workspace_id=14, project_id=None, title="Agent task",
             notes="", status="backlog", order=6, due_date=None, due_time=None,
             duration_minutes=None, tags=[], field_values={}, field_reasons={},
             is_archived=False, assignee_id=5, claimed_by_id=None, claim_expires_at=None,
             recurrence_days=None, recurrence_from="completion", user_id=1,
             created_at=utc(2024, 8, 1), updated_at=utc(2024, 8, 2),
             completed_at=None, previous_status="",
             ical_uid="11111111-1111-4111-8111-111111111106"),
        dict(id=107, workspace_id=14, project_id=None, title="Recurring completion",
             notes="", status="backlog", order=7, due_date=None, due_time=None,
             duration_minutes=None, tags=[], field_values={}, field_reasons={},
             is_archived=False, assignee_id=1, claimed_by_id=None, claim_expires_at=None,
             recurrence_days=2, recurrence_from="completion", user_id=1,
             created_at=utc(2024, 9, 1), updated_at=utc(2024, 9, 2),
             completed_at=None, previous_status="",
             ical_uid="11111111-1111-4111-8111-111111111107"),
        dict(id=108, workspace_id=10, project_id=32, title="Personal task",
             notes="", status="todo", order=0, due_date=dt.date(2026, 2, 1),
             due_time=None, duration_minutes=None, tags=["p"],
             field_values={"f20": "p-high"}, field_reasons={}, is_archived=False,
             assignee_id=1, claimed_by_id=None, claim_expires_at=None,
             recurrence_days=None, recurrence_from="completion", user_id=1,
             created_at=utc(2024, 10, 1), updated_at=utc(2024, 10, 2),
             completed_at=None, previous_status="",
             ical_uid="11111111-1111-4111-8111-111111111108"),
        dict(id=109, workspace_id=10, project_id=None, title="Personal done",
             notes="", status="done", order=1, due_date=None, due_time=None,
             duration_minutes=None, tags=[], field_values={}, field_reasons={},
             is_archived=False, assignee_id=None, claimed_by_id=None,
             claim_expires_at=None, recurrence_days=None, recurrence_from="completion",
             user_id=1, created_at=utc(2024, 10, 3), updated_at=utc(2024, 10, 4),
             completed_at=utc(2024, 10, 4, 1, 2, 3, 456789), previous_status="todo",
             ical_uid="11111111-1111-4111-8111-111111111109"),
        dict(id=110, workspace_id=11, project_id=33, title="Member personal",
             notes="", status="todo", order=0, due_date=None, due_time=None,
             duration_minutes=None, tags=[], field_values={}, field_reasons={},
             is_archived=False, assignee_id=None, claimed_by_id=None,
             claim_expires_at=None, recurrence_days=None, recurrence_from="completion",
             user_id=2, created_at=utc(2024, 11, 1), updated_at=utc(2024, 11, 2),
             completed_at=None, previous_status="",
             ical_uid="11111111-1111-4111-8111-111111111110"),
        dict(id=111, workspace_id=12, project_id=None, title="Viewer personal",
             notes="", status="todo", order=0, due_date=None, due_time=None,
             duration_minutes=None, tags=[], field_values={}, field_reasons={},
             is_archived=False, assignee_id=None, claimed_by_id=None,
             claim_expires_at=None, recurrence_days=None, recurrence_from="completion",
             user_id=3, created_at=utc(2024, 12, 1), updated_at=utc(2024, 12, 2),
             completed_at=None, previous_status="",
             ical_uid="11111111-1111-4111-8111-111111111111"),
        dict(id=112, workspace_id=13, project_id=None, title="Outsider personal",
             notes="", status="todo", order=0, due_date=None, due_time=None,
             duration_minutes=None, tags=[], field_values={}, field_reasons={},
             is_archived=False, assignee_id=None, claimed_by_id=None,
             claim_expires_at=None, recurrence_days=None, recurrence_from="completion",
             user_id=4, created_at=utc(2024, 12, 3), updated_at=utc(2024, 12, 4),
             completed_at=None, previous_status="",
             ical_uid="11111111-1111-4111-8111-111111111112"),
    ]
    for td in task_defs:
        created = td.pop("created_at")
        updated = td.pop("updated_at")
        Task.objects.create(**td)
        Task.objects.filter(pk=td["id"]).update(created_at=created, updated_at=updated)
        seed["tasks"][str(td["id"])] = td["title"]

    # ── Dependencies ─────────────────────────────────────────────────────────
    deps = [
        (200, 105, 100, 1, utc(2024, 2, 1)),
        (201, 103, 100, 1, utc(2024, 2, 2, 3, 4, 5, 678901)),
        (202, 100, 106, 1, utc(2024, 2, 3)),
    ]
    for did, blocker, blocked, by, created in deps:
        TaskDependency.objects.create(id=did, blocker_id=blocker, blocked_id=blocked,
                                      created_by_id=by)
        TaskDependency.objects.filter(pk=did).update(created_at=created)

    # ── Comments ─────────────────────────────────────────────────────────────
    comment = TaskComment.objects.create(id=300, task_id=100, author_id=2, body="First comment")
    TaskComment.objects.filter(pk=300).update(created_at=utc(2024, 2, 4, 1, 2, 3, 111111))

    # ── Activity ─────────────────────────────────────────────────────────────
    acts = [
        (400, 100, 14, 1, 1, "web", "created", "", "", "Plan the week", utc(2024, 2, 29, 23, 59, 59, 123456)),
        (401, 100, 14, 1, 2, "web", "updated", "title", "Old title", "Plan the week", utc(2024, 3, 2, 1, 2, 3, 456789)),
        (402, 100, 14, 1, 5, "api", "updated", "field:10", "Normal", "Critical", utc(2024, 3, 3, 4, 5, 6, 789012)),
        (403, 101, 14, 1, 1, "web", "moved", "status", "todo", "done", utc(2025, 3, 1, 10, 5, 7, 123456)),
        (404, 102, 14, 2, 1, "api", "claimed", "", "", "", utc(2024, 4, 2, 0, 0, 0, 222222)),
        (405, 104, 14, 1, 1, "web", "archived", "", "", "", utc(2025, 5, 5)),
    ]
    with connection.cursor() as cur:
        for aid, tpk, wid, owner, actor, source, action, field, old, new, created in acts:
            cur.execute(
                'INSERT INTO tasks_taskactivity (id, task_pk, source, action, field, old_value, '
                'new_value, created_at, actor_id, task_id, workspace_id, user_id) '
                'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                [aid, tpk, source, action, field, old, new, created, actor, tpk, wid, owner],
            )

    # ── API tokens & device tokens ───────────────────────────────────────────
    from rest_framework.authtoken.models import Token
    api_keys = {}
    for uid, username in [(1, "owner"), (2, "member"), (3, "viewer"), (4, "outsider"), (5, "owner-agent")]:
        key = (username.replace("-", "")[:12] + "x" * 40)[:40]
        Token.objects.create(key=key, user_id=uid)
        Token.objects.filter(key=key).update(created=utc(2024, 1, 1, 0, 0, 2, 345678))
        api_keys[username] = key

    device_raws = {}
    for i, username in enumerate(["owner", "member", "viewer", "outsider", "owner-agent"]):
        raw = "vtd_compare_" + username.replace("-", "_") + "_" + "a" * (40 - len(username))
        DeviceToken.objects.create(
            id=500 + i, user_id=i + 1, name=f"{username} phone",
            key_hash=sha256(raw), last_used_at=None,
        )
        DeviceToken.objects.filter(pk=500 + i).update(created_at=utc(2024, 1, 1, 0, 0, 3, 456789))
        device_raws[username] = raw

    # ── OAuth apps and tokens ────────────────────────────────────────────────
    vchat = Application.objects.get(client_id="vchat")
    vchat.authorization_grant_type = Application.GRANT_DEVICE_CODE
    vchat.save(update_fields=["authorization_grant_type"])

    conf = Application.objects.create(
        id=600, client_id="conf-app", name="Compare Confidential",
        client_type=Application.CLIENT_CONFIDENTIAL,
        authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
        redirect_uris="https://client.example.test/cb",
        post_logout_redirect_uris="", allowed_origins="https://client.example.test",
        client_secret="compare-secret", hash_client_secret=True,
        skip_authorization=False, user_id=1, registration_source="manual",
    )
    Application.objects.filter(pk=600).update(created=utc(2024, 1, 1, 0, 0, 4, 567890),
                                             updated=utc(2024, 1, 1, 0, 0, 4, 567890))
    pub = Application.objects.create(
        id=601, client_id="public-app", name="Compare Public",
        client_type=Application.CLIENT_PUBLIC,
        authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
        redirect_uris="https://public.example.test/cb",
        post_logout_redirect_uris="", allowed_origins="",
        skip_authorization=False, user_id=None, registration_source="manual",
    )
    Application.objects.filter(pk=601).update(created=utc(2024, 1, 1, 0, 0, 4, 567890),
                                             updated=utc(2024, 1, 1, 0, 0, 4, 567890))
    seed["apps"] = {"vchat": vchat.id, "conf": 600, "public": 601, "conf_secret": "compare-secret"}

    def mk_access(tid, token, app_id, uid, expires, scope="tasks", resource=None, created=None):
        at = AccessToken.objects.create(
            id=tid, token=token, application_id=app_id, user_id=uid,
            expires=expires, scope=scope, resource=resource if resource is not None else [],
        )
        AccessToken.objects.filter(pk=tid).update(created=created, updated=created)
        return at

    mk_access(700, "oauth-owner-active", 600, 1, utc(2030, 1, 1),
              resource=["https://todo.crowder.cloud/mcp"], created=utc(2025, 1, 1))
    mk_access(701, "oauth-owner-expired", 600, 1, utc(2020, 1, 1),
              resource=["https://todo.crowder.cloud/mcp"], created=utc(2019, 1, 1))
    mk_access(702, "oauth-member-active", 600, 2, utc(2030, 1, 1),
              resource=["https://todo.crowder.cloud/mcp"], created=utc(2025, 1, 1))
    mk_access(703, "oauth-wrong-scope", 600, 1, utc(2030, 1, 1), scope="read",
              resource=["https://todo.crowder.cloud/mcp"], created=utc(2025, 1, 1))
    mk_access(704, "oauth-device-owner", vchat.id, 1, utc(2030, 1, 1),
              resource=[], created=utc(2025, 1, 1))
    mk_access(705, "oauth-viewer-active", 600, 3, utc(2030, 1, 1),
              resource=["https://todo.crowder.cloud/mcp"], created=utc(2025, 1, 1))
    mk_access(706, "oauth-wrong-resource", 600, 1, utc(2030, 1, 1),
              resource=["https://other.example/mcp"], created=utc(2025, 1, 1))
    mk_access(707, "oauth-outsider-active", 600, 4, utc(2030, 1, 1),
              resource=["https://todo.crowder.cloud/mcp"], created=utc(2025, 1, 1))
    mk_access(708, "oauth-agent-active", 600, 5, utc(2030, 1, 1),
              resource=["https://todo.crowder.cloud/mcp"], created=utc(2025, 1, 1))
    mk_access(710, "oauth-tzplus-active", 600, 6, utc(2030, 1, 1),
              resource=["https://todo.crowder.cloud/mcp"], created=utc(2025, 1, 1))
    mk_access(711, "oauth-tzminus-active", 600, 7, utc(2030, 1, 1),
              resource=["https://todo.crowder.cloud/mcp"], created=utc(2025, 1, 1))
    mk_access(712, "oauth-owner-old", 600, 1, utc(2030, 1, 1),
              resource=["https://mcp.vtodo.crowdersoup.com/mcp"], created=utc(2025, 1, 1))

    family = "11111111-2222-3333-4444-555555555555"
    rt = RefreshToken.objects.create(
        id=800, token="refresh-owner-active", application_id=600, user_id=1,
        access_token_id=700, token_family=family, resource=["https://todo.crowder.cloud/mcp"],
    )
    RefreshToken.objects.filter(pk=800).update(created=utc(2025, 1, 1), updated=utc(2025, 1, 1))
    rt2 = RefreshToken.objects.create(
        id=801, token="refresh-owner-revoked", application_id=600, user_id=1,
        access_token_id=None, token_family="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        revoked=utc(2020, 1, 1), resource=["https://todo.crowder.cloud/mcp"],
    )
    RefreshToken.objects.filter(pk=801).update(created=utc(2019, 1, 1), updated=utc(2019, 1, 1))
    mk_access(709, "oauth-refresh-probe", 600, 3, utc(2030, 1, 1), resource=[], created=utc(2025, 1, 1))
    rt3 = RefreshToken.objects.create(
        id=802, token="refresh-probe-active", application_id=600, user_id=3,
        access_token_id=709, token_family="cccccccc-dddd-eeee-ffff-000000000000",
        resource=[],
    )
    RefreshToken.objects.filter(pk=802).update(created=utc(2025, 1, 1), updated=utc(2025, 1, 1))

    grant = Grant.objects.create(
        id=900, code="seed-grant-code", application_id=601, user_id=1,
        expires=utc(2030, 1, 1), redirect_uri="https://public.example.test/cb",
        scope="tasks", code_challenge="seed-challenge", code_challenge_method="S256",
        nonce="", claims="{}", resource=[],
    )
    Grant.objects.filter(pk=900).update(created=utc(2025, 1, 1), updated=utc(2025, 1, 1))

    dg = DeviceGrant.objects.create(
        id=950, device_code="seed-device-code", user_code="BCDF-GHJK", interval=5,
        expires=utc(2030, 1, 1), status="authorization-pending", client_id="vchat",
        last_checked=utc(2020, 1, 1), user_id=None, scope="tasks",
    )
    DeviceGrant.objects.filter(pk=950).update(last_checked=utc(2020, 1, 1))
    DeviceGrant.objects.create(
        id=951, device_code="expired-device-code", user_code="WXYZ-ABCD", interval=5,
        expires=utc(2020, 1, 1), status="authorization-pending", client_id="vchat",
        last_checked=utc(2019, 12, 31), user_id=None, scope="tasks",
    )

    # ── Sessions for Django and for the Worker ───────────────────────────────
    session_users = [1, 2, 3, 4, 5]
    usernames = {1: "owner", 2: "member", 3: "viewer", 4: "outsider", 5: "owner-agent"}
    with connection.cursor() as cur:
        for uid in session_users:
            store = SessionStore()
            store["_auth_user_id"] = str(uid)
            store["_auth_user_backend"] = "django.contrib.auth.backends.ModelBackend"
            store["_auth_user_hash"] = User.objects.get(pk=uid).get_session_auth_hash()
            store.create()
            dj_key = store.session_key
            port_token = f"port-session-{usernames[uid]}-{'z' * 16}"
            seed["users"][usernames[uid]] = {
                "id": uid,
                "username": usernames[uid],
                "api": api_keys[usernames[uid]],
                "device": device_raws[usernames[uid]],
                "session": {"django": dj_key, "port": port_token},
            }
        # Also keep an extra OAuth-owned token lookup map
        seed["users"]["owner"]["oauth"] = "oauth-owner-active"
        seed["users"]["owner"]["oauth_expired"] = "oauth-owner-expired"
        seed["users"]["owner"]["oauth_device"] = "oauth-device-owner"
        seed["users"]["owner"]["oauth_wrong_scope"] = "oauth-wrong-scope"
        seed["users"]["owner"]["oauth_wrong_resource"] = "oauth-wrong-resource"
        seed["users"]["member"]["oauth"] = "oauth-member-active"
        seed["users"]["viewer"]["oauth"] = "oauth-viewer-active"
        seed["users"]["outsider"]["oauth"] = "oauth-outsider-active"
        seed["users"]["owner-agent"]["oauth"] = "oauth-agent-active"
        seed["mcp_extra"] = {
            "tzplus": "oauth-tzplus-active",
            "tzminus": "oauth-tzminus-active",
            "owner_old": "oauth-owner-old",
        }

    # ── Sequences: advance every serial id sequence past seeded ids ──────────
    with connection.cursor() as cur:
        cur.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relkind = 'r' AND n.nspname = 'public'"
        )
        tables = [r[0] for r in cur.fetchall()]
        for table in tables:
            cur.execute(
                "SELECT 1 FROM information_schema.columns WHERE table_schema='public' "
                "AND table_name=%s AND column_name='id'",
                [table],
            )
            if cur.fetchone() is None:
                continue
            cur.execute("SELECT pg_get_serial_sequence(%s, 'id')", [table])
            seq = cur.fetchone()[0]
            if not seq:
                continue
            cur.execute(f'SELECT COALESCE(MAX(id), 0) FROM "{table}"')
            max_id = cur.fetchone()[0]
            if max_id and int(max_id) > 0:
                cur.execute("SELECT setval(%s, %s, true)", [seq, int(max_id)])

    # expire cached_db session cache leftovers not relevant to export
    Path(args.out).write_text(json.dumps(seed, indent=1) + "\n")
    print(f"seed: {len(seed['users'])} users, {len(seed['tasks'])} tasks -> {args.out}")


if __name__ == "__main__":
    main()
