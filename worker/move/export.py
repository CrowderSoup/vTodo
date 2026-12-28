#!/usr/bin/env python3
"""Exports vTodo's Django database rows to a repeatable JSON/SHA-256 dump for the one object.

Read-only on the source database. No production connection values are stored here; run with the
vTodo Django environment (the same settings the app uses) and DATABASE_URL for the source.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # vTodo-blood
sys.path.insert(0, str(ROOT))

UUID_COLUMNS = {
    ("attachments_attachment", "file_id"),
    ("oauth2_provider_idtoken", "jti"),
    ("oauth2_provider_refreshtoken", "token_family"),
}

# Columns whose SQLite/Postgres raw strings are timestamps, not user text. Model fields cover
# most tables; these are the non-model Django/allauth/DOT tables.
EXTRA_DATETIME = {
    ("django_migrations", "applied"),
    ("django_session", "expire_date"),
    ("oauth2_provider_accesstoken", "expires"),
    ("oauth2_provider_accesstoken", "created"),
    ("oauth2_provider_accesstoken", "updated"),
    ("oauth2_provider_application", "created"),
    ("oauth2_provider_application", "updated"),
    ("oauth2_provider_application", "cimd_expires_at"),
    ("oauth2_provider_devicegrant", "expires"),
    ("oauth2_provider_devicegrant", "last_checked"),
    ("oauth2_provider_grant", "expires"),
    ("oauth2_provider_grant", "created"),
    ("oauth2_provider_grant", "updated"),
    ("oauth2_provider_idtoken", "expires"),
    ("oauth2_provider_idtoken", "created"),
    ("oauth2_provider_idtoken", "updated"),
    ("oauth2_provider_refreshtoken", "created"),
    ("oauth2_provider_refreshtoken", "updated"),
    ("oauth2_provider_refreshtoken", "revoked"),
    ("socialaccount_socialaccount", "last_login"),
    ("socialaccount_socialaccount", "date_joined"),
    ("socialaccount_socialtoken", "expires_at"),
    ("account_emailconfirmation", "created"),
    ("account_emailconfirmation", "sent"),
    ("django_content_type", None),
    ("auth_permission", None),
    ("auth_group", None),
}

TS_RE = re.compile(r"^(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)?$")


# Tables that only the live database still has. Any other unknown table stops the move.
NOT_MOVED = {
    "indieauth_indieauthidentity": "first sign-in method, replaced by Google in March 2026 (a9be9b2); nothing reads it. It stays in the old database.",
}


def norm_datetime(v):
    if isinstance(v, dt.datetime):
        if v.tzinfo is None:
            v = v.replace(tzinfo=dt.timezone.utc)
        else:
            v = v.astimezone(dt.timezone.utc)
        return v.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    if isinstance(v, str):
        m = TS_RE.match(v)
        if m:
            date, clock, frac, off = m.groups()
            micro = (frac or "").ljust(6, "0")[:6]
            base = f"{date}T{clock}.{micro}"
            if off and off not in ("Z",):
                # offset-aware source string -> UTC
                sign = 1 if off[0] == "+" else -1
                hh, mm = int(off[1:3]), int(off[4:6])
                t = dt.datetime.fromisoformat(f"{base}{off}")
                t = t.astimezone(dt.timezone.utc)
                return t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            return base + "Z"
    return v


def norm_uuid(v):
    if isinstance(v, uuid.UUID):
        return str(v).lower()
    if isinstance(v, bytes) and len(v) == 16:
        return str(uuid.UUID(bytes=v)).lower()
    if isinstance(v, str):
        s = v.lower()
        if re.fullmatch(r"[0-9a-f]{32}", s):
            return f"{s[0:8]}-{s[8:12]}-{s[12:16]}-{s[16:20]}-{s[20:32]}"
        try:
            return str(uuid.UUID(s)).lower()
        except ValueError:
            return s
    return v


def normalize(table, col, v, json_cols, temp_cols):
    if v is None:
        return None
    if (table, col) in UUID_COLUMNS:
        return norm_uuid(v)
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, dt.datetime):
        return norm_datetime(v)
    if isinstance(v, dt.date) and not isinstance(v, dt.datetime):
        return v.isoformat()
    if isinstance(v, dt.time):
        return v.isoformat()
    if (table, col) in temp_cols:
        return norm_datetime(v)
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    if isinstance(v, (bytes, bytearray, memoryview)):
        import base64
        return {"$b": base64.b64encode(bytes(v)).decode("ascii")}
    return v


def canon_cell(v):
    if v is None:
        return b"n;"
    if isinstance(v, bool):
        v = 1 if v else 0
    if isinstance(v, int):
        return f"i{v};".encode()
    if isinstance(v, float):
        return f"r{repr(v)};".encode()
    if isinstance(v, str):
        b = v.encode("utf-8")
        return b"s" + str(len(b)).encode() + b":" + b + b";"
    if isinstance(v, dict) and "$b" in v:
        import base64
        b = base64.b64decode(v["$b"])
        return b"b" + str(len(b)).encode() + b":" + b + b";"
    raise TypeError(f"cannot canonicalize {type(v)}")


def row_hash(cells):
    h = hashlib.sha256()
    for c in cells:
        h.update(canon_cell(c))
    return h.hexdigest()


def pk_text(v):
    if v is None:
        return ""
    return str(v)


def target_schema():
    """Read table columns, primary keys and FK edges from the reviewed schema SQL."""
    sql = (Path(__file__).resolve().parents[1] / "migrations" / "0001_t01_init.sql").read_text()
    tables = {}
    edges = {}
    for stmt in sql.split(";"):
        s = stmt.strip()
        m = re.match(r'CREATE TABLE "([^"]+)" \((.*)\)$', s, re.S)
        if not m:
            continue
        name = m.group(1)
        body = m.group(2)
        parts = []
        depth = 0
        start = 0
        quote = False
        for i, c in enumerate(body):
            if c == '"':
                quote = not quote
            if quote:
                continue
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            elif c == "," and depth == 0:
                parts.append(body[start:i].strip())
                start = i + 1
        parts.append(body[start:].strip())
        cols = []
        pk = None
        auto = False
        refs = []
        self_refs = {}
        for part in parts:
            cm = re.match(r'"([^"]+)"', part)
            if not cm:
                continue
            col = cm.group(1)
            cols.append(col)
            if re.search(r"PRIMARY KEY", part, re.I):
                pk = col
                if re.search(r"AUTOINCREMENT", part, re.I):
                    auto = True
            rm = re.search(r'REFERENCES "([^"]+)"', part)
            if rm:
                if rm.group(1) == name:
                    self_refs[col] = rm.group(1)
                else:
                    refs.append(rm.group(1))
        tables[name] = {"columns": cols, "pk": pk, "auto": auto, "self_refs": self_refs}
        edges[name] = sorted(set(refs))
    # Include tables with no outgoing edges (isolated) for loading.
    order = topo_groups(tables.keys(), edges)
    return tables, order


def quote_qualified(name):
    """Quote each identifier of a possibly schema-qualified sequence name."""
    parts = []
    cur = []
    quoted = False
    i = 0
    while i < len(name):
        c = name[i]
        if c == '"':
            if quoted and i + 1 < len(name) and name[i + 1] == '"':
                cur.append('"')
                i += 1
            else:
                quoted = not quoted
        elif c == "." and not quoted:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    parts.append("".join(cur))
    return ".".join('"' + p.replace('"', '""') + '"' for p in parts)


def table_sequence(connection, cursor, table, pk, columns, auto):
    if not auto:
        return None
    if connection.vendor == "postgresql":
        cursor.execute("SELECT pg_get_serial_sequence(%s, 'id')", [table])
        row = cursor.fetchone()
        seq = row[0] if row else None
        if seq:
            quoted = quote_qualified(seq)
            cursor.execute(f"SELECT last_value, is_called FROM {quoted}")
            lv, called = cursor.fetchone()
            cursor.execute(f'SELECT COALESCE(MAX("{pk}"), 0) FROM "{table}"')
            max_id = int(cursor.fetchone()[0] or 0)
            if (int(lv) if called else int(lv) - 1) < max_id:
                # A row that was made with a fixed id (Django's one row of settings) doesn't move the counter.
                return {"last_value": str(max_id), "is_called": True}
            return {"last_value": str(int(lv)), "is_called": bool(called)}
    elif connection.vendor == "sqlite":
        try:
            cursor.execute("SELECT seq FROM sqlite_sequence WHERE name = %s", [table])
            row = cursor.fetchone()
        except Exception:
            row = None
        if row is not None:
            return {"last_value": str(int(row[0])), "is_called": True}
    # Fallback for a table whose sequence was never touched: next id max+1.
    cursor.execute(f'SELECT COALESCE(MAX("{pk}"), 0) FROM "{table}"')
    max_id = int(cursor.fetchone()[0] or 0)
    return {"last_value": str(max_id), "is_called": True}


def topo_groups(names, edges):
    """Kahn topological order, returning singleton groups (SQLite FK cycles are kept in sorted order
    and loaded by the loader's transaction; the reviewed dump has none in the fixture)."""
    names = sorted(names)
    indeg = {n: 0 for n in names}
    dependents = {n: [] for n in names}
    for n in names:
        for p in edges.get(n, []):
            if p in indeg:
                dependents[p].append(n)
                indeg[n] += 1
    ready = sorted([n for n in names if indeg[n] == 0])
    out = []
    while ready:
        n = ready.pop(0)
        out.append([n])
        for d in sorted(dependents[n]):
            indeg[d] -= 1
            if indeg[d] == 0:
                ready.append(d)
                ready.sort()
    if len(out) != len(names):
        remaining = [n for n in names if not any(n in g for g in out)]
        out.append(remaining)  # cycle: load together in one unit
    return out


def snapshot_connection(connection):
    """Read all old-database tables on an existing connection (also inside its transaction).

    Returns normalized row lists in the same shape verify needs, without writing files or
    calling any subprocess. Port-only tables are skipped.
    """
    from django.apps import apps
    json_cols = set()
    temp_cols = set(EXTRA_DATETIME)
    for model in apps.get_models(include_auto_created=True):
        table = model._meta.db_table
        for field in model._meta.local_fields:
            col = field.column
            cls = field.__class__.__name__
            if cls == "JSONField":
                json_cols.add((table, col))
            if cls in ("DateTimeField", "DateField", "TimeField"):
                temp_cols.add((table, col))
    target, order = target_schema()
    new_tables = {"auth_account_links", "request_receipts"}
    out = []
    with connection.cursor() as cursor:
        source_tables = set(connection.introspection.table_names(cursor))
        missing = sorted(set(target) - source_tables - new_tables)
        if missing:
            raise RuntimeError(f"source DB lacks tables: {', '.join(missing)}")
        extra_tables = sorted(source_tables - set(target) - set(NOT_MOVED))
        if extra_tables:
            raise RuntimeError(f"source DB has unexpected tables: {', '.join(extra_tables)}")
        for group in order:
            for tname in group:
                if tname in new_tables:
                    continue
                info = target[tname]
                cols = info["columns"]
                pk = info["pk"]
                src_cols = [d.name for d in connection.introspection.get_table_description(cursor, tname)]
                if set(src_cols) != set(cols):
                    raise RuntimeError(f"column mismatch for {tname}: source={src_cols} target={cols}")
                sel = ", ".join(f'"{c}"' for c in cols)
                cursor.execute(f'SELECT {sel} FROM "{tname}" ORDER BY "{pk}"')
                rows = []
                while True:
                    batch = cursor.fetchmany(500)
                    if not batch:
                        break
                    for raw in batch:
                        rows.append([normalize(tname, cols[i], raw[i], json_cols, temp_cols) for i in range(len(cols))])
                seq = table_sequence(connection, cursor, tname, pk, cols, info.get("auto", False))
                out.append({"name": tname, "pk": pk, "columns": cols, "rows": rows, "sequence": seq})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    tables_dir = out / "tables"
    tables_dir.mkdir(exist_ok=True)

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    os.environ.setdefault("DB_POOL", "False")  # one connection is enough; the pool's threads hold up the exit by 20 s
    # Move export is a one-shot CLI; avoid psycopg pool shutdown threads taking ~20s at exit.
    os.environ.setdefault("DB_POOL", "False")
    import django
    django.setup()
    from django.apps import apps
    from django.db import connection

    json_cols = set()
    temp_cols = set(EXTRA_DATETIME)
    for model in apps.get_models(include_auto_created=True):
        table = model._meta.db_table
        for field in model._meta.local_fields:
            col = field.column
            cls = field.__class__.__name__
            if cls == "JSONField":
                json_cols.add((table, col))
            if cls in ("DateTimeField", "DateField", "TimeField"):
                temp_cols.add((table, col))

    target, order = target_schema()
    with connection.cursor() as cursor:
        source_tables = set(connection.introspection.table_names(cursor))
        missing = sorted(set(target) - source_tables - {"auth_account_links", "request_receipts"})
        if missing:
            raise SystemExit(f"source DB lacks tables: {', '.join(missing)}")
        extra_tables = sorted(source_tables - set(target) - set(NOT_MOVED))
        if extra_tables:
            raise SystemExit(f"source DB has unexpected tables: {', '.join(extra_tables)}")

        new_tables = {"auth_account_links", "request_receipts"}
        source_order = []
        for g in order:
            gg = [t for t in g if t not in new_tables]
            if gg:
                source_order.append(gg)
        source_order.append(["auth_account_links"])
        source_order.append(["request_receipts"])
        manifest_tables = []
        total_rows = 0
        for tname in [t for g in source_order for t in g]:
            if tname in new_tables:
                seq = {"last_value": "1", "is_called": False} if tname == "auth_account_links" else None
                manifest_tables.append({"name": tname, "pk": target[tname]["pk"], "columns": target[tname]["columns"], "count": 0, "rows": [], "sequence": seq})
                continue
            info = target[tname]
            cols = info["columns"]
            pk = info["pk"]
            # Use target column order in SELECT (identical to Django's); verify source columns too.
            src_cols = [d.name for d in connection.introspection.get_table_description(cursor, tname)]
            if set(src_cols) != set(cols):
                raise SystemExit(f"column mismatch for {tname}: source={src_cols} target={cols}")
            sel = ", ".join(f'"{c}"' for c in cols)
            order_by = f'"{pk}"'
            rows = []
            cursor.execute(f'SELECT {sel} FROM "{tname}" ORDER BY {order_by}')
            while True:
                batch = cursor.fetchmany(500)
                if not batch:
                    break
                for raw in batch:
                    vals = [normalize(tname, cols[i], raw[i], json_cols, temp_cols) for i in range(len(cols))]
                    rows.append(vals)
            self_refs = info.get("self_refs", {})
            if self_refs:
                # Parent rows before children within a table (users_user.parent_id, etc.),
                # so loading in small repeatable batches never references an unloaded parent.
                ref_col, ref_table = next(iter(self_refs.items()))
                pid_i = cols.index(pk)
                ref_i = cols.index(ref_col)
                by_pk = {pk_text(r[pid_i]): r for r in rows}
                emitted = set()
                ordered = []
                remaining = list(rows)
                while remaining:
                    progressed = False
                    rest = []
                    for r in remaining:
                        par = r[ref_i]
                        if par is None or pk_text(par) in emitted or pk_text(par) not in by_pk:
                            ordered.append(r)
                            emitted.add(pk_text(r[pid_i]))
                            progressed = True
                        else:
                            rest.append(r)
                    remaining = rest
                    if not progressed:
                        ordered.extend(remaining)  # referential cycle: let the loader defer to verify
                        break
                rows = ordered
            row_manifest = []
            with (tables_dir / f"{tname}.jsonl").open("w", encoding="utf-8") as fh:
                pk_i = cols.index(pk)
                for vals in rows:
                    fh.write(json.dumps(vals, ensure_ascii=False, separators=(",", ":")) + "\n")
                    row_manifest.append([pk_text(vals[pk_i]), row_hash(vals)])
            seq = table_sequence(connection, cursor, tname, pk, cols, info.get("auto", False))
            total_rows += len(rows)
            manifest_tables.append({
                "name": tname,
                "pk": pk,
                "columns": cols,
                "count": len(rows),
                "rows": row_manifest,
                "sequence": seq,
            })
    manifest = {
        "format": "vtodo-move-v1",
        "source": connection.vendor,
        "tables": manifest_tables,
        "order": source_order,
        "total_rows": total_rows,
    }
    mbytes = json.dumps(manifest, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    manifest_hash = hashlib.sha256(mbytes).hexdigest()
    manifest["sha256"] = manifest_hash
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"export: {len(manifest_tables)} tables, {total_rows} rows, sha256={manifest_hash} -> {out}")


if __name__ == "__main__":
    main()
