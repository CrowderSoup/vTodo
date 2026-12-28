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


class BackBaselineFailed(Exception):
    pass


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
    baselines = obj.back_baseline(args.url, token)
    if not isinstance(baselines, dict):
        raise SystemExit("back refused: the new app has no move snapshot baseline; load the move with the updated load.py first")
    for slot_name in ("complete", "pending"):
        b = baselines.get(slot_name)
        if b is not None and (not isinstance(b, dict) or not isinstance(b.get("tables"), dict)):
            raise SystemExit(f"back refused: the move snapshot {slot_name} baseline has an unexpected shape")
    if baselines.get("complete") is None and baselines.get("pending") is None:
        raise SystemExit("back refused: the new app has no move snapshot baseline; load the move with the updated load.py first")
    # Read the whole object state before opening any DB transaction.
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    os.environ.setdefault("DB_POOL", "False")  # one connection is enough; the pool's threads hold up the exit by 20 s
    import django
    django.setup()
    from django.db import connection, transaction
    import export as exp
    import verify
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
    from django.apps import apps
    json_cols = set()
    temp_cols = set(exp.EXTRA_DATETIME)
    for model in apps.get_models(include_auto_created=True):
        table = model._meta.db_table
        for field in model._meta.local_fields:
            col = field.column
            cls = field.__class__.__name__
            if cls == "JSONField":
                json_cols.add((table, col))
            if cls in ("DateTimeField", "DateField", "TimeField"):
                temp_cols.add((table, col))

    def row_digest(table, cols, row):
        cells = [exp.normalize(table, cols[i], row[i], json_cols, temp_cols) for i in range(len(cols))]
        return exp.row_hash(cells)
    obj_rows = {}
    obj_seqs = obj.sequences(args.url, token)
    obj_hashes = {}
    for t in old_tables:
        cols = target[t]["columns"]
        pk = target[t]["pk"]
        pi = cols.index(pk)
        _, rows = obj.dump_table(args.url, token, t)
        if t == "django_session":
            key_i = cols.index("session_key")
            rows = [r for r in rows if len(str(r[key_i])) <= 40]
        rows = order_self(rows, cols, target[t].get("self_refs", {}))
        obj_rows[t] = rows
        obj_hashes[t] = {pk_text(r[pi]): row_digest(t, cols, r) for r in rows}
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

    old_snapshot = exp.snapshot_connection(connection)
    old_rows = {t["name"]: t["rows"] for t in old_snapshot}
    old_keys = {}
    old_hashes = {}
    old_row_nums = {}
    old_values = {}
    for t in old_tables:
        cols = target[t]["columns"]
        pk = target[t]["pk"]
        pi = cols.index(pk)
        rows = old_rows.get(t, [])
        omap = {}
        onums = {}
        ovals = {}
        for row_no, r in enumerate(rows, 1):
            k = pk_text(r[pi])
            omap[k] = exp.row_hash(r)
            onums[k] = row_no
            ovals[k] = r
        old_keys[t] = set(omap)
        old_hashes[t] = omap
        old_row_nums[t] = onums
        old_values[t] = ovals

    def conflicts_against(candidate):
        if candidate is None:
            return None
        tabs = candidate.get("tables")
        if not isinstance(tabs, dict):
            return None
        changed = []
        for t in old_tables:
            pairs = tabs.get(t)
            if not isinstance(pairs, list):
                return None
            bmap = {str(p): str(h) for p, h in pairs}
            omap = old_hashes[t]
            bnums = {k: i + 1 for i, k in enumerate(sorted(bmap))}
            for k in sorted(set(bmap) | set(omap)):
                if omap.get(k) != bmap.get(k):
                    changed.append((t, old_row_nums[t].get(k, bnums.get(k))))
        return changed

    complete_conf = conflicts_against(baselines.get("complete"))
    pending_conf = conflicts_against(baselines.get("pending"))
    if complete_conf is not None and len(complete_conf) == 0:
        old_changed = []
    elif pending_conf is not None and len(pending_conf) == 0:
        old_changed = []
    else:
        old_changed = pending_conf if pending_conf is not None else (complete_conf or [])
    if old_changed:
        for t, row_no in old_changed:
            print(f"CONFLICT {t} row {row_no}", file=sys.stderr)
        print("back refused: the old database changed since the move snapshot or last way back; nothing written", file=sys.stderr)
        raise SystemExit(2)
    def same_row(a, b):
        return len(a) == len(b) and all(verify.cmp_cell(x) == verify.cmp_cell(y) for x, y in zip(a, b))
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
        updates[t] = [r for r in obj_rows[t]
                      if pk_text(r[pi]) in old_keys[t]
                      and obj_hashes[t][pk_text(r[pi])] != old_hashes[t][pk_text(r[pi])]
                      and not same_row(r, old_values[t][pk_text(r[pi])])]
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
    new_baseline = None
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
            final_snapshot = exp.snapshot_connection(connection)
            new_baseline = {"tables": {}}
            for item in final_snapshot:
                t = item["name"]
                if t not in old_tables:
                    continue
                cols = target[t]["columns"]
                pk = target[t]["pk"]
                pi = cols.index(pk)
                new_baseline["tables"][t] = [[pk_text(r[pi]), exp.row_hash(r)] for r in item["rows"]]
            try:
                obj.put_back_baseline(args.url, token, new_baseline, "pending")
            except Exception as e:
                raise BackBaselineFailed(str(e))
    except BackVerifyFailed as e:
        raise SystemExit(str(e))
    except BackBaselineFailed as e:
        raise SystemExit(f"back refused: pending baseline could not be saved; transaction rolled back: {e}")
    if os.environ.get("VTODO_TEST_CUT_BEFORE_PROMOTE") == "1":
        print("cut after Postgres commit before baseline promotion (test)", file=sys.stderr)
        raise SystemExit(3)
    try:
        obj.promote_back_baseline(args.url, token)
    except Exception as e:
        raise SystemExit(f"back applied and verified, pending baseline kept; promoting it failed: {e}")
    if verified is not None:
        plan["verified_rows"] = verified["rows"]
        plan["verified_tables"] = verified["tables"]
        plan["verified_sequences"] = verified["sequences"]
    plan["dry_run"] = False
    print(json.dumps(plan, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
