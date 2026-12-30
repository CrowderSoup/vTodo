#!/usr/bin/env python3
"""vTodo back from the backup alone, into a new, empty Worker object and bucket. The form,
the runbook and what it checks are in vSuite-blood/common/backup/README.md, "Restoring an
app to Cloudflare". This app loads through the Worker's own protected /_load/* routes.

    LOADER_TOKEN=... python3 worker/move/restore.py --backup FOLDER \
        --target worker=https://ADDRESS,bucket=NAME [--identity KEY]
"""
import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
WORKER = os.path.dirname(HERE)
ROOT = os.path.dirname(WORKER)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(ROOT), "vSuite-blood", "common", "backup"))
import restore
import backup as common_backup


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


class Object:
    """The app's one Durable Object, through the load routes of its Worker."""

    def __init__(self, url, app):
        self.url, self.app = url.rstrip("/"), app
        self.columns = {}
        self.key = (os.environ.get("LOADER_TOKEN") or os.environ.get("LOAD_KEY") or "").strip()
        if not self.key:
            raise restore.RestoreError("LOADER_TOKEN isn't set: the new Worker's own loader token")

    def call(self, path, body=None, method="POST", allow_gzip=False):
        def once():
            data = None if body is None else json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            headers = {"x-loader-token": self.key, "user-agent": "vtodo-move/1"}
            if data is not None:
                headers["content-type"] = "application/json"
            req = urllib.request.Request(f"{self.url}/_load/{path}", data=data, method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=300) as r:
                    raw, status = r.read(), r.status
            except urllib.error.HTTPError as e:
                raw, status = e.read(), e.code
            if raw[:2] == b"\x1f\x8b":
                import gzip
                raw = gzip.decompress(raw)
            text = raw.decode("utf-8", "replace")
            try:
                said = json.loads(text)
            except ValueError:
                said = None
            if status >= 500:
                raise restore.S3Error(f"{path} answered {status}: {text[:300]}")
            if status != 200 or said is None:
                raise restore.RestoreError(f"{path}: HTTP {status} {text[:300]}")
            return said
        return restore.again(once)

    def refuse_unless_empty(self, rows):
        state = self.call("state", None, "GET")
        if state.get("ever_opened") or state.get("load_finalized") or state.get("loaded"):
            raise restore.RestoreError("the target app has already been loaded or opened; it isn't empty")
        schema = self.call("schema", None, "GET")
        if schema.get("ok") is not True:
            raise restore.RestoreError("the target app's schema answer is not ok")
        if schema.get("tables") != len(rows) or schema.get("triggers", 0) != 0 or schema.get("receipts", 0) != 0:
            raise restore.RestoreError(
                f"the target isn't an empty database of this app: tables={schema.get('tables')} expected={len(rows)}, "
                f"triggers={schema.get('triggers')}, receipts={schema.get('receipts')}")
        for table in sorted(rows):
            page = self.call("dump", {"table": table, "after": "", "limit": 1})
            if page.get("ok") is not True:
                raise restore.RestoreError(f"the target doesn't have the table {table}: {page.get('error', 'refused')}")
            self.columns[table] = page.get("columns", [])
            if page.get("rows"):
                raise restore.RestoreError(f"the target isn't empty: {table} has rows")

    def load(self, rows, sequences):
        run = self.app.backup_run
        begin = self.call("begin", {"run": run, "manifest_hash": self.app.manifest_sha})
        if begin.get("ok") is not True:
            raise restore.RestoreError(f"begin refused: {begin.get('error', 'refused')}")
        for table in self.app.table_order:
            dict_rows = list(rows.get(table, []))
            cols = self.columns.get(table, [])
            if dict_rows and set(dict_rows[0]) != set(cols):
                raise restore.RestoreError(f"the export's rows of {table} don't fit the target's columns")
            info = self.app.schema.get(table, {})
            refs = info.get("self_refs") or {}
            if dict_rows and refs:
                pk = info["pk"]
                ref_col = next(iter(refs))
                by_pk = {pk_text(r.get(pk)): r for r in dict_rows}
                emitted, ordered, remaining = set(), [], list(dict_rows)
                while remaining:
                    progressed, rest = False, []
                    for r in remaining:
                        par = r.get(ref_col)
                        if par is None or pk_text(par) in emitted or pk_text(par) not in by_pk:
                            ordered.append(r); emitted.add(pk_text(r.get(pk))); progressed = True
                        else:
                            rest.append(r)
                    remaining = rest
                    if not progressed:
                        ordered.extend(remaining); break
                dict_rows = ordered
            list_rows = [[r.get(c) for c in cols] for r in dict_rows]
            cursor = 0
            while cursor < len(list_rows):
                batch = []
                size = 2
                while cursor + len(batch) < len(list_rows) and len(batch) < 1000:
                    one = json.dumps(list_rows[cursor + len(batch)], ensure_ascii=False, separators=(",", ":"))
                    if batch and size + len(one.encode("utf-8")) + 1 > 4 * 1024 * 1024:
                        break
                    batch.append(list_rows[cursor + len(batch)])
                    size += len(one.encode("utf-8")) + 1
                rows_json = json.dumps(batch, ensure_ascii=False, separators=(",", ":"))
                try:
                    out = self.call("step", {"run": run, "table": table, "cursor": cursor, "rows": rows_json})
                except restore.S3Error as e:
                    raise restore.RestoreError(f"step {table}@{cursor}: {e}") from None
                if out.get("ok") is not True:
                    raise restore.RestoreError(f"step refused for {table}@{cursor}: {out.get('error', 'refused')}")
                cursor += len(batch)
        expected = {t: len(rows.get(t, [])) for t in self.app.table_order}
        seqs = {name: {"last_value": str(max(0, int(n))), "is_called": True} for name, n in sequences.items()}
        fin = self.call("finish", {
            "run": run,
            "expected": json.dumps(expected, separators=(",", ":")),
            "sequences": json.dumps(seqs, separators=(",", ":")),
        })
        if fin.get("ok") is not True:
            raise restore.RestoreError(f"finish refused: {fin.get('error', 'refused')}")

    @staticmethod
    def canon(row):
        return json.dumps(row, ensure_ascii=False, separators=(",", ":"), sort_keys=True)

    def differences(self, rows, sequences):
        wrong = []
        for table in self.app.table_order:
            want = rows.get(table, [])
            cols = self.columns.get(table, [])
            got = []
            after = ""
            while True:
                page = self.call("dump", {"table": table, "after": after, "limit": 2000})
                if page.get("ok") is not True:
                    raise restore.RestoreError(f"dump {table}: {page.get('error', 'refused')}")
                for r in page.get("rows", []):
                    got.append(dict(zip(cols, r)))
                if page.get("done"):
                    break
                nxt = str(page.get("next_after", ""))
                if not nxt or nxt == after:
                    raise restore.RestoreError(f"dump {table}: cursor stuck")
                after = nxt
            want_c = sorted(self.canon(r) for r in want)
            got_c = sorted(self.canon(r) for r in got)
            if want_c != got_c:
                from collections import Counter
                a, b = Counter(want_c), Counter(got_c)
                n = sum((a - b).values()) + sum((b - a).values())
                wrong.append(f"{table}: {max(n, 1)} rows differ")
        have_seq_raw = self.call("sequences", None, "GET")
        have_seq = {str(s.get("name")): int(s.get("seq")) for s in have_seq_raw.get("sequences", [])}
        for table, n in sequences.items():
            if (have_seq.get(table) or 0) != int(n):
                wrong.append(f"{table}: the sequence is at {have_seq.get(table) or 0} and should be at {n}")
        return wrong

    def open(self, row):
        out = self.call("open", {})
        if out.get("ok") is not True:
            raise restore.RestoreError(f"open refused: {out.get('error', 'refused')}")
        state = self.call("state", None, "GET")
        if state.get("open") is not True or state.get("ever_opened") is not True:
            raise restore.RestoreError("the object did not answer as open after its open marker was written")


