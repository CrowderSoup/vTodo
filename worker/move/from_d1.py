#!/usr/bin/env python3
"""The way back: what is in D1 now goes to the version of vTodo from before the move, with its Durable Object. README.md here has
the steps. D1 keeps all it has.

    LOADER_TOKEN=... python3 worker/move/from_d1.py --old FOLDER/worker --url https://todo.crowder.cloud --d1 DATABASE_ID
"""
import argparse
import importlib.util
import sys
import time

from vtodo import Database, VTodo, common


def old_version(folder):
    """The old version's own restore tool. It knows its tables, and how to load its object."""
    spec = importlib.util.spec_from_file_location("old_vtodo", f"{folder}/move/restore.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rows_of(d1, columns):
    """The rows of every table that the old version has. Kept answers are of no use after ten minutes."""
    there = {n for _, n in d1.schema()} - {"request_receipts"}
    return {t: [dict(zip(cols, map(common.plain, r))) for r in d1.read(t, cols)] if t in there else [] for t, cols in columns.items()}


def move(d1, old, url):
    app = old.VTodo("", "")
    app.schema, groups = old.target_schema()
    app.table_order = [t for group in groups for t in group]
    app.backup_run = app.manifest_sha = f"from-d1-{int(time.time())}"
    d1.key = {t: [app.schema[t]["pk"] or "rowid"] for t in app.schema}

    to = old.Object(url, app)
    to.refuse_unless_empty({t: [] for t in app.table_order})
    d1.sql("UPDATE jobs SET due = 99999999999")  # The new Worker still runs, and would go on by itself.
    rows = rows_of(d1, to.columns)
    last = dict(d1.sql("SELECT name, seq FROM sqlite_sequence"))
    sequences = {t: last.get(t, 0) for t in rows if app.schema[t]["auto"]}
    print(f"copying {sum(map(len, rows.values()))} rows of {len(rows)} tables", flush=True)
    to.load(rows, sequences)
    # Read again, so that a change made meanwhile is noticed too.
    wrong = to.differences(rows_of(d1, to.columns), sequences)
    if wrong:
        raise common.RestoreError("NOT THE SAME, and not opened:\n  " + "\n  ".join(wrong[:50]))
    to.open({})


def main():
    p = argparse.ArgumentParser(description="vTodo from D1 back to its Durable Object", allow_abbrev=False)
    p.add_argument("--old", required=True, help="the worker folder of the old version")
    p.add_argument("--url", required=True)
    p.add_argument("--d1", required=True)
    p.add_argument("--local", help="for a rehearsal: the folder of a database on this computer")
    a = p.parse_args()
    move(Database(VTodo(), a.d1, a.local), old_version(a.old), a.url)
    print("BACK: every row and sequence is the same, and the old version is open.")


if __name__ == "__main__":
    try:
        main()
    except (common.RestoreError, common.S3Error, OSError) as e:
        sys.exit(f"from_d1: {e}")
