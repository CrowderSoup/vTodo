#!/usr/bin/env python3
"""Move the WHOLE new object state back to the old Django Postgres database.

The app must be closed first (503). Refuses otherwise. Writes in one Postgres
transaction: rows added/changed in the new app are inserted/updated, rows removed
there are deleted, and every old sequence is set from the object's own sequence.
Never touches the new tables auth_account_links/request_receipts (the old schema
does not have them) and skips port-only django_session keys longer than 40 chars.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))  # Django's settings; without it the command in WINDOW-1.md stops at once
sys.path.insert(0, str(HERE))
import obj  # noqa: E402

NEW_TABLES = {"auth_account_links", "request_receipts"}


class BackVerifyFailed(Exception):
    def __init__(self, result):
        self.result = result
        super().__init__(f"back verification failed: {result['problem_count']} problem(s)")


def pk_text(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "1" if v else "0"
    return str(v)


def order_self(rows, cols, self_refs):
    if not self_refs:
        return rows
    ref_col = next(iter(self_refs))
    if ref_col not in cols:
        return rows
    pk_i = 0  # target schema always puts id first for self-ref tables
    ref_i = cols.index(ref_col)
    done = set()
    out = []
    remaining = list(rows)
    while remaining:
        rest = []
        progressed = False
        for r in remaining:
            par = r[ref_i]
            pk = pk_text(r[pk_i])
            if par is None or pk_text(par) in done:
                out.append(r)
                done.add(pk)
                progressed = True
            else:
                rest.append(r)
        if not progressed:
            out.extend(rest)
            break
        remaining = rest
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--token", default="")
    ap.add_argument("--token-file", default="")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--no-verify", action="store_true")
    args = ap.parse_args()
    token = args.token or (Path(args.token_file).expanduser().read_text().strip() if args.token_file else "")
    if not token:
        raise SystemExit("a loader token is required (--token or --token-file)")

    st = obj.state(args.url, token)
    if st.get("open"):
        raise SystemExit("back refused: close the new app first (it is still open)")
    if not st.get("ever_opened"):
        raise SystemExit("back refused: the new app has never been opened")
    # Read the whole object state before opening any DB transaction.
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.db import connection, transaction
    import export as exp
    target, groups = exp.target_schema()
    old_tables = [t for t in target if t not in NEW_TABLES]
    flat = [t for g in groups for t in g if t in old_tables]
    seen = set(flat)
    for t in old_tables:
        if t not in seen:
            flat.append(t)
    kinds = {}
    with connection.cursor() as cur:
        cur.execute("SELECT table_name, column_name, udt_name FROM information_schema.columns WHERE table_schema = 'public'")
        for tbl, col, udt in cur.fetchall():
            kinds.setdefault(tbl, {})[col] = udt
    obj_rows = {}
    obj_seqs = obj.sequences(args.url, token)
    for t in old_tables:
        cols = target[t]["columns"]
        _, rows = obj.dump_table(args.url, token, t)
        if t == "django_session":
            key_i = cols.index("session_key")
            rows = [r for r in rows if len(str(r[key_i])) <= 40]
        rows = order_self(rows, cols, target[t].get("self_refs", {}))
        obj_rows[t] = rows
    skipped_new = {}
    for t in NEW_TABLES:
        _, rows = obj.dump_table(args.url, token, t)
        if rows:
            skipped_new[t] = len(rows)

    def cast_sql(table, col, val):
        udt = kinds.get(table, {}).get(col, "text")
        if udt == "bool":
            return "%s", (None if val is None else bool(int(val)))
        if udt in ("jsonb", "json"):
            return "%s::" + udt, (None if val is None else (val if isinstance(val, str) else json.dumps(val, ensure_ascii=False, separators=(",", ":"))))
        if udt == "uuid":
            return "%s::uuid", val
        if udt == "timestamptz":
            return "%s::timestamptz", val
        if udt == "timestamp":
            return "%s::timestamp", val
        if udt == "date":
            return "%s::date", val
        if udt == "time":
            return "%s::time", val
        if udt == "bytea":
            import base64
            if isinstance(val, dict) and "$b" in val:
                val = base64.b64decode(val["$b"])
            return "%s::bytea", val
        return "%s", val

    with connection.cursor() as cur:
        old_keys = {}
        for t in old_tables:
            pk = target[t]["pk"]
            cur.execute(f'SELECT CAST("{pk}" AS TEXT) FROM "{t}"')
            old_keys[t] = {r[0] for r in cur.fetchall()}
    deletes = {}
    inserts = {}
    updates = {}
    for t in old_tables:
        pk = target[t]["pk"]
        cols = target[t]["columns"]
        pi = cols.index(pk)
        new_keys = {pk_text(r[pi]) for r in obj_rows[t]}
        deletes[t] = sorted(old_keys[t] - new_keys)
        inserts[t] = [r for r in obj_rows[t] if pk_text(r[pi]) not in old_keys[t]]
        updates[t] = [r for r in obj_rows[t] if pk_text(r[pi]) in old_keys[t]]
    plan = {
        "step": "back",
        "dry_run": not args.apply,
        "tables": len(old_tables),
        "rows_insert": sum(len(v) for v in inserts.values()),
        "rows_update": sum(len(v) for v in updates.values()),
        "rows_delete": sum(len(v) for v in deletes.values()),
        "sequences": sum(1 for t in old_tables if target[t].get("auto")),
        "skipped_new_tables": skipped_new,
    }
    if not args.apply:
        print(json.dumps(plan, separators=(",", ":")))
        return 0

    quote = connection.ops.quote_name
    verified = None
    try:
        with transaction.atomic():
            with connection.cursor() as cur:
                for t in reversed(flat):
                    pk = target[t]["pk"]
                    for key in deletes[t]:
                        cur.execute(f'DELETE FROM {quote(t)} WHERE {quote(pk)} = %s', [key])
                for t in flat:
                    pk = target[t]["pk"]
                    cols = target[t]["columns"]
                    placeholders = []
                    for c in cols:
                        ph, _ = cast_sql(t, c, None)
                        placeholders.append(ph)
                    updates_sql = ", ".join(f'{quote(c)} = EXCLUDED.{quote(c)}' for c in cols if c != pk)
                    action = f'DO UPDATE SET {updates_sql}' if updates_sql else "DO NOTHING"
                    sql = f'INSERT INTO {quote(t)} ({", ".join(quote(c) for c in cols)}) VALUES ({", ".join(placeholders)}) ON CONFLICT ({quote(pk)}) {action}'
                    for row in inserts[t] + updates[t]:
                        params = []
                        for i, c in enumerate(cols):
                            _, val = cast_sql(t, c, row[i])
                            params.append(val)
                        cur.execute(sql, params)
                for t in old_tables:
                    if not target[t].get("auto"):
                        continue
                    cur.execute("SELECT pg_get_serial_sequence(%s, 'id')", [t])
                    row = cur.fetchone()
                    if not row or not row[0]:
                        continue
                    seq_name = row[0]
                    val = obj_seqs.get(t, 0)
                    if val >= 1:
                        cur.execute("SELECT setval(%s::regclass, %s, true)", [seq_name, val])
                    else:
                        cur.execute("SELECT setval(%s::regclass, 1, false)", [seq_name])

            if not args.no_verify:
                import verify
                verified = verify.run_verify(args.url, token, old_only=True, allow_new_sessions=True, quiet=True, connection=connection)
                if not verified["ok"]:
                    for p in verified["problems"]:
                        print("back verify: " + p, file=sys.stderr)
                    raise BackVerifyFailed(verified)
    except BackVerifyFailed as e:
        raise SystemExit(str(e))
    if verified is not None:
        plan["verified_rows"] = verified["rows"]
        plan["verified_tables"] = verified["tables"]
        plan["verified_sequences"] = verified["sequences"]
    plan["dry_run"] = False
    print(json.dumps(plan, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
