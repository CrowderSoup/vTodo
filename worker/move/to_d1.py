#!/usr/bin/env python3
"""Moves vTodo from its Durable Object to D1. It closes the app, copies every table into the empty database, and compares every
row. The object keeps all it has. After that the new Worker is deployed, or the old one opened again (--reopen).

    LOADER_TOKEN=... python3 worker/move/to_d1.py --url https://todo.crowder.cloud --d1 DATABASE_ID
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

from vtodo import GONE, Database, VTodo, common


# These begin empty.
NEW = {"jobs", "tries", "vtodo_sure"}


def ask(url, route, body=None):
    """One of the old Worker's routes for loading and dumping."""
    headers = {"content-type": "application/json", "x-loader-token": os.environ["LOADER_TOKEN"], "user-agent": "vtodo-move/1"}
    request = urllib.request.Request(f"{url}/_load/{route}", None if body is None else json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(request, timeout=120) as r:
            said = json.load(r)
    except urllib.error.HTTPError as e:
        raise common.RestoreError(f"{route}: HTTP {e.code} {e.read(300).decode(errors='replace')}")
    if not said.get("ok"):
        raise common.RestoreError(f"{route}: {said}")
    return said


def rows_of(url, table):
    rows, after = [], ""
    while True:
        page = ask(url, "dump", {"table": table, "after": after, "limit": 2000})
        rows += [dict(zip(page["columns"], r)) for r in page["rows"]]
        if page["done"]:
            return rows
        after = page["next_after"]


def move(url, to):
    if not ask(url, "state")["closed"]:
        raise common.RestoreError("the old app is still open")
    # Kept answers are of no use after ten minutes.
    rows = {t: [] if t == "request_receipts" else rows_of(url, t) for t in to.tables if t not in NEW}
    sequences = {s["name"]: int(s["seq"]) for s in ask(url, "sequences")["sequences"] if s["name"] in rows}
    print(f"copying {sum(map(len, rows.values()))} rows of {len(rows)} tables", flush=True)
    print("left behind, because nothing reads them:", {t: len(rows_of(url, t)) for t in sorted(GONE)}, flush=True)
    to.refuse_unless_empty(rows)
    to.load(rows, sequences)
    return to.differences(rows, sequences)


def main():
    p = argparse.ArgumentParser(description="vTodo from its Durable Object to D1", allow_abbrev=False)
    p.add_argument("--url", required=True)
    p.add_argument("--d1", required=True)
    p.add_argument("--local", help="for a rehearsal: the folder of a database on this computer")
    p.add_argument("--reopen", action="store_true", help="only open the old app again")
    a = p.parse_args()
    if a.reopen:
        return print(ask(a.url, "reopen", {}))

    to = Database(VTodo(), a.d1, a.local)
    to.refuse_unless_empty({})  # Before anybody notices anything.
    print(ask(a.url, "close", {}), flush=True)
    try:
        wrong = move(a.url, to)
    except (common.RestoreError, OSError) as e:
        wrong = [str(e)]
    if wrong:
        sys.exit("NOT MOVED. Open the old app again with --reopen.\n  " + "\n  ".join(wrong[:50]))
    print("MOVED: every row and sequence is the same. Deploy the new Worker now, or open the old app again with --reopen.")


if __name__ == "__main__":
    try:
        main()
    except common.RestoreError as e:
        sys.exit(f"to_d1: {e}")