class VTodo(restore.App):
    name, worker = "vtodo", WORKER
    marker = "vtodo_open_marker"  # not a table: the object's move:ever_opened key is its marker

    def __init__(self, backup, identity):
        self.backup_path, self.identity = backup, identity
        self.backup_run, self.manifest_sha = "", ""
        self.table_order, self.sequences_map = [], {}
        self._prepared = False

    def _prepare(self):
        if self._prepared:
            return
        self._prepared = True
        b = restore.Backup(self.backup_path, "vtodo", self.identity)
        run = b.index["exports"].get("latest")
        runs = b.index["exports"].get("runs", {})
        if not run or run not in runs:
            raise restore.RestoreError("the backup has no verified export of vtodo")
        files = runs[run].get("files", {})
        manifest_key = next((k for k in files if k.endswith("/manifest.json")), None)
        if not manifest_key:
            raise restore.RestoreError("the backup export has no manifest")
        meta = files[manifest_key]
        digest = str(meta.get("sha256", ""))
        if not digest:
            raise restore.RestoreError("the backup export manifest has no checksum")
        if b.offsite:
            path = b.folder / "vtodo" / "exports" / f"{digest}.age"
            if not path.exists():
                raise restore.RestoreError("the backup export manifest file is missing")
            data = common_backup.age_decrypt_bytes(path, b.identity, b.age)
        else:
            path = b.folder / "vtodo" / "exports" / f"{digest}.bin"
            try:
                data = path.read_bytes()
            except OSError as e:
                raise restore.RestoreError(f"the backup export manifest file is missing: {e}")
        if hashlib.sha256(data).hexdigest() != digest or (meta.get("size") is not None and len(data) != int(meta["size"])):
            raise restore.RestoreError("the backup export manifest checksum or size is wrong")
        try:
            manifest = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as e:
            raise restore.RestoreError(f"the backup export manifest is not JSON: {e}")
        self.backup_run = run
        self.manifest_sha = str(meta.get("sha256", ""))
        manifest_tables = {t.get("table") for t in manifest.get("tables", []) if isinstance(t, dict) and t.get("table")}
        schema, groups = target_schema()
        order = [t for group in groups for t in group]
        if set(order) != manifest_tables:
            raise restore.RestoreError(f"the export has other tables than this app: {sorted(manifest_tables ^ set(order))}")
        self.table_order = order
        self.schema = schema
        seqs = {}
        for item in manifest.get("sequences", []) or []:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            lv = int(item.get("last_value"))
            seqs[item["name"]] = lv - (0 if item.get("is_called") else 1)
        self.sequences_map = seqs

    def rows(self, tables):
        self._prepare()
        return tables

    def sequences(self, tables):
        self._prepare()
        return dict(self.sequences_map)

    def objects(self, tables):
        # vTodo's own bucket only holds exports (excluded from the object backup). Attachments
        # live in vUpload's bucket and are restored with vUpload.
        return {}

    def connect(self, said):
        if "worker" not in said:
            raise restore.RestoreError("--target needs worker=https://<address of the new Worker>")
        return Object(said.pop("worker"), self)


def main():
    p = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    p.add_argument("--backup", default="")
    p.add_argument("--identity", default=os.environ.get("BACKUP_AGE_IDENTITY", ""))
    known, _ = p.parse_known_args()
    if not known.backup:
        return restore.main(VTodo("", ""))
    return restore.main(VTodo(known.backup, known.identity))


if __name__ == "__main__":
    sys.exit(main())
