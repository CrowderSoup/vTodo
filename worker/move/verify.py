#!/usr/bin/env python3
"""Verify the new object against the OLD Django database (live, fresh snapshot).

Runs a fresh read-only export from the old database (never trusting the move dump)
and compares every row of every table by content, plus every sequence value.
Exit 0 only when every check ran and matched.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
import obj  # noqa: E402

NEW_TABLES = {"auth_account_links", "request_receipts"}


def pk_text(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "1" if v else "0"
    return str(v)


def read_rows(path: Path, count: int):
    rows = []
    if count == 0:
        if path.exists():
            text = path.read_text(encoding="utf-8")
            if text.strip():
                raise RuntimeError(f"{path.name} should be empty")
        return rows
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    if len(rows) != count:
        raise RuntimeError(f"{path.name}: read {len(rows)} rows, manifest says {count}")
    return rows


def fresh_export(out_dir: Path, env=None):
    cmd = [sys.executable, str(HERE / "export.py"), "--out", str(out_dir)]
    proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env or os.environ.copy(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        stdout, stderr = proc.communicate()
    except BaseException:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
            proc.wait()
        raise
    if proc.returncode != 0:
        raise RuntimeError(f"fresh export failed: {(stderr or stdout)[-1500:]}")
    return json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))


_ISO_TS = re.compile(r"^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)?$")


def _moment(v):
    if not isinstance(v, str):
        return None
    m = _ISO_TS.match(v.strip())
    if not m:
        return None
    date, clock, frac, off = m.groups()
    micro = (frac or "").ljust(6, "0")[:6]
    zone = off or "Z"
    if zone == "Z":
        zone = "+00:00"
    try:
        t = dt.datetime.fromisoformat(f"{date}T{clock}.{micro}{zone}")
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _json_value(v):
    if not isinstance(v, str):
        return None
    t = v.strip()
    if not t or t[0] not in "[{":
        return None
    try:
        return ("j", json.dumps(json.loads(t), sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    except Exception:
        return None


def cmp_cell(v):
    # Postgres/psycopg emits timestamps with six fractional digits; the Worker API may write
    # no fraction or a shorter one. Compare moments, not spelling. JSON columns store the same
    # value with different key order after Postgres jsonb; compare parsed values.
    if isinstance(v, str):
        ts = _moment(v)
        if ts is not None:
            return ("ts", ts)
        j = _json_value(v)
        if j is not None:
            return j
    return ("v", v)


def sequence_floor(seq):
    if not seq:
        return None
    lv = int(seq["last_value"])
    return lv if seq.get("is_called") else lv - 1


def run_verify(base: str, token: str, *, old_only=False, allow_new_sessions=False, env=None, snapshot_dir=None, quiet=False, connection=None):
    owned = snapshot_dir is None and connection is None
    tmp_base = os.environ.get("VTODO_TMP") or ("/tmp/opencode" if os.path.isdir("/tmp/opencode") else None)
    tmp = Path(tempfile.mkdtemp(prefix="vtodo-verify-", dir=tmp_base)) if owned else (Path(snapshot_dir) if snapshot_dir is not None else None)
    if owned:
        os.chmod(tmp, 0o700)
    old_handlers = {}
    if owned:
        def _stop(signum, frame):
            raise SystemExit(128 + signum)
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            try:
                old_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _stop)
            except Exception:
                pass
    problems = []
    reported = 0
    total_rows = 0
    tables_checked = 0
    mark = obj.timing_mark()
    try:
        if connection is not None:
            import export as exp
            source_tables = exp.snapshot_connection(connection)
        else:
            manifest = fresh_export(tmp, env=env)
            source_tables = [
                {"name": t["name"], "pk": t["pk"], "columns": t["columns"],
                 "rows": read_rows(tmp / "tables" / f"{t['name']}.jsonl", t["count"]),
                 "sequence": t.get("sequence")}
                for t in manifest["tables"]
            ]
        obj_seqs = obj.sequences(base, token)
        for t in source_tables:
            name = t["name"]
            if old_only and name in NEW_TABLES:
                continue
            fresh = t["rows"]
            cols, rows = obj.dump_table(base, token, name)
            if cols != t["columns"]:
                problems.append(f"{name}: columns differ: object={cols} old={t['columns']}")
                continue
            if allow_new_sessions and name == "django_session":
                key_i = cols.index("session_key")
                # Worker-only session rows use 64-char sha256 keys; Django stores <=40.
                rows = [r for r in rows if len(str(r[key_i])) <= 40]
            pk = t["pk"]
            if pk not in cols:
                problems.append(f"{name}: primary key {pk} missing from columns")
                continue
            pi = cols.index(pk)
            old_map, old_rowno = {}, {}
            for row_no, r in enumerate(fresh, 1):
                k = pk_text(r[pi])
                if k in old_map:
                    problems.append(f"{name}: duplicate old primary key at row {row_no}")
                    continue
                old_map[k] = r
                old_rowno[k] = row_no
            new_map, new_rowno = {}, {}
            for row_no, r in enumerate(rows, 1):
                k = pk_text(r[pi])
                if k in new_map:
                    problems.append(f"{name}: duplicate object primary key at row {row_no}")
                    continue
                new_map[k] = r
                new_rowno[k] = row_no
            only_old = [k for k in old_map if k not in new_map]
            only_new = [k for k in new_map if k not in old_map]
            if only_old:
                problems.append(f"{name}: {len(only_old)} row(s) missing from object at old row(s) {[old_rowno[k] for k in only_old[:5]]}")
            if only_new:
                problems.append(f"{name}: {len(only_new)} extra row(s) in object at object row(s) {[new_rowno[k] for k in only_new[:5]]}")
            for k in old_map:
                if k not in new_map:
                    continue
                a, b = old_map[k], new_map[k]
                if [cmp_cell(x) for x in a] != [cmp_cell(x) for x in b]:
                    diff_cols = [cols[i] for i in range(len(cols)) if cmp_cell(a[i]) != cmp_cell(b[i])]
                    problems.append(f"{name} row {old_rowno[k]} differs in columns {diff_cols[:8]}")
            total_rows += len(old_map)
            tables_checked += 1
            if not quiet:
                print(f"verify table {name}: {len(old_map)} rows")
            if len(problems) > 100:
                break
        # Every serial sequence value from the old database must be seeded exactly.
        for t in source_tables:
            name = t["name"]
            if old_only and name in NEW_TABLES:
                continue
            seq = t.get("sequence")
            if not seq:
                continue
            want = sequence_floor(seq)
            if want is not None and want < 0:
                problems.append(f"sequence {name}: invalid old state")
                continue
            got = obj_seqs.get(name, 0)
            if want is None:
                continue
            if got != want:
                problems.append(f"sequence {name}: differs")
                if len(problems) > 100:
                    break
        if len(problems) > 100:
            reported = len(problems)
        return {
            "ok": len(problems) == 0,
            "problems": problems[:100],
            "problem_count": len(problems),
            "tables": tables_checked,
            "rows": total_rows,
            "sequences": sum(1 for t in source_tables if t.get("sequence") and not (old_only and t["name"] in NEW_TABLES)),
            **obj.timing_since(mark),
        }
    finally:
        if owned:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
        for sig, handler in old_handlers.items():
            try:
                signal.signal(sig, handler)
            except Exception:
                pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--token", default="")
    ap.add_argument("--token-file", default="")
    ap.add_argument("--old-only", action="store_true")
    ap.add_argument("--allow-new-sessions", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    token = args.token or (Path(args.token_file).expanduser().read_text().strip() if args.token_file else "")
    if not token:
        raise SystemExit("a loader token is required (--token or --token-file)")
    try:
        res = run_verify(args.url, token, old_only=args.old_only, allow_new_sessions=args.allow_new_sessions, quiet=args.quiet)
    except Exception as e:
        print(f"verify failed to check: {e}", file=sys.stderr)
        return 1
    if not res["ok"]:
        for p in res["problems"]:
            print("verify: " + p, file=sys.stderr)
        print(f"verify FAILED: {res['problem_count']} problem(s)", file=sys.stderr)
        return 1
    print(json.dumps({"step": "verify", "ok": True, "tables": res["tables"], "rows": res["rows"], "sequences": res["sequences"],
                      "calls": res["calls"], "max_call_ms": res["max_call_ms"], "p95_call_ms": res["p95_call_ms"], "over_50ms": res["over_50ms"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
