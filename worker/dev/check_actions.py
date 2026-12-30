#!/usr/bin/env python3
"""Compare vTodo's Board/List/action addresses against Django.

Starts its own throwaway PostgreSQL container (--rm, unique name, tmpfs), a local
Django server and a local Worker, seeds the shared check_pages fixture, loads it
into the Worker, snapshots both sides, and for every case sends the same request
to Django and the Worker. Compares status, headers (including HTMX headers and
Location), HTML (Django DOM-normalized; random CSRF tokens and random UUIDs
masked), session contents, and every table afterwards.

Runs at most one container/server pair, only stops its own container by exact
name, removes its own /tmp work directory, and never touches production.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.parse
import uuid
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = os.path.dirname(ROOT)
sys.path.insert(0, HERE)
import check_pages as cp  # noqa: E402

WORK = Path(os.environ.get("VTODO_ACTIONS_CHECK_WORK", f"{os.environ.get('VTODO_TMP', '/tmp/opencode')}/vtodo-actions-check-web"))
PG_PREFIX = "vtodo-actions-pg"
EXTRA_SEEDS = []  # more seed scripts, run after seed_pages.py and before the export
FIXED = cp.FIXED
FIXED_MS = cp.FIXED_MS
FIXED_SEC = cp.FIXED_SEC
VENV_PY = cp.VENV_PY
CSRF_TOKEN = "a" * 32 + "b" * 32
WRONG_CSRF_TOKEN = "c" * 64

SETTINGS_PY = cp.SETTINGS_PY + '\nSESSION_ENGINE = "django.contrib.sessions.backends.db"\n'
FREEZE_ASGI_PY = cp.FREEZE_ASGI_PY.replace('os.environ.setdefault("DJANGO_SETTINGS_MODULE", "pages_settings")', 'os.environ["DJANGO_SETTINGS_MODULE"] = "actions_settings"')

PG_HELPER = r'''
import json, os, sys
APP = os.environ["VTODO_APP"]
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "worker", "move"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "actions_settings")
import django
django.setup()
from django.apps import apps
from django.db import connection, connections
import psycopg
import export as move_export

target, order = move_export.target_schema()
json_cols = set()
temp_cols = set(move_export.EXTRA_DATETIME)
for model in apps.get_models(include_auto_created=True):
    table = model._meta.db_table
    for field in model._meta.local_fields:
        cls = field.__class__.__name__
        if cls == "JSONField":
            json_cols.add((table, field.column))
        if cls in ("DateTimeField", "DateField", "TimeField"):
            temp_cols.add((table, field.column))

def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()

for line in sys.stdin:
    try:
        cmd = json.loads(line)
        kind = cmd["cmd"]
        if kind == "meta":
            emit({
                "json_cols": sorted([t, c] for t, c in json_cols),
                "temp_cols": sorted([t, c] for t, c in temp_cols),
                "tables": {t: {"columns": info["columns"], "pk": info["pk"]} for t, info in target.items()},
                "order": order,
            })
        elif kind == "reset":
            connections.close_all()
            with psycopg.connect(cmd["admin_dsn"], autocommit=True) as c:
                c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'vtodo' AND pid <> pg_backend_pid()")
                c.execute("DROP DATABASE IF EXISTS vtodo WITH (FORCE)")
                c.execute("CREATE DATABASE vtodo TEMPLATE vtodo_base")
            connections.close_all()
            emit({"ok": True})
        elif kind == "sql":
            with connection.cursor() as cur:
                cur.execute(cmd["sql"])
            emit({"ok": True})
        elif kind == "dump":
            tables = {}
            with connection.cursor() as cur:
                cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
                present = {r[0] for r in cur.fetchall()}
                for tname in sorted(target):
                    if tname in ("request_receipts", "auth_account_links", "django_session") or tname not in present:
                        continue
                    info = target[tname]
                    cols = info["columns"]
                    pk = info["pk"]
                    sel = ", ".join('"%s"' % c for c in cols)
                    cur.execute('SELECT %s FROM "%s" ORDER BY "%s"' % (sel, tname, pk))
                    rows = []
                    for raw in cur.fetchall():
                        rows.append([
                            move_export.normalize(tname, cols[i], raw[i], json_cols, temp_cols)
                            for i in range(len(cols))
                        ])
                    tables[tname] = {"columns": cols, "rows": rows}
                cur.execute("SELECT session_key, session_data FROM django_session ORDER BY session_key")
                from django.contrib.sessions.backends.db import SessionStore
                sessions = {}
                for k, v in cur.fetchall():
                    try:
                        sessions[k] = SessionStore().decode(v) if v else None
                    except Exception:
                        sessions[k] = v
            emit({"ok": True, "tables": tables, "sessions": sessions})
        else:
            emit({"ok": False, "error": "unknown command"})
    except Exception as e:
        emit({"ok": False, "error": repr(e)})
'''

OWN_HEADERS_SKIP = {"date", "server"}
MULTI_HEADERS = {"set-cookie"}


def log(msg=""):
    print(msg, flush=True)


class PgHelper:
    def __init__(self, env, admin_dsn):
        self.env = env
        self.admin_dsn = admin_dsn
        self.proc = subprocess.Popen(
            [VENV_PY, "-c", PG_HELPER],
            cwd=APP,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def call(self, cmd):
        assert self.proc.stdin and self.proc.stdout
        msg = dict(cmd)
        msg.setdefault("admin_dsn", self.admin_dsn)
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"pg helper died: {err[-2000:]}")
        out = json.loads(line)
        if not out.get("ok") and "error" in out:
            raise RuntimeError(f"pg helper {cmd.get('cmd')} failed: {out}")
        return out

    def stop(self):
        if self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass


class ActionsServers(cp.Servers):
    pass


def fetch_raw(port, method, path, headers, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=180)
    h = {"host": f"127.0.0.1:{port}"}
    h.update(headers)
    if body is not None:
        if isinstance(body, str):
            body = body.encode("utf-8")
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    raw_headers = r.getheaders()
    status = r.status
    c.close()
    if len(data) > 2 and data[0] == 0x1F and data[1] == 0x8B:
        try:
            import zlib
            data = zlib.decompress(data, 16 + zlib.MAX_WBITS)
        except Exception:
            pass
    if not any(k.lower() == "content-length" for k, _ in raw_headers):
        raw_headers.append(("content-length", str(len(data))))
    if any(k.lower() == "content-encoding" for k, _ in raw_headers):
        raw_headers = [(k, v) for k, v in raw_headers if k.lower() != "content-encoding"]
    return {"status": status, "headers": raw_headers, "body": data}


def header_values(resp, name):
    return [v for k, v in resp["headers"] if k.lower() == name]


def norm_headers(resp, *, html):
    out = {}
    for k, v in resp["headers"]:
        lk = k.lower()
        if lk in OWN_HEADERS_SKIP:
            continue
        if lk == "set-cookie":
            v = cp.norm_cookie(v)
        if lk == "content-length" and html:
            continue
        out.setdefault(lk, []).append(v)
    for k in out:
        if k == "set-cookie":
            out[k] = sorted(out[k])
    return out


def content_kind(resp):
    ct = ""
    for k, v in resp["headers"]:
        if k.lower() == "content-type":
            ct = v.lower()
    if "text/html" in ct:
        return "html"
    if "json" in ct:
        return "json"
    return "bytes"


def compare_response(old, new):
    probs = []
    if old["status"] != new["status"]:
        probs.append(f"status: django={old['status']} worker={new['status']}")
    okind, nkind = content_kind(old), content_kind(new)
    if okind != nkind:
        probs.append(f"content-type kind: django={okind} worker={nkind}")
    ho = norm_headers(old, html=okind == "html")
    hn = norm_headers(new, html=okind == "html")
    for k in sorted(set(ho) | set(hn)):
        if ho.get(k) != hn.get(k):
            probs.append(f"header {k}: django={ho.get(k)} worker={hn.get(k)}")
    bprobs = cp.compare_body(old, new, is_html=(okind == "html"))
    probs.extend(bprobs)
    return probs


def dump_worker(worker_port):
    r = fetch_raw(worker_port, "GET", "/__test/t19/dump", {"x-loader-token": "test-loader-secret"})
    if r["status"] != 200:
        raise RuntimeError(f"worker dump failed {r['status']}: {r['body'][:300]!r}")
    return json.loads(r["body"])


def restore_worker(worker_port):
    r = fetch_raw(worker_port, "POST", "/__test/t19/restore", {"x-loader-token": "test-loader-secret", "content-type": "application/json"}, body="{}")
    if r["status"] != 200:
        raise RuntimeError(f"worker restore failed {r['status']}: {r['body'][:300]!r}")
    return json.loads(r["body"])


def snapshot_worker(worker_port):
    r = fetch_raw(worker_port, "POST", "/__test/t19/snapshot", {"x-loader-token": "test-loader-secret", "content-type": "application/json"}, body="{}")
    if r["status"] != 200:
        raise RuntimeError(f"worker snapshot failed {r['status']}: {r['body'][:300]!r}")
    return json.loads(r["body"])


def is_random_uuid(v):
    if not isinstance(v, str):
        return False
    try:
        u = uuid.UUID(v)
    except Exception:
        return False
    return u.version == 4 and str(u).lower() == v.lower()


def normalize_worker_tables(raw_dump, schema, move_export, json_cols_set):
    tables = raw_dump["tables"]
    out = {}
    for tname, info in schema["tables"].items():
        if tname in ("request_receipts", "django_session"):
            continue
        cols = info["columns"]
        raw_rows = tables.get(tname, [])
        rows = []
        for raw in raw_rows:
            vals = [move_export.normalize(tname, cols[i], raw[i], json_cols_set, schema["temp_cols_set"]) for i in range(len(cols))]
            for i, c in enumerate(cols):
                if (tname, c) in json_cols_set:
                    v = vals[i]
                    if isinstance(v, str):
                        try:
                            vals[i] = json.loads(v)
                        except Exception:
                            pass
                if tname == "tasks_task" and c == "ical_uid" and is_random_uuid(vals[i]):
                    vals[i] = "<uuid4>"
            rows.append(vals)
        out[tname] = rows
    return out


def normalize_django_tables(dump, json_cols_set):
    out = {}
    for tname, info in dump["tables"].items():
        cols = info["columns"]
        rows = []
        for raw in info["rows"]:
            vals = []
            for i, v in enumerate(raw):
                if (tname, cols[i]) in json_cols_set and isinstance(v, str):
                    try:
                        v = json.loads(v)
                    except Exception:
                        pass
                if tname == "tasks_task" and cols[i] == "ical_uid" and is_random_uuid(v):
                    v = "<uuid4>"
                vals.append(v)
            rows.append(vals)
        out[tname] = rows
    return out


def compare_tables(django_dump, worker_dump, schema, move_export, json_cols_set):
    probs = []
    dt = normalize_django_tables(django_dump, json_cols_set)
    wt = normalize_worker_tables(worker_dump, schema, move_export, json_cols_set)
    for tname in sorted(set(dt) | set(wt)):
        if tname in ("request_receipts", "django_session"):
            continue
        a, b = dt.get(tname, []), wt.get(tname, [])
        cols = schema["tables"].get(tname, {}).get("columns", [])
        if a == b:
            continue
        if len(a) != len(b):
            probs.append(f"table {tname}: django {len(a)} rows worker {len(b)} rows, only on one side: {[('django', r) for r in a if r not in b][:2] + [('worker', r) for r in b if r not in a][:2]}"[:900])
        else:
            probs.append(f"table {tname}: rows differ")
        n = min(len(a), len(b))
        pk = schema["tables"].get(tname, {}).get("pk", "id")
        pk_i = cols.index(pk) if pk in cols else 0
        for i in range(n):
            if a[i] != b[i]:
                diffs = []
                for j, c in enumerate(cols):
                    if j < len(a[i]) and j < len(b[i]) and a[i][j] != b[i][j]:
                        diffs.append(f"{c}: django={a[i][j]!r} worker={b[i][j]!r}")
                probs.append(f"table {tname} row pk={a[i][pk_i] if pk_i < len(a[i]) else '?'}: " + "; ".join(diffs[:12]))
                break
        if len(probs) > 8:
            break
    return probs


def norm_session_data(d, *, worker):
    if not isinstance(d, dict):
        return d
    out = dict(d)
    if worker:
        uid = out.get("user_id")
        if uid is not None:
            out["user_id"] = int(uid) if str(uid).isdigit() else uid
    else:
        uid = out.pop("_auth_user_id", None)
        out.pop("_auth_user_backend", None)
        out.pop("_auth_user_hash", None)
        if uid is not None:
            out["user_id"] = int(uid) if str(uid).isdigit() else uid
    msgs = out.get("_messages")
    if msgs is not None:
        if isinstance(msgs, str):
            try:
                msgs = json.loads(msgs)
            except Exception:
                pass
        normed = []
        if isinstance(msgs, list):
            for item in msgs:
                if isinstance(item, dict):
                    normed.append((item.get("level"), item.get("message")))
                elif isinstance(item, (list, tuple)) and len(item) >= 4:
                    normed.append((item[2], item[3]))
                elif isinstance(item, (list, tuple)) and len(item) >= 2:
                    normed.append((None, item[1]))
                else:
                    normed.append((None, item))
        out["_messages"] = normed
    return out


def compare_sessions(django_dump, worker_dump, meta):
    probs = []
    dsessions = django_dump["sessions"]
    wcols = None
    wrows = []
    raw = worker_dump
    wcols = raw.get("columns", {}).get("django_session") if isinstance(raw, dict) else None
    wrows = raw.get("tables", {}).get("django_session", [])
    if wcols is None:
        # schema columns known from t01
        wcols = ["session_key", "session_data", "expire_date"]
    widx = {c: i for i, c in enumerate(wcols)}
    wby = {}
    for row in wrows:
        wby[row[widx["session_key"]]] = row[widx["session_data"]]
    for role, info in meta["sessions"].items():
        dkey = info["django"]
        dval = dsessions.get(dkey)
        wkey = hashlib.sha256(info["port"].encode("utf-8")).hexdigest()
        wval = wby.get(wkey)
        if dval is None and wval is None:
            continue
        if dval is None or wval is None:
            probs.append(f"session {role}: django={'present' if dval is not None else 'absent'} worker={'present' if wval is not None else 'absent'}")
            continue
        dj = norm_session_data(dval, worker=False)
        try:
            wj = json.loads(wval)
        except Exception:
            wj = wval
        wj = norm_session_data(wj, worker=True)
        if dj != wj:
            probs.append(f"session {role}: django={dj!r} worker={wj!r}")
    return probs


def build_request(case, role, meta, *, side):
    sess = meta["sessions"].get(role) if role else None
    cookie_parts = []
    if sess:
        cookie_parts.append("sessionid=" + sess[side])
    mode = case.get("csrf", "ok")
    hdr = {}
    if mode in ("ok", "form", "wrong", "no_token"):
        cookie_parts.append("csrftoken=" + CSRF_TOKEN)
    if mode in ("ok", "wrong", "no_cookie"):
        hdr["x-csrftoken"] = CSRF_TOKEN if mode != "wrong" else WRONG_CSRF_TOKEN
    if cookie_parts:
        hdr["cookie"] = "; ".join(cookie_parts)
    body = None
    ct = None
    if case.get("json") is not None:
        body = json.dumps(case["json"], separators=(",", ":"))
        ct = "application/json"
    elif case.get("body") is not None:
        body = case["body"]
        ct = case.get("content_type", "application/x-www-form-urlencoded")
    elif "form" in case:
        form = case["form"]
        if isinstance(form, dict):
            pairs = []
            for k, v in form.items():
                if isinstance(v, list):
                    for x in v:
                        pairs.append((k, x))
                else:
                    pairs.append((k, v))
        else:
            pairs = list(form)
        if mode == "form":
            pairs.append(("csrfmiddlewaretoken", CSRF_TOKEN))
        if case.get("multipart"):
            body, ct = multipart_body(pairs)
        else:
            body = urllib.parse.urlencode(pairs, doseq=True)
            ct = "application/x-www-form-urlencoded"
    for k in ("hx-request", "hx-current-url", "hx-target", "hx-target-", "x-workspace-id"):
        if case.get("hx-request") and k == "hx-request":
            hdr["hx-request"] = "true"
        if case.get("hx_current_url") and k == "hx-current-url":
            hdr["hx-current-url"] = case["hx_current_url"]
        if case.get("hx_target") and k == "hx-target":
            hdr["hx-target"] = case["hx_target"]
        if case.get("workspace_header") and k == "x-workspace-id":
            hdr["x-workspace-id"] = str(case["workspace_header"])
    if case.get("headers"):
        hdr.update(case["headers"])
    if ct:
        hdr["content-type"] = ct
    return hdr, body



def run_extra_checks(servers, helper, meta):
    problems = []

    def reset_both():
        helper.call({"cmd": "reset"})
        restore_worker(servers.worker_port)

    def send_worker(role, method, path, form=None, extra_headers=None):
        case = {"path": path, "role": role, "method": method}
        if form is not None:
            case["form"] = form
        h, b = build_request(case, role, meta, side="port")
        h["x-vtodo-now"] = str(FIXED_SEC)
        if extra_headers:
            h.update(extra_headers)
        return fetch_raw(servers.worker_port, method, path, h, b)

    def send_django(role, method, path, form=None):
        case = {"path": path, "role": role, "method": method}
        if form is not None:
            case["form"] = form
        h, b = build_request(case, role, meta, side="django")
        return fetch_raw(servers.django_port, method, path, h, b)

    def worker_table(name):
        wd = dump_worker(servers.worker_port)
        tables = wd.get("tables", {})
        schema = helper.call({"cmd": "meta"})
        cols = schema["tables"][name]["columns"]
        idx = {c: i for i, c in enumerate(cols)}
        return cols, idx, tables.get(name, [])

    # 1. Two people change the same task at once.
    reset_both()
    form_owner = [("title", "Concurrent owner edit"), ("notes", "owner notes"), ("due_date", "2026-11-02"), ("tags", "home, urgent"), ("recurrence_days", ""), ("recurrence_from", "completion")]
    form_member = [("title", "Concurrent member edit"), ("notes", "member notes"), ("due_date", "2026-11-02"), ("tags", "home, urgent"), ("recurrence_days", ""), ("recurrence_from", "completion")]
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(send_worker, "owner", "POST", "/board/tasks/100/panel/update/", form_owner)
        f2 = pool.submit(send_worker, "member", "POST", "/board/tasks/100/panel/update/", form_member)
        r1, r2 = f1.result(), f2.result()
    if r1["status"] != 200 or r2["status"] != 200:
        problems.append(f"concurrent edits: statuses {r1['status']}/{r2['status']}")
    cols, idx, rows = worker_table("tasks_task")
    vals = [r[idx["title"]] for r in rows if r[idx["id"]] == 100]
    if vals not in (["Concurrent owner edit"], ["Concurrent member edit"]):
        problems.append(f"concurrent edits final title {vals}")
    print("EXTRA concurrent two edits:", "PASS" if not problems else "FAIL", vals)

    # 2. Lost answer retried with the same request id changes nothing the second time.
    reset_both()
    cols, idx, rows0 = worker_table("tasks_task")
    n0 = len(rows0)
    test_hdr = {"x-loader-token": "test-loader-secret", "x-test-request-id": "extra-receipt-1"}
    rr1 = send_worker("owner", "POST", "/board/tasks/create/", [("title", "Lost answer task")], test_hdr)
    cols, idx, rows1 = worker_table("tasks_task")
    rr2 = send_worker("owner", "POST", "/board/tasks/create/", [("title", "Must not create twice")], test_hdr)
    cols, idx, rows2 = worker_table("tasks_task")
    okr = rr1["status"] == 200 and rr2["status"] == 200 and rr1["body"] == rr2["body"] and len(rows1) == n0 + 1 and len(rows2) == n0 + 1
    titles = [r[idx["title"]] for r in rows2 if r[idx["title"]] in ("Lost answer task", "Must not create twice")]
    if not okr or titles != ["Lost answer task"]:
        problems.append(f"receipt retry: statuses {rr1['status']}/{rr2['status']} counts {len(rows1)}/{len(rows2)} titles {titles} same_body={rr1['body']==rr2['body']}")
    print("EXTRA lost-answer receipt retry:", "PASS" if okr and titles == ["Lost answer task"] else "FAIL", titles)

    # 3. Rights withdrawn between page and click.
    reset_both()
    before = send_worker("member", "GET", "/board/tasks/100/panel/")
    probe = fetch_raw(servers.worker_port, "POST", "/__test/t19/member_viewer", {"x-loader-token": "test-loader-secret", "content-type": "application/json"}, body="{}")
    helper.call({"cmd": "sql", "sql": "UPDATE workspaces_membership SET role = 'viewer' WHERE workspace_id = 14 AND user_id = 2"})
    after = send_worker("member", "POST", "/board/tasks/100/panel/update/", [("title", "Withdrawn role edit"), ("notes", "x"), ("due_date", "2026-11-02"), ("tags", "home"), ("recurrence_days", ""), ("recurrence_from", "completion")])
    django_after = send_django("member", "POST", "/board/tasks/100/panel/update/", [("title", "Withdrawn role edit"), ("notes", "x"), ("due_date", "2026-11-02"), ("tags", "home"), ("recurrence_days", ""), ("recurrence_from", "completion")])
    cols, idx, rows = worker_table("tasks_task")
    titles = [r[idx["title"]] for r in rows if r[idx["id"]] == 100]
    okrr = before["status"] == 200 and after["status"] == 403 and django_after["status"] == 403 and titles == ["Plan the week"] and probe["status"] == 200
    if not okrr:
        problems.append(f"rights withdrawn: before {before['status']} patch {probe['status']} worker {after['status']} django {django_after['status']} title {titles}")
    print("EXTRA rights withdrawn between page and click:", "PASS" if okrr else "FAIL", after["status"], django_after["status"])

    # 4. Inactive person gets login redirect only (panel GET and write).
    reset_both()
    probe = fetch_raw(servers.worker_port, "POST", "/__test/t19/deactivate_member", {"x-loader-token": "test-loader-secret", "content-type": "application/json"}, body="{}")
    helper.call({"cmd": "sql", "sql": "UPDATE users_user SET is_active = false WHERE id = 2"})
    ig = send_worker("member", "GET", "/board/tasks/100/panel/")
    ip = send_worker("member", "POST", "/board/tasks/100/comments/", [("body", "inactive write")])
    ids = [r[idx["id"]] for r in rows]
    cols2, idx2, rows_t = worker_table("tasks_taskcomment")
    inactive_ok = probe["status"] == 200 and ig["status"] == 302 and ip["status"] == 302 and len(rows_t) == 1
    if not inactive_ok:
        problems.append(f"inactive: probe {probe['status']} get {ig['status']} post {ip['status']} comments {len(rows_t)}")
    print("EXTRA inactive person login redirect only:", "PASS" if inactive_ok else "FAIL", ig["status"], ip["status"])

    # 5. Storage/object trouble answers 503 with Retry-After (checked at the Worker shell path).
    js_path = os.path.join(ROOT, "worker.js")
    src = Path(js_path).read_text()
    r503 = ('status: 503' in src and '"retry-after": "30"' in src and "Service temporarily unavailable" in src)
    print("EXTRA 503 Retry-After path present:", "PASS" if r503 else "FAIL")
    if not r503:
        problems.append("503 path missing in worker.js")
    # T2: a brand-new uploaded file on a body-less comment is finished in the Worker, attached, and comment kept.
    import http.server, threading, urllib.request
    fake = {"files": {}, "calls": []}
    class FakeVup(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass
        def _json(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        def do_POST(self):
            n = int(self.headers.get("content-length", "0") or "0")
            raw = self.rfile.read(n) if n else b""
            fake["calls"].append(("POST", self.path))
            if self.path == "/v1/uploads":
                try:
                    body = json.loads(raw or b"{}")
                except Exception:
                    body = {}
                fid = str(uuid.uuid4())
                f = {"id": fid, "owner": body.get("owner", ""), "filename": body.get("filename", "x.txt"), "content_type": body.get("content_type", "text/plain"), "size": int(body.get("size") or 0), "status": "pending"}
                fake["files"][fid] = f
                self._json(201, {"file": f, "upload_url": f"http://127.0.0.1:{fake['port']}/bucket/{fid}", "upload_method": "PUT", "upload_headers": {"Content-Type": f["content_type"]}, "expires_at": "2030-01-01T00:00:00Z"})
                return
            if self.path.startswith("/v1/files/") and self.path.endswith("/complete"):
                fid = self.path[len("/v1/files/"):-len("/complete")]
                f = fake["files"].get(fid)
                if not f:
                    self._json(404, {"error": {"code": "not_found", "message": "no such file"}})
                    return
                f["status"] = "ready"
                self._json(200, f)
                return
            self._json(404, {"error": {"code": "not_found", "message": "no such endpoint"}})
        def do_GET(self):
            fake["calls"].append(("GET", self.path))
            if self.path.startswith("/v1/files/"):
                fid = self.path[len("/v1/files/"):]
                f = fake["files"].get(fid)
                if not f:
                    self._json(404, {"error": {"code": "not_found", "message": "no such file"}})
                    return
                self._json(200, f)
                return
            self._json(404, {"error": {"code": "not_found", "message": "no such endpoint"}})
        def do_PUT(self):
            n = int(self.headers.get("content-length", "0") or "0")
            if n:
                self.rfile.read(n)
            fake["calls"].append(("PUT", self.path))
            self.send_response(200)
            self.send_header("content-length", "0")
            self.end_headers()
    fake_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeVup)
    fake["port"] = fake_srv.server_address[1]
    th = threading.Thread(target=fake_srv.serve_forever, daemon=True)
    th.start()
    try:
        reset_both()
        # create an upload in the fake vUpload and PUT bytes
        req = urllib.request.Request(f"http://127.0.0.1:{fake['port']}/v1/uploads", data=json.dumps({"owner": "workspace:14", "filename": "brand-new.txt", "content_type": "text/plain", "size": 5}).encode(), headers={"content-type": "application/json", "authorization": "Bearer dev-vupload-key"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            up = json.loads(resp.read().decode())
        fid = up["file"]["id"]
        urea = urllib.request.Request(up["upload_url"], data=b"hello", headers={"content-type": "text/plain"}, method="PUT")
        with urllib.request.urlopen(urea, timeout=10) as _:
            pass
        # restart Worker with fake vUpload enabled
        if servers.worker_proc and servers.worker_proc.poll() is None:
            try:
                os.killpg(servers.worker_proc.pid, signal.SIGTERM)
                servers.worker_proc.wait(10)
            except Exception:
                pass
        servers.start_worker(vupload_url="https://vupload.internal", vupload_key="dev-vupload-key", vupload_fake_url=f"http://127.0.0.1:{fake['port']}")
        r = send_worker("owner", "POST", "/board/tasks/100/comments/", [("body", ""), ("file_ids", fid)])
        cols, idx, rows = worker_table("attachments_attachment")
        matches = [row for row in rows if row[idx["file_id"]] == fid]
        cols2, idx2, rows_c = worker_table("tasks_taskcomment")
        body = r["body"].decode("utf-8", "replace")
        t2ok = (r["status"] == 200 and len(matches) == 1 and matches[0][idx["comment_id"]] is not None and matches[0][idx["task_id"]] == 100 and "brand-new.txt" in body and "attachment-error" not in body and len(rows_c) == 2)
        if not t2ok:
            problems.append(f"T2 file-only comment upload: status {r['status']} atts {len(matches)} comments {len(rows_c)} html_error={'attachment-error' in body} calls={fake['calls']}")
        print("EXTRA T2 new file on file-only comment finished in Worker and kept:", "PASS" if t2ok else "FAIL", len(matches), len(rows_c))
        reset_both()
        # restore normal Worker (attachments disabled) for UI checks
        if servers.worker_proc and servers.worker_proc.poll() is None:
            try:
                os.killpg(servers.worker_proc.pid, signal.SIGTERM)
                servers.worker_proc.wait(10)
            except Exception:
                pass
        servers.start_worker()
    finally:
        try:
            fake_srv.shutdown()
            fake_srv.server_close()
        except Exception:
            pass

    # T1 coding faults: reschedule must read form body, complete bool ok, project scope encode once.
    reset_both()
    r = send_worker("owner", "POST", "/calendar/tasks/100/reschedule/", [("due_date", "2026-11-09")])
    cols, idx, rows = worker_table("tasks_task")
    vals = [r[idx["due_date"]] for r in rows if r[idx["id"]] == 100]
    t1a = r["status"] == 200 and vals == ["2026-11-09"]
    if not t1a: problems.append(f"T1 reschedule: status {r['status']} due {vals}")
    print("EXTRA T1 reschedule reads body and keeps/moves date:", "PASS" if t1a else "FAIL", vals)
    reset_both()
    r = send_worker("owner", "POST", "/my-work/tasks/100/complete/", [])
    cols, idx, rows = worker_table("tasks_task")
    st = [r[idx["status"]] for r in rows if r[idx["id"]] == 100]
    t1b = r["status"] == 200 and st == ["done"]
    if not t1b: problems.append(f"T1 complete: status {r['status']} status_val {st}")
    print("EXTRA T1 complete boolean ok:", "PASS" if t1b else "FAIL", r["status"], st)
    reset_both()
    r = send_worker("owner", "GET", "/projects/32/")
    loc = header_values(r, "location")
    t1c = r["status"] == 302 and loc and (loc[0].startswith("/list/") or loc[0].startswith("/board/"))
    if not t1c: problems.append(f"T1 project open: status {r['status']} loc {loc}")
    print("EXTRA T1 project scope opens once:", "PASS" if t1c else "FAIL", r["status"], loc)
    reset_both()
    return problems


CASES = [
    {"name": "board-filter-owner", "path": "/board/filter/", "role": "owner",
     "form": [("board_id", "14"), ("q", "plan")], "hx-request": True, "hx_current_url": "http://127.0.0.1/board/"},
    {"name": "board-filter-member-nohx", "path": "/board/filter/", "role": "member",
     "form": [("board_id", "14"), ("tags", ["home", "urgent"])]},
    {"name": "board-filter-viewer-list", "path": "/board/filter/", "role": "viewer",
     "form": [("board_id", "14"), ("show_done", ["0"]), ("q", "")], "hx-request": True, "hx_current_url": "http://127.0.0.1/list/"},
    {"name": "board-filter-outsider", "path": "/board/filter/", "role": "outsider",
     "form": [("board_id", "14"), ("q", "plan")], "hx-request": True, "hx_current_url": "http://127.0.0.1/board/"},
    {"name": "board-filter-agent", "path": "/board/filter/", "role": "agent",
     "form": [("board_id", "14"), ("q", "plan")], "hx-request": True, "hx_current_url": "http://127.0.0.1/board/"},
    {"name": "board-filter-signedout", "path": "/board/filter/", "role": None,
     "form": [("board_id", "14"), ("q", "plan")]},
    {"name": "board-filter-csrf-missing", "path": "/board/filter/", "role": "owner",
     "form": [("board_id", "14"), ("q", "plan")], "csrf": "no_cookie"},
    {"name": "board-filter-csrf-wrong", "path": "/board/filter/", "role": "owner",
     "form": [("board_id", "14"), ("q", "plan")], "csrf": "wrong"},
    {"name": "board-filter-csrf-no-token", "path": "/board/filter/", "role": "owner",
     "form": [("board_id", "14"), ("q", "plan")], "csrf": "no_token"},
    {"name": "board-filter-csrf-form", "path": "/board/filter/", "role": "owner",
     "form": [("board_id", "14"), ("q", "plan")], "csrf": "form"},
    {"name": "board-filter-bad-board", "path": "/board/filter/", "role": "owner",
     "form": [("board_id", "nope"), ("q", "plan")]},
    {"name": "board-filter-other-board", "path": "/board/filter/", "role": "owner",
     "form": [("board_id", "10"), ("q", "plan")], "hx-request": True, "hx_current_url": "http://127.0.0.1/board/"},
    {"name": "board-filter-bad-due-fields", "path": "/board/filter/", "role": "owner",
     "form": [("board_id", "14"), ("due", ["today", "bogus"]), ("field_f10", ["opt-critical", "opt-normal"]), ("q", "")]},
]

def multipart_body(pairs):
    """A form as a script's FormData sends it."""
    mark = "----vtodo-form-boundary"
    parts = [f'--{mark}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in pairs]
    return ("".join(parts) + f"--{mark}--\r\n").encode(), f"multipart/form-data; boundary={mark}"


def _c(name, path, role, **kw):
    d = {"name": name, "path": path, "role": role}
    d.update(kw)
    CASES.append(d)

# ---- filter add-tag / exclude-tag ----
for role in ("owner", "member", "viewer", "outsider", "agent", None):
    _c(f"add-tag-{role}", "/board/filter/add-tag/", role,
       form=[("board_id", "14"), ("tag", "bug")], **({"hx-request": True, "hx_current_url": "http://127.0.0.1/board/"} if role else {}))
_c("add-tag-removes-exclude", "/board/filter/add-tag/", "member", form=[("board_id", "14"), ("tag", "old")])
_c("add-tag-empty", "/board/filter/add-tag/", "owner", form=[("board_id", "14"), ("tag", "  ")])
_c("add-tag-list", "/board/filter/add-tag/", "viewer", form=[("board_id", "14"), ("tag", "home")], **{"hx-request": True, "hx_current_url": "http://127.0.0.1/list/"})
_c("add-tag-csrf", "/board/filter/add-tag/", "owner", form=[("board_id", "14"), ("tag", "x")], csrf="no_token")
_c("add-tag-bad-board", "/board/filter/add-tag/", "owner", form=[("board_id", "999"), ("tag", "x")])
_c("exclude-tag-owner", "/board/filter/exclude-tag/", "owner", form=[("board_id", "14"), ("tag", "old")], **{"hx-request": True, "hx_current_url": "http://127.0.0.1/board/"})
_c("exclude-tag-removes-include", "/board/filter/exclude-tag/", "member", form=[("board_id", "14"), ("tag", "home")])
_c("exclude-tag-list", "/board/filter/exclude-tag/", "viewer", form=[("board_id", "14"), ("tag", "urgent")], **{"hx-request": True, "hx_current_url": "http://127.0.0.1/list/"})
_c("exclude-tag-agent", "/board/filter/exclude-tag/", "agent", form=[("board_id", "14"), ("tag", "x")])

# ---- saved filters save/load/delete ----
_c("filter-save-owner", "/board/filters/save/", "owner", form=[("board_id", "14"), ("name", "Release bugs")], **{"hx-request": True, "hx_current_url": "http://127.0.0.1/board/"})
_c("filter-save-update-existing", "/board/filters/save/", "owner", form=[("board_id", "14"), ("name", "Everything")])
_c("filter-save-member-403", "/board/filters/save/", "member", form=[("board_id", "14"), ("name", "Nope")])
_c("filter-save-viewer-403", "/board/filters/save/", "viewer", form=[("board_id", "14"), ("name", "Nope")], **{"hx-request": True, "hx_current_url": "http://127.0.0.1/list/"})
_c("filter-save-outsider-404", "/board/filters/save/", "outsider", form=[("board_id", "14"), ("name", "Nope")])
_c("filter-save-agent-404", "/board/filters/save/", "agent", form=[("board_id", "14"), ("name", "Nope")])
_c("filter-save-signedout", "/board/filters/save/", None, form=[("board_id", "14"), ("name", "Nope")])
_c("filter-save-empty-name", "/board/filters/save/", "owner", form=[("board_id", "14"), ("name", "   ")])
_c("filter-save-csrf", "/board/filters/save/", "owner", form=[("board_id", "14"), ("name", "X")], csrf="wrong")
_c("filter-load-owner", "/board/filters/31/load/", "owner", form=[], **{"hx-request": True, "hx_current_url": "http://127.0.0.1/board/"})
_c("filter-load-member-list", "/board/filters/31/load/", "member", form=[], **{"hx-request": True, "hx_current_url": "http://127.0.0.1/list/"})
_c("filter-load-viewer", "/board/filters/30/load/", "viewer", form=[])
_c("filter-load-outsider-404", "/board/filters/31/load/", "outsider", form=[])
_c("filter-load-agent-404", "/board/filters/31/load/", "agent", form=[])
_c("filter-load-missing-404", "/board/filters/9999/load/", "owner", form=[])
_c("filter-load-signedout", "/board/filters/31/load/", None, form=[])
_c("filter-delete-owner", "/board/filters/31/delete/", "owner", form=[], **{"hx-request": True, "hx_current_url": "http://127.0.0.1/list/"})
_c("filter-delete-member-403", "/board/filters/31/delete/", "member", form=[])
_c("filter-delete-viewer-403", "/board/filters/30/delete/", "viewer", form=[])
_c("filter-delete-outsider-404", "/board/filters/31/delete/", "outsider", form=[])
_c("filter-delete-agent-404", "/board/filters/31/delete/", "agent", form=[])
_c("filter-delete-missing-404", "/board/filters/9999/delete/", "owner", form=[])
_c("filter-delete-csrf", "/board/filters/31/delete/", "owner", form=[], csrf="no_cookie")

# ---- lane hide ----
for role in ("owner", "member", "viewer", "outsider", "agent", None):
    _c(f"lane-hide-status-{role}", "/board/lanes/status:17/hide/", role, form=[],
       **({"hx-request": True, "hx_current_url": "http://127.0.0.1/list/"} if role == "viewer" else {}))
_c("lane-hide-field", "/board/lanes/field:10:opt-low/hide/", "member", form=[])
_c("lane-hide-bad-key", "/board/lanes/status:nope/hide/", "owner", form=[])
_c("lane-hide-bad-pk", "/board/lanes/status:9999/hide/", "owner", form=[])
_c("lane-hide-csrf", "/board/lanes/field:10:/hide/", "owner", form=[], csrf="no_token")

# ---- archive done ----
for role in ("owner", "member", "viewer", "outsider", "agent", None):
    _c(f"archive-done-{role}", "/board/archive-done/", role, form=[("board_id", "14")],
       **({"hx-request": True, "hx_current_url": "http://127.0.0.1/list/"} if role == "member" else {}))
_c("archive-done-bad-board", "/board/archive-done/", "owner", form=[("board_id", "nope")])
_c("archive-done-csrf", "/board/archive-done/", "owner", form=[("board_id", "14")], csrf="wrong")

# ---- layout ----
_c("layout-list-sort-group", "/list/layout/", "owner", form=[("board_id", "14"), ("sort", "due"), ("sort_dir", "desc"), ("group", "tag")], **{"hx-request": True, "hx_current_url": "http://127.0.0.1/list/"})
_c("layout-board-sort", "/list/layout/", "owner", form=[("board_id", "14"), ("sort", "title"), ("sort_dir", "asc")], **{"hx-request": True, "hx_current_url": "http://127.0.0.1/board/"})
_c("layout-props", "/list/layout/", "member", form=[("board_id", "14"), ("props_form", "1"), ("shown_props", ["id", "due", "assignee", "fields", "files"])], **{"hx-request": True, "hx_current_url": "http://127.0.0.1/list/"})
_c("layout-columns", "/list/layout/", "owner", form=[("board_id", "14"), ("columns", "field:10")], **{"hx-current-url": "http://127.0.0.1/board/"})
_c("layout-invalid", "/list/layout/", "owner", form=[("board_id", "14"), ("sort", "nonsense"), ("sort_dir", "up"), ("group", "nope"), ("columns", "bad")])
_c("layout-viewer", "/list/layout/", "viewer", form=[("board_id", "14"), ("sort", "title")], **{"hx_current_url": "http://127.0.0.1/list/"})
_c("layout-outsider", "/list/layout/", "outsider", form=[("board_id", "14")])
_c("layout-agent", "/list/layout/", "agent", form=[("board_id", "14")])
_c("layout-csrf", "/list/layout/", "owner", form=[("board_id", "14")], csrf="missing")
_c("layout-signedout", "/list/layout/", None, form=[("board_id", "14")])

# ---- group toggle ----
_c("group-toggle-collapse", "/list/groups/toggle/", "owner", form=[("board_id", "14"), ("key", "status:done")], **{"hx-request": True, "hx_current_url": "http://127.0.0.1/list/"})
_c("group-toggle-expand", "/list/groups/toggle/", "viewer", form=[("board_id", "14"), ("key", "status:19")], **{"hx-request": True, "hx_current_url": "http://127.0.0.1/list/"})
_c("group-toggle-invalid", "/list/groups/toggle/", "owner", form=[("board_id", "14"), ("key", "nope")])
_c("group-toggle-toolong", "/list/groups/toggle/", "owner", form=[("board_id", "14"), ("key", "x:" + "a" * 300)])
_c("group-toggle-outsider", "/list/groups/toggle/", "outsider", form=[("board_id", "14"), ("key", "status:17")])
_c("group-toggle-agent", "/list/groups/toggle/", "agent", form=[("board_id", "14"), ("key", "status:17")])
_c("group-toggle-signedout", "/list/groups/toggle/", None, form=[("board_id", "14"), ("key", "status:17")])


# ---- GET task detail / edit / panel / create / panel edit ----
for label, role, path in [
    ("detail-owner", "owner", "/board/tasks/100/"),
    ("detail-deps", "owner", "/board/tasks/109/"),
    ("detail-viewer", "viewer", "/board/tasks/100/"),
    ("detail-outsider", "outsider", "/board/tasks/100/"),
    ("detail-agent", "agent", "/board/tasks/100/"),
    ("detail-signedout", None, "/board/tasks/100/"),
    ("detail-missing", "owner", "/board/tasks/9999/"),
    ("detail-other-ws", "owner", "/board/tasks/200/"),
    ("detail-ws-header", "owner", "/board/tasks/200/"),
    ("detail-post-405", "owner", "/board/tasks/100/"),
    ("edit-owner", "owner", "/board/tasks/100/edit/"),
    ("edit-member", "member", "/board/tasks/106/edit/"),
    ("edit-viewer", "viewer", "/board/tasks/100/edit/"),
    ("edit-outsider", "outsider", "/board/tasks/100/edit/"),
    ("edit-signedout", None, "/board/tasks/100/edit/"),
    ("edit-post-405", "owner", "/board/tasks/100/edit/"),
    ("panel-owner", "owner", "/board/tasks/100/panel/"),
    ("panel-deps", "owner", "/board/tasks/109/panel/"),
    ("panel-claim", "owner", "/board/tasks/102/panel/"),
    ("panel-completed", "owner", "/board/tasks/101/panel/"),
    ("panel-member", "member", "/board/tasks/106/panel/"),
    ("panel-viewer", "viewer", "/board/tasks/100/panel/"),
    ("panel-outsider", "outsider", "/board/tasks/100/panel/"),
    ("panel-agent", "agent", "/board/tasks/100/panel/"),
    ("panel-signedout", None, "/board/tasks/100/panel/"),
    ("panel-missing", "owner", "/board/tasks/9999/panel/"),
    ("panel-post-405", "owner", "/board/tasks/100/panel/"),
    ("panel-edit-owner", "owner", "/board/tasks/100/panel/edit/"),
    ("panel-edit-member", "member", "/board/tasks/106/panel/edit/"),
    ("panel-edit-viewer", "viewer", "/board/tasks/100/panel/edit/"),
    ("panel-edit-outsider", "outsider", "/board/tasks/100/panel/edit/"),
    ("panel-edit-signedout", None, "/board/tasks/100/panel/edit/"),
    ("panel-create-get-owner", "owner", "/board/tasks/panel/create/"),
    ("panel-create-get-lane", "owner", "/board/tasks/panel/create/?lane=status:18"),
    ("panel-create-get-due", "owner", "/board/tasks/panel/create/?due_date=2026-11-05"),
    ("panel-create-get-fieldlane", "owner", "/board/tasks/panel/create/?lane=field:10:opt-low"),
    ("panel-create-get-member-mywork", "member", "/board/tasks/panel/create/"),
    ("panel-create-get-cal", "owner", "/board/tasks/panel/create/"),
    ("panel-create-get-viewer", "viewer", "/board/tasks/panel/create/"),
    ("panel-create-get-outsider", "outsider", "/board/tasks/panel/create/"),
    ("panel-create-get-signedout", None, "/board/tasks/panel/create/"),
]:
    kw = {}
    method = "GET"
    if label in ("detail-post-405", "edit-post-405", "panel-post-405"):
        method = "POST"
        kw["form"] = []
    if "mywork" in label:
        kw["hx_current_url"] = "http://127.0.0.1/my-work/"
    if label == "panel-create-get-cal":
        kw["hx_current_url"] = "http://127.0.0.1/calendar/"
    if label == "detail-ws-header":
        kw["workspace_header"] = "10"
    _c(label, path, role, method=method, **kw)


# ---- task create / update ----
for role in ("owner", "member", "viewer", "outsider", "agent", None):
    _c(f"task-create-{role}", "/board/tasks/create/", role, form=[("title", "New web task")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("task-create-done", "/board/tasks/create/", "owner", form=[("title", "Done creation"), ("status", "done")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
for mode in ("no_token", "form", "no_cookie"):
    _c(f"task-create-multipart-{mode}", "/board/tasks/create/", "owner", csrf=mode, multipart=True, form=[("title", "Multi & part + é 🚀 100%"), ("status", "todo"), ("tags", "a, b=c")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("bulk-multipart", "/list/bulk/", "owner", multipart=True, form=[("board_id", "14"), ("action", "due"), ("task_ids", "100"), ("task_ids", "109"), ("due", "today")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("task-create-multipart", "/board/tasks/create/", "owner", multipart=True, form=[("title", "Multi & part + é 🚀 100%"), ("status", "todo"), ("tags", "a, b=c")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("task-create-backlog", "/board/tasks/create/", "member", form=[("title", "Backlog creation"), ("status", "backlog")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("task-create-badstatus", "/board/tasks/create/", "owner", form=[("title", "Bad status creation"), ("status", "nope")])
_c("task-create-blank-title", "/board/tasks/create/", "owner", form=[("title", "   ")])
_c("task-create-no-title", "/board/tasks/create/", "owner", form=[])
_c("task-create-csrf", "/board/tasks/create/", "owner", form=[("title", "X")], csrf="no_token")
_c("task-create-ws-header", "/board/tasks/create/", "owner", form=[("title", "Personal create")], workspace_header="10", hx_request=True, hx_current_url="http://127.0.0.1/board/")

_c("task-update-owner", "/board/tasks/100/update/", "owner", form=[("title", "Plan the week v2"), ("notes", "line1\nline2 changed"), ("due_date", "2026-11-03"), ("tags", "home, urgent, new"), ("recurrence_days", "5"), ("recurrence_from", "due_date")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("task-update-member", "/board/tasks/106/update/", "member", form=[("title", "Recurring weekly edited"), ("notes", "note"), ("due_date", ""), ("tags", "a, b"), ("recurrence_days", ""), ("recurrence_from", "bogus")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("task-update-empty-title", "/board/tasks/100/update/", "owner", form=[("title", "   "), ("notes", "keep title"), ("due_date", "2026-11-02"), ("tags", "home"), ("recurrence_days", "0"), ("recurrence_from", "completion")])
_c("task-update-bad-due", "/board/tasks/100/update/", "owner", form=[("title", "X"), ("due_date", "nope")])
_c("task-update-viewer", "/board/tasks/100/update/", "viewer", form=[("title", "Nope")])
_c("task-update-outsider", "/board/tasks/100/update/", "outsider", form=[("title", "Nope")])
_c("task-update-agent", "/board/tasks/100/update/", "agent", form=[("title", "Agent edit"), ("notes", "agent notes"), ("due_date", "2026-11-04"), ("tags", "agent"), ("recurrence_days", "3"), ("recurrence_from", "completion")])
_c("task-update-signedout", "/board/tasks/100/update/", None, form=[("title", "X")])
_c("task-update-csrf", "/board/tasks/100/update/", "owner", form=[("title", "X")], csrf="wrong")
_c("task-update-missing", "/board/tasks/9999/update/", "owner", form=[("title", "X")])
_c("task-update-bad-rec", "/board/tasks/100/update/", "owner", form=[("title", "X"), ("recurrence_days", "99999")])


# ---- panel create POST ----
_c("pc-basic-board", "/board/tasks/panel/create/", "owner", form=[("title", "Panel created"), ("lane", "status:17")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("pc-full-board", "/board/tasks/panel/create/", "owner", form=[("title", "  Full panel task  "), ("notes", " line1\nline2  "), ("tags", "home, urgent, home"), ("due_date", "2026-11-05"), ("recurrence_days", "7"), ("recurrence_from", "due_date"), ("assignee", "2"), ("project", "30"), ("lane", "status:18"), ("field_f10", "opt-normal"), ("field_f12", "2"), ("field_reason_f12", "waiting on the draft"), ("field_f14", ""), ("field_f14", "yes"), ("field_f16", "text value")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("pc-done-lane", "/board/tasks/panel/create/", "member", form=[("title", "Created done"), ("lane", "status:20")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("pc-list", "/board/tasks/panel/create/", "member", form=[("title", "From list panel"), ("lane", "status:17")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("pc-mywork", "/board/tasks/panel/create/", "member", form=[("title", "From my work"), ("due_date", "2026-11-01")], hx_request=True, hx_current_url="http://127.0.0.1/my-work/")
_c("pc-calendar", "/board/tasks/panel/create/", "owner", form=[("title", "From calendar"), ("due_date", "2026-11-01")], hx_request=True, hx_current_url="http://127.0.0.1/calendar/?year=2026&month=11")
_c("pc-viewer", "/board/tasks/panel/create/", "viewer", form=[("title", "No")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("pc-outsider", "/board/tasks/panel/create/", "outsider", form=[("title", "Own space")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("pc-agent", "/board/tasks/panel/create/", "agent", form=[("title", "Agent panel"), ("lane", "status:17")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("pc-signedout", "/board/tasks/panel/create/", None, form=[("title", "No")])
_c("pc-no-title", "/board/tasks/panel/create/", "owner", form=[("notes", "keep me"), ("lane", "status:18")])
_c("pc-blank-title", "/board/tasks/panel/create/", "owner", form=[("title", "   "), ("notes", "keep me")])
_c("pc-bad-assignee", "/board/tasks/panel/create/", "owner", form=[("title", "Bad assignee"), ("assignee", "3"), ("notes", "keep")])
_c("pc-bad-assignee-str", "/board/tasks/panel/create/", "owner", form=[("title", "Bad assignee"), ("assignee", "who")])
_c("pc-bad-project-archived", "/board/tasks/panel/create/", "owner", form=[("title", "Bad proj"), ("project", "31")])
_c("pc-bad-project-missing", "/board/tasks/panel/create/", "owner", form=[("title", "Bad proj"), ("project", "999")])
_c("pc-bad-project-str", "/board/tasks/panel/create/", "owner", form=[("title", "Bad proj"), ("project", "abc")])
_c("pc-field-missing-reason", "/board/tasks/panel/create/", "owner", form=[("title", "Field err"), ("assignee", "2"), ("project", "30"), ("field_f12", "2")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("pc-field-bad-value", "/board/tasks/panel/create/", "owner", form=[("title", "Field err"), ("field_f10", "nope"), ("field_f13", "abc")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("pc-csrf", "/board/tasks/panel/create/", "owner", form=[("title", "X")], csrf="no_token")

_c("pcx-notes", "/board/tasks/panel/create/", "owner", form=[("title", "N"), ("notes", " line1\nline2  "), ("tags", "home, urgent, home")], hx_current_url="http://127.0.0.1/board/")
_c("pcx-assign", "/board/tasks/panel/create/", "owner", form=[("title", "A"), ("assignee", "2"), ("project", "30")], hx_current_url="http://127.0.0.1/board/")
_c("pcx-rec", "/board/tasks/panel/create/", "owner", form=[("title", "R"), ("due_date", "2026-11-05"), ("recurrence_days", "7"), ("recurrence_from", "due_date")], hx_current_url="http://127.0.0.1/board/")
_c("pcx-f10", "/board/tasks/panel/create/", "owner", form=[("title", "F10"), ("field_f10", "opt-normal")], hx_current_url="http://127.0.0.1/board/")
_c("pcx-f12", "/board/tasks/panel/create/", "owner", form=[("title", "F12"), ("field_f12", "2"), ("field_reason_f12", "waiting on the draft")], hx_current_url="http://127.0.0.1/board/")
_c("pcx-f14", "/board/tasks/panel/create/", "owner", form=[("title", "F14"), ("field_f14", ""), ("field_f14", "yes")], hx_current_url="http://127.0.0.1/board/")
_c("pcx-f16", "/board/tasks/panel/create/", "owner", form=[("title", "F16"), ("field_f16", "text value")], hx_current_url="http://127.0.0.1/board/")


# ---- panel update POST ----
_c("pu-full-board", "/board/tasks/100/panel/update/", "owner", form=[("title", "Plan the week v3"), ("notes", " updated\nnotes  "), ("due_date", "2026-11-04"), ("tags", "home, urgent, zed"), ("recurrence_days", "5"), ("recurrence_from", "due_date"), ("assignee", "1"), ("project", "32"), ("field_f10", "opt-low"), ("field_f12", "3"), ("field_reason_f12", "waiting for the plan"), ("field_f16", "new text")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("pu-list", "/board/tasks/100/panel/update/", "owner", form=[("title", "List updated"), ("notes", "note"), ("due_date", "2026-11-02"), ("tags", "home"), ("recurrence_days", ""), ("recurrence_from", "completion")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("pu-mywork", "/board/tasks/100/panel/update/", "owner", form=[("title", "My work updated"), ("notes", "note"), ("due_date", "2026-11-01"), ("tags", "home"), ("recurrence_days", ""), ("recurrence_from", "completion")], hx_request=True, hx_current_url="http://127.0.0.1/my-work/")
_c("pu-calendar", "/board/tasks/100/panel/update/", "owner", form=[("title", "Calendar updated"), ("notes", "note"), ("due_date", "2026-11-05"), ("tags", "home"), ("recurrence_days", ""), ("recurrence_from", "completion")], hx_request=True, hx_current_url="http://127.0.0.1/calendar/?year=2026&month=11")
_c("pu-member", "/board/tasks/106/update/", "member", form=[("title", "Member task card"), ("notes", "keep"), ("due_date", "2026-11-09"), ("tags", "repeat, x"), ("recurrence_days", "1"), ("recurrence_from", "completion")])
_c("pu-blank-title", "/board/tasks/100/panel/update/", "owner", form=[("title", "  "), ("notes", "keep title"), ("due_date", "2026-11-02"), ("tags", "home"), ("recurrence_days", ""), ("recurrence_from", "completion")])
_c("pu-preserve-assignee", "/board/tasks/100/panel/update/", "owner", form=[("title", "Keep assignee"), ("notes", "keep"), ("due_date", "2026-11-02"), ("tags", "home"), ("recurrence_days", ""), ("recurrence_from", "completion")])
_c("pu-unassign", "/board/tasks/100/panel/update/", "owner", form=[("title", "Unassign"), ("notes", "keep"), ("due_date", "2026-11-02"), ("tags", "home"), ("recurrence_days", ""), ("recurrence_from", "completion"), ("assignee", "")])
_c("pu-inbox", "/board/tasks/100/panel/update/", "owner", form=[("title", "Inbox it"), ("notes", "keep"), ("due_date", "2026-11-02"), ("tags", "home"), ("recurrence_days", ""), ("recurrence_from", "completion"), ("project", "")])
_c("pu-archived-keep", "/board/tasks/104/panel/update/", "owner", form=[("title", "Keep archived project"), ("notes", "keep"), ("due_date", "2026-10-31"), ("tags", "old"), ("recurrence_days", ""), ("recurrence_from", "completion"), ("project", "31")], hx_current_url="http://127.0.0.1/board/")
_c("pu-archived-new", "/board/tasks/100/panel/update/", "owner", form=[("title", "Bad archived"), ("project", "31")])
_c("pu-bad-assignee", "/board/tasks/100/panel/update/", "owner", form=[("title", "Bad assignee"), ("assignee", "3")])
_c("pu-bad-assignee-str", "/board/tasks/100/panel/update/", "owner", form=[("title", "Bad assignee"), ("assignee", "nope")])
_c("pu-bad-project", "/board/tasks/100/panel/update/", "owner", form=[("title", "Bad proj"), ("project", "999")])
_c("pu-bad-project-str", "/board/tasks/100/panel/update/", "owner", form=[("title", "Bad proj"), ("project", "nope")])
_c("pu-bad-due", "/board/tasks/100/panel/update/", "owner", form=[("title", "Bad due"), ("due_date", "2026-13-40")])
_c("pu-viewer", "/board/tasks/100/panel/update/", "viewer", form=[("title", "Nope")])
_c("pu-outsider", "/board/tasks/100/panel/update/", "outsider", form=[("title", "Nope")])
_c("pu-agent", "/board/tasks/100/panel/update/", "agent", form=[("title", "Agent panel update"), ("notes", "agent note"), ("due_date", "2026-11-02"), ("tags", "agent"), ("recurrence_days", "2"), ("recurrence_from", "completion"), ("assignee", "5")])
_c("pu-signedout", "/board/tasks/100/panel/update/", None, form=[("title", "X")])
_c("pu-csrf", "/board/tasks/100/panel/update/", "owner", form=[("title", "X")], csrf="wrong")
_c("pu-missing", "/board/tasks/9999/panel/update/", "owner", form=[("title", "X")])
_c("pu-field-error", "/board/tasks/100/panel/update/", "owner", form=[("title", "Field error task"), ("notes", "edited notes"), ("due_date", "2026-11-06"), ("tags", "home, urgent"), ("recurrence_days", "4"), ("recurrence_from", "due_date"), ("assignee", "1"), ("project", "32"), ("field_f12", "3")], hx_current_url="http://127.0.0.1/board/")
_c("pu-field-bad", "/board/tasks/100/panel/update/", "owner", form=[("title", "Field bad task"), ("notes", "edited notes"), ("due_date", "2026-11-06"), ("tags", "home, urgent"), ("recurrence_days", ""), ("recurrence_from", "completion"), ("field_f10", "nope")], hx_current_url="http://127.0.0.1/board/")
_c("pu-field-clear", "/board/tasks/100/panel/update/", "owner", form=[("title", "Clear field"), ("notes", "edited notes"), ("due_date", "2026-11-06"), ("tags", "home, urgent"), ("recurrence_days", ""), ("recurrence_from", "completion"), ("field_f10", "")], hx_current_url="http://127.0.0.1/board/")


# ---- task move ----
_c("tm-board-owner", "/board/tasks/100/move/", "owner", form=[("new_status", "in_progress")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tm-board-panel", "/board/tasks/100/move/", "owner", form=[("new_status", "done")], hx_request=True, hx_current_url="http://127.0.0.1/board/", hx_target="task-panel-content")
_c("tm-board-reopen", "/board/tasks/101/move/", "owner", form=[("new_status", "todo")], hx_request=True, hx_current_url="http://127.0.0.1/board/", hx_target="task-panel-content")
_c("tm-board-recur", "/board/tasks/106/move/", "owner", form=[("new_status", "done")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tm-board-recur-completion", "/board/tasks/108/move/", "owner", form=[("new_status", "done")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tm-board-recur-panel", "/board/tasks/106/move/", "owner", form=[("new_status", "done")], hx_request=True, hx_current_url="http://127.0.0.1/board/", hx_target="task-panel-content")
_c("tm-board-fieldlane", "/board/tasks/100/move/", "owner", form=[("new_status", ""), ("field_lane", "field:10:opt-low")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tm-board-fieldlane-ask", "/board/tasks/100/move/", "owner", form=[("new_status", ""), ("field_lane", "field:12:3")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tm-board-fieldlane-missing", "/board/tasks/100/move/", "owner", form=[("new_status", ""), ("field_lane", "field:20:opt-low")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tm-list", "/board/tasks/100/move/", "owner", form=[("new_status", "in_progress")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("tm-list-panel", "/board/tasks/100/move/", "owner", form=[("new_status", "done")], hx_request=True, hx_current_url="http://127.0.0.1/list/", hx_target="task-panel-content")
_c("tm-mywork", "/board/tasks/100/move/", "owner", form=[("new_status", "done")], hx_request=True, hx_current_url="http://127.0.0.1/my-work/")
_c("tm-mywork-panel", "/board/tasks/100/move/", "owner", form=[("new_status", "in_progress")], hx_request=True, hx_current_url="http://127.0.0.1/my-work/", hx_target="task-panel-content")
_c("tm-calendar", "/board/tasks/100/move/", "owner", form=[("new_status", "in_progress")], hx_request=True, hx_current_url="http://127.0.0.1/calendar/?year=2026&month=11")
_c("tm-calendar-panel", "/board/tasks/100/move/", "owner", form=[("new_status", "done")], hx_request=True, hx_current_url="http://127.0.0.1/calendar/?year=2026&month=11", hx_target="task-panel-content")
_c("tm-calendar-fieldlane", "/board/tasks/100/move/", "owner", form=[("new_status", ""), ("field_lane", "field:10:opt-low")], hx_request=True, hx_current_url="http://127.0.0.1/calendar/?year=2026&month=11")
_c("tm-bad-status", "/board/tasks/100/move/", "owner", form=[("new_status", "nope")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tm-empty-status", "/board/tasks/100/move/", "owner", form=[], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tm-viewer", "/board/tasks/100/move/", "viewer", form=[("new_status", "done")])
_c("tm-outsider", "/board/tasks/100/move/", "outsider", form=[("new_status", "done")])
_c("tm-agent", "/board/tasks/100/move/", "agent", form=[("new_status", "in_progress")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tm-signedout", "/board/tasks/100/move/", None, form=[("new_status", "done")])
_c("tm-csrf", "/board/tasks/100/move/", "owner", form=[("new_status", "done")], csrf="no_token")
_c("tm-missing", "/board/tasks/9999/move/", "owner", form=[("new_status", "done")])


# ---- task delete ----
_c("td-board", "/board/tasks/100/delete/", "owner", form=[], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("td-board-panel", "/board/tasks/100/delete/", "owner", form=[], hx_request=True, hx_current_url="http://127.0.0.1/board/", hx_target="task-panel-content")
_c("td-board-attach", "/board/tasks/110/delete/", "owner", form=[], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("td-list", "/board/tasks/100/delete/", "owner", form=[], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("td-mywork", "/board/tasks/100/delete/", "owner", form=[], hx_request=True, hx_current_url="http://127.0.0.1/my-work/")
_c("td-calendar", "/board/tasks/100/delete/", "owner", form=[], hx_request=True, hx_current_url="http://127.0.0.1/calendar/?year=2026&month=11")
_c("td-viewer", "/board/tasks/100/delete/", "viewer", form=[])
_c("td-outsider", "/board/tasks/100/delete/", "outsider", form=[])
_c("td-agent", "/board/tasks/100/delete/", "agent", form=[], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("td-signedout", "/board/tasks/100/delete/", None, form=[])
_c("td-csrf", "/board/tasks/100/delete/", "owner", form=[], csrf="no_cookie")
_c("td-missing", "/board/tasks/9999/delete/", "owner", form=[])


# ---- task workspace / project move ----
_c("tw-refile-same", "/board/tasks/100/workspace/", "owner", form=[("destination", "project:32")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tw-refile-inbox", "/board/tasks/100/workspace/", "owner", form=[("destination", "inbox:14")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tw-same-noop", "/board/tasks/100/workspace/", "owner", form=[("destination", "project:30")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tw-refile-list", "/board/tasks/100/workspace/", "owner", form=[("destination", "project:32")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("tw-refile-mywork", "/board/tasks/100/workspace/", "owner", form=[("destination", "project:32")], hx_request=True, hx_current_url="http://127.0.0.1/my-work/")
_c("tw-cross-personal", "/board/tasks/100/workspace/", "owner", form=[("destination", "inbox:10")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tw-cross-project", "/board/tasks/100/workspace/", "owner", form=[("destination", "project:40")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tw-cross-no-project-fielddrop", "/board/tasks/102/workspace/", "owner", form=[("workspace", "10")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tw-cross-mywork", "/board/tasks/100/workspace/", "owner", form=[("destination", "inbox:10")], hx_request=True, hx_current_url="http://127.0.0.1/my-work/")
_c("tw-cross-list", "/board/tasks/100/workspace/", "owner", form=[("destination", "inbox:10")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("tw-cross-calendar", "/board/tasks/100/workspace/", "owner", form=[("destination", "inbox:10")], hx_request=True, hx_current_url="http://127.0.0.1/calendar/?year=2026&month=11")
_c("tw-cross-deps", "/board/tasks/110/workspace/", "owner", form=[("destination", "inbox:10")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tw-member-personal", "/board/tasks/100/workspace/", "member", form=[("destination", "inbox:11")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tw-agent-personal", "/board/tasks/100/workspace/", "agent", form=[("destination", "inbox:10")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tw-forbidden-target", "/board/tasks/100/workspace/", "owner", form=[("destination", "inbox:12")])
_c("tw-target-missing-ws", "/board/tasks/100/workspace/", "owner", form=[("destination", "inbox:999")])
_c("tw-target-none", "/board/tasks/100/workspace/", "owner", form=[("destination", "inbox:")])
_c("tw-target-empty", "/board/tasks/100/workspace/", "owner", form=[])
_c("tw-target-abc", "/board/tasks/100/workspace/", "owner", form=[("destination", "abc")])
_c("tw-target-project-missing", "/board/tasks/100/workspace/", "owner", form=[("destination", "project:999")])
_c("tw-target-project-archived", "/board/tasks/100/workspace/", "owner", form=[("destination", "project:31")])
_c("tw-target-project-other-ws", "/board/tasks/100/workspace/", "owner", form=[("destination", "project:42")])
_c("tw-target-weird", "/board/tasks/100/workspace/", "owner", form=[("destination", "foo:14")])
_c("tw-dest-empty-workspace", "/board/tasks/100/workspace/", "owner", form=[("destination", ""), ("workspace", "10")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("tw-viewer", "/board/tasks/100/workspace/", "viewer", form=[("destination", "project:32")])
_c("tw-outsider", "/board/tasks/100/workspace/", "outsider", form=[("destination", "inbox:13")])
_c("tw-signedout", "/board/tasks/100/workspace/", None, form=[("destination", "inbox:10")])
_c("tw-csrf", "/board/tasks/100/workspace/", "owner", form=[("destination", "inbox:10")], csrf="no_token")
_c("tw-missing-task", "/board/tasks/9999/workspace/", "owner", form=[("destination", "inbox:10")])


# ---- dependencies ----
_c("dep-add-blocks", "/board/tasks/100/dependencies/", "owner", form=[("op", "add"), ("direction", "blocks"), ("task", "110")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-add-blockedby", "/board/tasks/100/dependencies/", "owner", form=[("op", "add"), ("direction", "blocked_by"), ("task", "#110 Blocked task")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-title-match", "/board/tasks/109/dependencies/", "owner", form=[("op", "add"), ("direction", "blocks"), ("task", "Search plan target")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-title-nomatch", "/board/tasks/109/dependencies/", "owner", form=[("op", "add"), ("direction", "blocks"), ("task", "No such title")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-remove-blockedby", "/board/tasks/109/dependencies/", "owner", form=[("op", "remove"), ("direction", "blocked_by"), ("task", "100")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-remove-blocks", "/board/tasks/100/dependencies/", "owner", form=[("op", "remove"), ("direction", "blocks"), ("task", "#109 Blocked task 🚧")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-duplicate", "/board/tasks/100/dependencies/", "owner", form=[("op", "add"), ("direction", "blocks"), ("task", "109")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-cycle", "/board/tasks/109/dependencies/", "owner", form=[("op", "add"), ("direction", "blocks"), ("task", "100")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-self", "/board/tasks/100/dependencies/", "owner", form=[("op", "add"), ("direction", "blocks"), ("task", "100")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-bad-direction", "/board/tasks/100/dependencies/", "owner", form=[("op", "add"), ("direction", "nope"), ("task", "110")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-not-linked", "/board/tasks/100/dependencies/", "owner", form=[("op", "remove"), ("direction", "blocks"), ("task", "101")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-missing-num", "/board/tasks/100/dependencies/", "owner", form=[("op", "add"), ("direction", "blocks"), ("task", "#999")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-cross-ws-num", "/board/tasks/100/dependencies/", "owner", form=[("op", "add"), ("direction", "blocks"), ("task", "200")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-list", "/board/tasks/100/dependencies/", "owner", form=[("op", "add"), ("direction", "blocks"), ("task", "110")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("dep-mywork", "/board/tasks/100/dependencies/", "owner", form=[("op", "add"), ("direction", "blocks"), ("task", "110")], hx_request=True, hx_current_url="http://127.0.0.1/my-work/")
_c("dep-calendar", "/board/tasks/100/dependencies/", "owner", form=[("op", "add"), ("direction", "blocks"), ("task", "110")], hx_request=True, hx_current_url="http://127.0.0.1/calendar/?year=2026&month=11")
_c("dep-agent", "/board/tasks/100/dependencies/", "agent", form=[("op", "add"), ("direction", "blocks"), ("task", "110")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("dep-viewer", "/board/tasks/100/dependencies/", "viewer", form=[("op", "add"), ("direction", "blocks"), ("task", "110")])
_c("dep-outsider", "/board/tasks/100/dependencies/", "outsider", form=[("op", "add"), ("direction", "blocks"), ("task", "110")])
_c("dep-signedout", "/board/tasks/100/dependencies/", None, form=[("op", "add"), ("direction", "blocks"), ("task", "110")])
_c("dep-csrf", "/board/tasks/100/dependencies/", "owner", form=[("op", "add"), ("direction", "blocks"), ("task", "110")], csrf="no_token")
_c("dep-missing-task", "/board/tasks/9999/dependencies/", "owner", form=[("op", "add"), ("direction", "blocks"), ("task", "110")])


# ---- comments ----
_c("cm-create-owner", "/board/tasks/100/comments/", "owner", form=[("body", "New comment body")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("cm-create-member", "/board/tasks/100/comments/", "member", form=[("body", "  Member **bold** comment  ")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("cm-create-agent", "/board/tasks/100/comments/", "agent", form=[("body", "Agent comment")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("cm-create-markdown", "/board/tasks/100/comments/", "owner", form=[("body", "- [x] done\n- [ ] <img src=x onerror=alert(1)> evil\n\n**bold** [link](https://example.com) and `code` 🙂")], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("cm-create-empty", "/board/tasks/100/comments/", "owner", form=[("body", "   ")])
_c("cm-create-no-body", "/board/tasks/100/comments/", "owner", form=[])
_c("cm-create-viewer", "/board/tasks/100/comments/", "viewer", form=[("body", "No")])
_c("cm-create-outsider", "/board/tasks/100/comments/", "outsider", form=[("body", "No")])
_c("cm-create-signedout", "/board/tasks/100/comments/", None, form=[("body", "No")])
_c("cm-create-csrf", "/board/tasks/100/comments/", "owner", form=[("body", "X")], csrf="wrong")
_c("cm-create-missing-task", "/board/tasks/9999/comments/", "owner", form=[("body", "X")])
_c("cm-create-badfile", "/board/tasks/100/comments/", "owner", form=[("body", ""), ("file_ids", "not-a-uuid")])
_c("cm-create-body-badfile", "/board/tasks/100/comments/", "owner", form=[("body", "Keep with error"), ("file_ids", "not-a-uuid")])
_c("cm-create-missingfile", "/board/tasks/100/comments/", "owner", form=[("body", ""), ("file_ids", "11111111-1111-4111-8111-111111111111")])
_c("cm-create-existingfile", "/board/tasks/100/comments/", "owner", form=[("body", "with file"), ("file_ids", "11111111-1111-4111-8111-111111111111")])
_c("cm-create-otherfile", "/board/tasks/100/comments/", "owner", form=[("body", ""), ("file_ids", "44444444-4444-4444-8444-444444444444")])
_c("cm-delete-owner", "/board/tasks/100/comments/600/delete/", "owner", form=[], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("cm-delete-member", "/board/tasks/100/comments/600/delete/", "member", form=[], hx_request=True, hx_current_url="http://127.0.0.1/board/")
_c("cm-delete-viewer", "/board/tasks/100/comments/600/delete/", "viewer", form=[])
_c("cm-delete-outsider", "/board/tasks/100/comments/600/delete/", "outsider", form=[])
_c("cm-delete-agent", "/board/tasks/100/comments/600/delete/", "agent", form=[])
_c("cm-delete-signedout", "/board/tasks/100/comments/600/delete/", None, form=[])
_c("cm-delete-csrf", "/board/tasks/100/comments/600/delete/", "owner", form=[], csrf="no_token")
_c("cm-delete-missing", "/board/tasks/100/comments/9999/delete/", "owner", form=[])
_c("cm-delete-wrong-task", "/board/tasks/110/comments/600/delete/", "owner", form=[])


# ---- reorder ----
_c("ro-owner", "/board/tasks/reorder/", "owner", json={"order": [101, 100, 9999]}, headers={"content-type": "application/json"})
_c("ro-empty-order", "/board/tasks/reorder/", "owner", json={}, headers={"content-type": "application/json"})
_c("ro-empty-list", "/board/tasks/reorder/", "owner", json={"order": []}, headers={"content-type": "application/json"})
_c("ro-string-ids", "/board/tasks/reorder/", "owner", json={"order": ["101", "100"]}, headers={"content-type": "application/json"})
_c("ro-duplicate", "/board/tasks/reorder/", "owner", json={"order": [100, 101, 100]}, headers={"content-type": "application/json"})
_c("ro-agent", "/board/tasks/reorder/", "agent", json={"order": [101, 100]}, headers={"content-type": "application/json"})
_c("ro-outsider", "/board/tasks/reorder/", "outsider", json={"order": [207, 206]}, headers={"content-type": "application/json"})
_c("ro-viewer", "/board/tasks/reorder/", "viewer", json={"order": [100]}, headers={"content-type": "application/json"})
_c("ro-signedout", "/board/tasks/reorder/", None, json={"order": [100]}, headers={"content-type": "application/json"})
_c("ro-csrf", "/board/tasks/reorder/", "owner", json={"order": [100]}, csrf="no_token", headers={"content-type": "application/json"})
_c("ro-bad-json", "/board/tasks/reorder/", "owner", body="{bad", content_type="application/json")
_c("ro-list-body", "/board/tasks/reorder/", "owner", json=[], headers={"content-type": "application/json"})
_c("ro-get-405", "/board/tasks/reorder/", "owner", method="GET")

# ---- list bulk ----
_c("bulk-move-same", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "move"), ("task_ids", ["100", "109"]), ("destination", "project:32")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-move-already", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "move"), ("task_ids", ["100", "109"]), ("destination", "project:30")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-move-cross", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "move"), ("task_ids", ["100"]), ("destination", "inbox:10")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-move-forbidden-target", "/list/bulk/", "member", form=[("board_id", "14"), ("action", "move"), ("task_ids", ["100"]), ("destination", "inbox:10")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-move-baddest", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "move"), ("task_ids", ["100"]), ("destination", "nope")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-move-archproj", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "move"), ("task_ids", ["100"]), ("destination", "project:31")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-due-today", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "due"), ("task_ids", ["100", "109"]), ("due", "today")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-due-tomorrow", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "due"), ("task_ids", ["100"]), ("due", "tomorrow")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-due-nextweek", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "due"), ("task_ids", ["100"]), ("due", "next_week")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-due-none", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "due"), ("task_ids", ["100"]), ("due", "none")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-due-pick", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "due"), ("task_ids", ["100"]), ("due", "pick"), ("due_date", "2026-12-24")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-due-pick-bad", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "due"), ("task_ids", ["100"]), ("due", "pick"), ("due_date", "nope")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-due-bad", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "due"), ("task_ids", ["100"]), ("due", "nope")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-status", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "status"), ("task_ids", ["100", "101"]), ("status", "in_progress")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-status-same", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "status"), ("task_ids", ["100", "101"]), ("status", "todo")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-status-bad", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "status"), ("task_ids", ["100"]), ("status", "nope")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-complete", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "complete"), ("task_ids", ["100", "106", "108"])], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-action-bad", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "nope"), ("task_ids", ["100"])], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-no-tasks", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "complete"), ("task_ids", ["200"])], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-bad-ids", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "complete"), ("task_ids", ["abc", "0"])], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-other-board", "/list/bulk/", "owner", form=[("board_id", "10"), ("action", "complete"), ("task_ids", ["100"])], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-other-board-own", "/list/bulk/", "owner", form=[("board_id", "10"), ("action", "complete"), ("task_ids", ["200"])], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("bulk-viewer", "/list/bulk/", "viewer", form=[("board_id", "14"), ("action", "complete"), ("task_ids", ["100"])])
_c("bulk-outsider", "/list/bulk/", "outsider", form=[("board_id", "14"), ("action", "complete"), ("task_ids", ["100"])])
_c("bulk-agent", "/list/bulk/", "agent", form=[("board_id", "14"), ("action", "complete"), ("task_ids", ["100"])])
_c("bulk-signedout", "/list/bulk/", None, form=[("board_id", "14"), ("action", "complete"), ("task_ids", ["100"])])
_c("bulk-csrf", "/list/bulk/", "owner", form=[("board_id", "14"), ("action", "complete"), ("task_ids", ["100"])], csrf="no_token")
_c("bulk-bad-board", "/list/bulk/", "owner", form=[("board_id", "999"), ("action", "complete"), ("task_ids", ["100"])])

# ---- list move workspace ----
_c("lm-move-project", "/list/move-workspace/", "owner", form=[("board_id", "14"), ("task_ids", ["100", "109"]), ("destination", "project:32")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("lm-move-partial", "/list/move-workspace/", "owner", form=[("board_id", "14"), ("task_ids", ["100", "109"]), ("destination", "project:30")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("lm-move-cross", "/list/move-workspace/", "owner", form=[("board_id", "14"), ("task_ids", ["100"]), ("destination", "inbox:10")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("lm-move-baddest", "/list/move-workspace/", "owner", form=[("board_id", "14"), ("task_ids", ["100"]), ("destination", "nope")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("lm-move-target-forbidden", "/list/move-workspace/", "member", form=[("board_id", "14"), ("task_ids", ["100"]), ("destination", "inbox:10")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("lm-move-other-board", "/list/move-workspace/", "owner", form=[("board_id", "10"), ("task_ids", ["100"]), ("destination", "inbox:10")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("lm-move-empty-tasks", "/list/move-workspace/", "owner", form=[("board_id", "14"), ("task_ids", ["abc"]), ("destination", "inbox:10")], hx_request=True, hx_current_url="http://127.0.0.1/list/")
_c("lm-viewer", "/list/move-workspace/", "viewer", form=[("board_id", "14"), ("task_ids", ["100"]), ("destination", "inbox:10")])
_c("lm-outsider", "/list/move-workspace/", "outsider", form=[("board_id", "14"), ("task_ids", ["100"]), ("destination", "inbox:10")])
_c("lm-agent", "/list/move-workspace/", "agent", form=[("board_id", "14"), ("task_ids", ["100"]), ("destination", "inbox:10")])
_c("lm-signedout", "/list/move-workspace/", None, form=[("board_id", "14"), ("task_ids", ["100"]), ("destination", "inbox:10")])
_c("lm-csrf", "/list/move-workspace/", "owner", form=[("board_id", "14"), ("task_ids", ["100"]), ("destination", "inbox:10")], csrf="wrong")
_c("lm-bad-board", "/list/move-workspace/", "owner", form=[("board_id", "999"), ("task_ids", ["100"]), ("destination", "inbox:10")])


# ---- /home/ and /login/logout/ ----
for _r in ("owner", "member", "viewer", "outsider", "agent", None):
    _c(f"home-{_r}", "/home/", _r, method="GET")
_c("logout-owner", "/login/logout/", "owner", form=[])
_c("logout-csrf", "/login/logout/", "owner", form=[], csrf="no_cookie")
_c("logout-get-405", "/login/logout/", "owner", method="GET")
_c("logout-options", "/login/logout/", "owner", method="OPTIONS")
_c("logout-signedout-csrf", "/login/logout/", None, form=[], csrf="wrong")
_c("logout-signedout", "/login/logout/", None, form=[])


# ---- inactive user (is_active=0) must get only login redirects ----
_c("inactive-panel-get", "/board/tasks/100/panel/", "member", method="GET", deactivate=True)
_c("inactive-board-post", "/board/filter/", "member", form=[("board_id", "14"), ("q", "plan")], deactivate=True)
_c("inactive-board-page", "/board/", "member", method="GET", deactivate=True)
_c("inactive-home", "/home/", "member", method="GET", deactivate=True)
_c("inactive-comment-create", "/board/tasks/100/comments/", "member", form=[("body", "Should not")], deactivate=True)

# ---- documented Django bug fixes (allowed differences in check_actions) ----
_c("pu-clear-due-bug1", "/board/tasks/100/panel/update/", "owner", form=[("title", "Clear due"), ("notes", "keep"), ("due_date", ""), ("tags", "home, urgent"), ("recurrence_days", ""), ("recurrence_from", "completion")], hx_request=True, hx_current_url="http://127.0.0.1/board/", allow_bug=["#1"])
_c("pc-bad-due-bug4", "/board/tasks/panel/create/", "owner", form=[("title", "Bad due"), ("due_date", "not-a-date"), ("tags", ""), ("recurrence_from", "completion")], hx_request=True, hx_current_url="http://127.0.0.1/board/", allow_bug=["#4"])
_c("pc-bad-rec-bug12", "/board/tasks/panel/create/", "owner", form=[("title", "Bad rec"), ("recurrence_days", "99999"), ("recurrence_from", "completion")], hx_request=True, hx_current_url="http://127.0.0.1/board/", allow_bug=["#12"])
_c("pu-bad-rec-bug12", "/board/tasks/100/panel/update/", "owner", form=[("title", "Bad rec"), ("notes", "keep"), ("due_date", "2026-11-02"), ("tags", "home"), ("recurrence_days", "99999"), ("recurrence_from", "completion")], allow_bug=["#12"])


UI_JS = r"""
import fs from "node:fs";
import { pathToFileURL } from "node:url";
const cfg = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const pw = await import(pathToFileURL(cfg.playwright).href);
const chromium = pw.chromium ?? pw.default?.chromium;
const browser = await chromium.launch({ headless: true, args: ["--disable-gpu", "--font-render-hinting=none", "--force-color-profile=srgb"], ...(cfg.chrome ? { executablePath: cfg.chrome } : {}) });
async function one(side) {
  const base = cfg[side + "Base"];
  const token = cfg[side + "Token"];
  const ctx = await browser.newContext({
    viewport: { width: 1366, height: 768 }, colorScheme: "light", reducedMotion: "reduce", locale: "en-US", timezoneId: "UTC",
    extraHTTPHeaders: { "x-vtodo-now": String(cfg.nowSec) },
  });
  await ctx.addCookies([{ name: "sessionid", value: token, url: base }]);
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push("pageerror: " + e.message));
  page.on("console", (m) => { if (m.type() === "error") errors.push("console: " + m.text()); });
  await page.goto(base + "/board/", { waitUntil: "load", timeout: 60000 });
  await page.evaluate(() => document.fonts ? document.fonts.ready : null);
  await page.waitForTimeout(120);
  // open a task panel from the card title button
  await page.locator(".task-title-btn[data-opens-panel]").first().click();
  await page.waitForSelector("#task-panel-content .task-panel-header", { timeout: 15000 });
  await page.evaluate(() => { if (document.activeElement) document.activeElement.blur(); });
  await page.waitForTimeout(180);
  await page.screenshot({ path: cfg.out + "/" + side + "-panel.png", animations: "disabled", caret: "hide" });
  // close it
  await page.locator("#task-panel-content [data-close-panel]").first().click();
  await page.waitForTimeout(120);
  // filter menu
  await page.locator("[data-filter-trigger]").click();
  await page.waitForSelector("[data-filter-menu].open", { timeout: 5000 });
  await page.evaluate(() => { if (document.activeElement) document.activeElement.blur(); });
  await page.waitForTimeout(120);
  await page.screenshot({ path: cfg.out + "/" + side + "-filter-menu.png", animations: "disabled", caret: "hide" });
  await page.keyboard.press("Escape");
  await page.waitForTimeout(80);
  // display menu
  await page.locator('button[aria-label="Display"]').click();
  await page.waitForSelector(".display-popover.open", { timeout: 5000 });
  await page.evaluate(() => { if (document.activeElement) document.activeElement.blur(); });
  await page.waitForTimeout(120);
  await page.screenshot({ path: cfg.out + "/" + side + "-display-menu.png", animations: "disabled", caret: "hide" });
  await page.keyboard.press("Escape");
  await ctx.close();
  return errors;
}
const out = { django: [], worker: [] };
try {
  out.django = await one("django");
  out.worker = await one("worker");
} finally {
  await browser.close();
}
console.log(JSON.stringify(out));
process.exit((out.django.length || out.worker.length) ? 2 : 0);
"""


def run_ui_checks(servers, meta):
    probs = []
    pw_path = next((p for p in cp.PLAYWRIGHT_CANDIDATES if p and os.path.exists(p)), "")
    if not pw_path:
        return ["playwright module not found"]
    chrome = next((p for p in cp.CHROME_CANDIDATES if p and os.path.exists(p)), "")
    out_dir = WORK / "ui-shots"
    out_dir.mkdir(parents=True, exist_ok=True)
    (WORK / "ui_check.mjs").write_text(UI_JS)
    cfg = {
        "playwright": pw_path, "chrome": chrome, "out": str(out_dir), "nowSec": FIXED_SEC,
        "djangoBase": f"http://127.0.0.1:{servers.django_port}", "djangoToken": meta["sessions"]["owner"]["django"],
        "workerBase": f"http://127.0.0.1:{servers.worker_port}", "workerToken": meta["sessions"]["owner"]["port"],
    }
    cfg_path = WORK / "ui_check.json"
    cfg_path.write_text(json.dumps(cfg))
    r = cp.run(["node", str(WORK / "ui_check.mjs"), str(cfg_path)], cwd=ROOT, timeout=180)
    if r.returncode != 0:
        probs.append(f"ui browser failed ({r.returncode}): {(r.stdout or '')[-600:]} {(r.stderr or '')[-600:]}")
    else:
        try:
            res = json.loads((r.stdout or "").strip().splitlines()[-1])
            for side in ("django", "worker"):
                if res.get(side):
                    probs.append(f"ui {side} console/page errors: {res[side][:4]}")
        except Exception as err:
            probs.append(f"ui parse failed: {err}")
    for name in ("panel", "filter-menu", "display-menu"):
        op = out_dir / f"django-{name}.png"
        wp = out_dir / f"worker-{name}.png"
        if not op.exists() or not wp.exists():
            probs.append(f"ui screenshot missing {name}")
            continue
        res = cp.compare_png(op, wp)
        if res.get("error"):
            probs.append(f"ui {name} screenshot: {res['error']}")
            print(f"EXTRA UI {name}: FAIL {res['error']}")
        elif res["pixels"] and res["max_delta"] > 1:
            probs.append(f"ui {name} pixel diff {res['pixels']} bbox={res['bbox']} max_delta={res['max_delta']}")
            print(f"EXTRA UI {name}: FAIL pixels={res['pixels']} bbox={res['bbox']} max_delta={res['max_delta']}")
        else:
            print(f"EXTRA UI {name}: PASS" + (f" (allowed antialias {res['pixels']}px delta {res['max_delta']})" if res["pixels"] else ""))
    return probs


def open_worker(port):
    """Until it is opened, the app answers 503 to everything."""
    r = fetch_raw(port, "POST", "/_load/open", {"x-loader-token": "test-loader-secret", "content-type": "application/json"}, body="{}")
    if r["status"] != 200:
        raise RuntimeError(f"open failed {r['status']}: {r['body'][:400]!r}")


def main():
    cp.wait_memory(3.0)
    args = sys.argv[1:]
    no_build = "--no-build" in args
    keep = "--keep" in args
    extra_only = "--extra" in args
    only = []
    for i, a in enumerate(args):
        if a == "--only" and i + 1 < len(args):
            only.append(args[i + 1])
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    failed = []
    pg_name = f"{PG_PREFIX}-{os.getpid()}-{os.urandom(2).hex()}"
    pg_port = cp.free_port()
    servers = None
    helper = None
    started_container = False
    try:
        if not no_build:
            log("building worker static bundle and wasm ...")
            env = os.environ.copy()
            env["PATH"] = os.path.expanduser("~/.blood/bin") + os.pathsep + env.get("PATH", "")
            r = cp.run(["node", "tools/static.mjs"], cwd=ROOT, env=env)
            if r.returncode:
                raise RuntimeError(f"static build failed:\n{r.stdout}\n{r.stderr}")
            r = cp.run(["npx", "artery", "build"], cwd=ROOT, env=env)
            if r.returncode:
                raise RuntimeError(f"artery build failed:\n{r.stdout}\n{r.stderr}")
        (WORK / "actions_settings.py").write_text(SETTINGS_PY)
        (WORK / "freeze_asgi.py").write_text(FREEZE_ASGI_PY)
        image = cp.run(["docker", "image", "inspect", "postgres:17"])
        if image.returncode != 0:
            raise RuntimeError("docker image postgres:17 is not present locally")
        log(f"starting throwaway Postgres {pg_name} on 127.0.0.1:{pg_port} (--rm)")
        r = cp.run([
            "docker", "run", "-d", "--rm", "--name", pg_name, "--memory=512m", "--cpus=2",
            "--tmpfs", "/var/lib/postgresql/data:rw",
            "-p", f"127.0.0.1:{pg_port}:5432", "-e", "POSTGRES_PASSWORD=pages", "-e", "POSTGRES_DB=vtodo", "postgres:17",
        ])
        if r.returncode != 0:
            raise RuntimeError(f"could not start Postgres:\n{r.stderr}")
        started_container = True
        deadline = time.time() + 90
        while time.time() < deadline:
            if cp.run(["docker", "exec", pg_name, "pg_isready", "-U", "postgres"]).returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("throwaway Postgres did not become ready")
        db_env = os.environ.copy()
        db_env.update({
            "DJANGO_SETTINGS_MODULE": "actions_settings",
            "CHECK_PAGES_WORK": str(WORK),
            "FIXED_NOW_MS": str(FIXED_MS),
            "PYTHONPATH": f"{WORK}:{APP}",
            "DATABASE_URL": f"postgres://postgres:pages@127.0.0.1:{pg_port}/vtodo",
            "SECRET_KEY": "check-pages-secret-key-not-production-0123456789",
            "INTEGRATIONS_ENCRYPTION_KEY": "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=",
            "ADMIN_EMAILS": "owner@example.test",
            "VTODO_APP": APP,
        })
        log("migrating Django, collecting static and seeding the fixture ...")
        for sub in (["manage.py", "migrate", "--noinput"], ["manage.py", "collectstatic", "--noinput", "--clear", "-v", "0"]):
            r = cp.run([VENV_PY, *sub], cwd=APP, env=db_env)
            if r.returncode:
                raise RuntimeError(f"Django {' '.join(sub)} failed:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
        r = cp.run([VENV_PY, os.path.join(HERE, "seed_pages.py")], cwd=APP, env=db_env)
        if r.returncode:
            raise RuntimeError(f"seed failed:\n{r.stdout[-2000:]}\n{r.stderr[-4000:]}")
        log(r.stdout.strip())
        for extra in EXTRA_SEEDS:
            r = cp.run([VENV_PY, extra], cwd=APP, env=db_env)
            if r.returncode:
                raise RuntimeError(f"seed {extra} failed:\n{r.stdout[-2000:]}\n{r.stderr[-4000:]}")
            log(r.stdout.strip())
        meta = json.loads((WORK / "meta.json").read_text())
        dump = WORK / "dump"
        r = cp.run([VENV_PY, os.path.join(ROOT, "move", "export.py"), "--out", str(dump)], cwd=APP, env=db_env)
        if r.returncode:
            raise RuntimeError(f"export failed:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
        r = cp.run(["docker", "exec", pg_name, "createdb", "-U", "postgres", "-T", "vtodo", "vtodo_base"])
        if r.returncode:
            raise RuntimeError(f"createdb template failed:\n{r.stdout}\n{r.stderr}")
        servers = ActionsServers(work=WORK, pg_name=pg_name, pg_port=pg_port)
        servers.start_django()
        servers.start_worker(
            vupload_url=os.environ.get("VTODO_CHECK_VUPLOAD_URL", ""),
            vupload_key=os.environ.get("VTODO_CHECK_VUPLOAD_KEY", ""),
            vupload_fake_url=os.environ.get("VTODO_CHECK_VUPLOAD_FAKE_URL", ""),
            vupload_origin=os.environ.get("VTODO_CHECK_VUPLOAD_ORIGIN", ""),
        )
        log(f"Django 127.0.0.1:{servers.django_port} and Worker 127.0.0.1:{servers.worker_port} ready")
        r = cp.run([
            VENV_PY, os.path.join(ROOT, "move", "load.py"), "--url", f"http://127.0.0.1:{servers.worker_port}",
            "--dump", str(dump), "--token", "test-loader-secret", "--run", f"actions-{os.getpid()}", "--batch", "40",
        ], cwd=APP, env=db_env)
        if r.returncode:
            raise RuntimeError(f"load failed:\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}")
        log(r.stdout.strip())
        open_worker(servers.worker_port)
        stmts = []
        for ws in meta["worker_sessions"]:
            data = ws["data"].replace("'", "''")
            stmts.append(f"INSERT OR REPLACE INTO django_session (session_key, session_data, expire_date) VALUES ('{ws['key']}', '{data}', '{ws['expires']}')")
        r = fetch_raw(servers.worker_port, "POST", "/_load/test/migration", {
            "content-type": "application/json", "x-loader-token": "test-loader-secret", "x-vtodo-now": str(FIXED_SEC),
        }, body=json.dumps({"migrations": json.dumps([{"version": 100101, "name": "pages_sessions", "statements": stmts}])}))
        if r["status"] != 200:
            raise RuntimeError(f"worker sessions failed {r['status']}: {r['body'][:400]!r}")

        admin_dsn = f"postgres://postgres:pages@127.0.0.1:{pg_port}/postgres"
        helper = PgHelper(db_env, admin_dsn)
        schema_meta = helper.call({"cmd": "meta"})
        json_cols_set = {tuple(x) for x in schema_meta["json_cols"]}
        schema_meta["temp_cols_set"] = {tuple(x) for x in schema_meta["temp_cols"]}
        import importlib.util
        spec = importlib.util.spec_from_file_location("vtodo_move_export", os.path.join(ROOT, "move", "export.py"))
        move_export = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(move_export)
        snapshot_worker(servers.worker_port)
        base_django = helper.call({"cmd": "dump"})
        base_django_norm = normalize_django_tables(base_django, json_cols_set)
        base_worker_norm = normalize_worker_tables(dump_worker(servers.worker_port), schema_meta, move_export, json_cols_set)

        if extra_only:
            ex_probs = run_extra_checks(servers, helper, meta)
            if "--ui" in args:
                ui_probs = run_ui_checks(servers, meta)
                ex_probs.extend(ui_probs)
            print("")
            print(f"extra checks: {len(ex_probs)} failed")
            for pr in ex_probs:
                log(f"FAIL {pr}")
            return 1 if ex_probs else 0

        cases = [c for c in CASES if not only or any(o in c["name"] or o in c["path"] for o in only)]
        rows = []
        for idx, case in enumerate(cases):
            role = case.get("role")
            role_label = role or "signed out"
            # Reset both sides to the seeded baseline (Django template DB + Worker snapshot).
            helper.call({"cmd": "reset"})
            restore_worker(servers.worker_port)
            if case.get("deactivate"):
                helper.call({"cmd": "sql", "sql": "UPDATE users_user SET is_active = false WHERE id = 2"})
                dr = fetch_raw(servers.worker_port, "POST", "/__test/t19/deactivate_member", {"x-loader-token": "test-loader-secret", "content-type": "application/json"}, body="{}")
                if dr["status"] != 200:
                    raise RuntimeError(f"deactivate failed {dr['status']}: {dr['body'][:200]!r}")
            hd, bd = build_request(case, role, meta, side="django")
            hw, bw = build_request(case, role, meta, side="port")
            hw["x-vtodo-now"] = str(FIXED_SEC)
            if case.get("same_origin"):
                hd["origin"] = f"http://127.0.0.1:{servers.django_port}"
                hw["origin"] = f"http://127.0.0.1:{servers.worker_port}"
            old = fetch_raw(servers.django_port, case.get("method", "POST"), case["path"], hd, bd)
            unfixed = ""
            if case.get("django_reference"):
                # A documented Django bug: it must still be there, and the Worker must answer
                # exactly what Django answers for the reference request.
                if old["status"] != 500:
                    unfixed = f"django no longer answers 500 ({old['status']}); drop django_reference"
                old = fetch_raw(servers.django_port, case.get("method", "POST"), case["django_reference"], hd, bd)
            new = fetch_raw(servers.worker_port, case.get("method", "POST"), case["path"], hw, bw)
            probs = compare_response(old, new)
            if unfixed:
                probs.append(unfixed)
            dd = helper.call({"cmd": "dump"})
            wd = dump_worker(servers.worker_port)
            spar = compare_sessions(dd, wd, meta)
            probs.extend(spar)
            tprobs = compare_tables(dd, wd, schema_meta, move_export, json_cols_set)
            probs.extend(tprobs)
            allow = list(case.get("allow_bug") or []) + list(case.get("implied_allow") or [])
            if case["name"] == "task-update-member":
                allow = ["#1"]
            if case["name"] == "task-update-bad-rec":
                allow = ["#12"]
            if "#18" in allow:
                # BUGS.md #18: Django changes the task (and records activity) before its 404;
                # the port must answer 404 and leave task and activity exactly as before.
                dnow = normalize_django_tables(dd, json_cols_set)
                wnow = normalize_worker_tables(wd, schema_meta, move_export, json_cols_set)
                for tn in ("tasks_task", "tasks_taskactivity"):
                    if wnow.get(tn) != base_worker_norm.get(tn):
                        probs.append(f"BUG #18 worker changed {tn}")
                    if dnow.get(tn) == base_django_norm.get(tn):
                        probs.append(f"BUG #18 django no longer changes {tn}")
            allowed_here = []
            kept = []
            for pr in probs:
                ok = False
                if "#1" in allow and (pr.startswith("table tasks_task:") or (pr.startswith("table tasks_task row") and "due_time" in pr) or pr.startswith("table tasks_taskactivity") or pr.startswith("html differs")):
                    ok = True
                if case.get("allow_t05") and (pr.startswith("header set-cookie:") or pr.startswith("header vary:")):
                    allowed_here.append((pr, ["Antigen/T05 logout decision (cookie HttpOnly/Vary)"]))
                    continue
                if "#4" in allow and (pr.startswith("status: django=500") or pr.startswith("html differs") or pr.startswith("content-type") or pr.startswith("header content-") or pr.startswith("header vary") or pr.startswith("header set-cookie") or pr.startswith("header x-") or pr.startswith("header cross-")):
                    # only when worker is the fixed 422 form answer
                    if new["status"] == 422:
                        ok = True
                if "#12" in allow and (pr.startswith("status: django=500") or pr.startswith("html differs") or pr.startswith("content-type") or pr.startswith("header content-") or pr.startswith("header vary") or pr.startswith("header set-cookie") or pr.startswith("header x-") or pr.startswith("header cross-")):
                    if new["status"] in (422, 200):
                        ok = True
                if "#18" in allow and (pr.startswith("table tasks_task row") or pr.startswith("table tasks_task: rows differ") or pr.startswith("table tasks_taskactivity")):
                    if new["status"] == 404:
                        ok = True
                if ok:
                    allowed_here.append((pr, allow))
                else:
                    kept.append(pr)
            probs = kept
            label = f"{case['name']} [{role_label}]"
            log(f"{'PASS' if not probs else 'FAIL'} {label}" + (f" -> {old['status']}/{new['status']}" if probs else ""))
            for pr, why in allowed_here:
                log(f"    ALLOWED {','.join(why)}: {pr[:180]}")
            if probs:
                failed.append(label)
                for p in probs[:14]:
                    log(f"    {p}")
            rows.append((label, probs))

        log("")
        log(f"action comparisons: {len(cases)} cases, {len(cases) - len(failed)} passed, {len(failed)} failed")
        if failed:
            log("FAILURES: " + ", ".join(failed[:40]))
            return 1
        log("ALL ACTION CHECKS PASSED")
        return 0
    finally:
        if helper:
            helper.stop()
        if servers:
            servers.stop()
        if started_container:
            cp.run(["docker", "rm", "-f", "-v", pg_name])
        if not keep:
            try:
                shutil.rmtree(WORK)
            except Exception:
                pass


if __name__ == "__main__":
    try:
        code = main()
    except Exception as e:
        print(f"ERROR: {e}", flush=True)
        import traceback
        traceback.print_exc()
        code = 1
    raise SystemExit(code)
