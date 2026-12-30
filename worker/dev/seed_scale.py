#!/usr/bin/env python3
"""Adds matched tasks/comments/activity/sessions to the made-up move fixture.

Used only by dev/move_proof.py --timing to build 2k/20k task datasets. The
growing tables end with exactly --tasks rows each (tasks, comments, activity
and Django sessions), so full verification exercises all of them together.
Made-up data only.
"""
from __future__ import annotations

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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", type=int, required=True)
    args = ap.parse_args()
    target = args.tasks
    if target < 13:
        raise SystemExit("--tasks must be at least the 13 baseline tasks")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.contrib.sessions.models import Session
    from django.db import connection
    from apps.tasks.models import Task, TaskComment, TaskActivity

    with connection.cursor() as cur:
        cur.execute("SELECT COALESCE(MAX(id), 0) FROM tasks_task")
        max_task = int(cur.fetchone()[0])
        cur.execute("SELECT COALESCE(MAX(id), 0) FROM tasks_taskcomment")
        max_comment = int(cur.fetchone()[0])
        cur.execute("SELECT COALESCE(MAX(id), 0) FROM tasks_taskactivity")
        max_activity = int(cur.fetchone()[0])
    have_tasks = Task.objects.count()
    have_comments = TaskComment.objects.count()
    have_activity = TaskActivity.objects.count()
    have_sessions = Session.objects.count()
    add_tasks = max(0, target - have_tasks)
    # Explicit high ids keep the specified baseline 13 tasks untouched and make the
    # added rows flat contiguous ranges; sequences move to the new maxima.
    task_start = max(max_task + 1, 100000)
    task_ids = list(range(task_start, task_start + add_tasks))
    tasks = [
        Task(
            id=tid, workspace_id=14, project_id=30, title=f"Scale task {n}",
            notes=f"scale notes {n}", status="todo", order=100 + n,
            due_date=dt.date(2026, 1 + (n % 12), 1 + (n % 28)),
            due_time=dt.time(9, n % 60), duration_minutes=30,
            tags=["scale", "bulk"], field_values={}, field_reasons={},
            ical_uid=f"20000000-0000-4000-8000-{tid:012d}", is_archived=False,
            assignee_id=2, claimed_by_id=None, claim_expires_at=None,
            recurrence_days=None, recurrence_from="completion", user_id=1,
            previous_status="", completed_at=None,
            created_at=utc(2025, 1, 1, 0, 0, n % 60),
            updated_at=utc(2025, 1, 2, 0, 0, n % 60),
        )
        for n, tid in enumerate(task_ids)
    ]
    if tasks:
        Task.objects.bulk_create(tasks, batch_size=2000)
    all_task_ids = list(Task.objects.order_by("id").values_list("id", flat=True))
    # Exactly target rows in each growing table.
    add_comments = max(0, target - have_comments)
    if add_comments:
        comment_start = max(max_comment + 1, 100000)
        comments = [
            TaskComment(
                id=comment_start + n,
                task_id=all_task_ids[(max(0, add_tasks) + n) % len(all_task_ids)],
                author_id=1, body=f"scale comment {n}",
                created_at=utc(2025, 1, 1, 0, 0, n % 60),
            )
            for n in range(add_comments)
        ]
        TaskComment.objects.bulk_create(comments, batch_size=2000)
    add_activity = max(0, target - have_activity)
    if add_activity:
        activity_start = max(max_activity + 1, 200000)
        activities = []
        for n in range(add_activity):
            tid = all_task_ids[(max(0, add_tasks) + n) % len(all_task_ids)]
            activities.append(TaskActivity(
                id=activity_start + n, task_pk=tid, task_id=tid, workspace_id=14,
                user_id=1, actor_id=1, source="api", action="created", field="",
                old_value="", new_value=f"Scale task {n}",
                created_at=utc(2025, 1, 1, 0, 1, n % 60),
            ))
        TaskActivity.objects.bulk_create(activities, batch_size=2000)
    add_sessions = max(0, target - have_sessions)
    if add_sessions:
        sessions = []
        for n in range(add_sessions):
            key = hashlib.sha256(f"scale-session-{n}".encode()).hexdigest()[:40]
            sessions.append(Session(
                session_key=key,
                session_data='{"_auth_user_id":"1","_auth_user_backend":"django.contrib.auth.backends.ModelBackend"}',
                expire_date=utc(2030, 1, 1),
            ))
        Session.objects.bulk_create(sessions, batch_size=2000)
    with connection.cursor() as cur:
        checks = [
            ("tasks_task", "id", target),
            ("tasks_taskcomment", "id", target),
            ("tasks_taskactivity", "id", target),
        ]
        for table, col, _ in checks:
            cur.execute(f'SELECT COALESCE(MAX("{col}"), 0) FROM "{table}"')
            max_id = int(cur.fetchone()[0])
            cur.execute("SELECT pg_get_serial_sequence(%s, %s)", [table, col])
            seq = cur.fetchone()[0]
            if seq:
                cur.execute("SELECT setval(%s, %s, true)", [seq, max_id])
    print(json.dumps({
        "ok": True, "tasks": Task.objects.count(),
        "comments": TaskComment.objects.count(),
        "activity": TaskActivity.objects.count(),
        "sessions": Session.objects.count(),
        "added_tasks": add_tasks,
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
