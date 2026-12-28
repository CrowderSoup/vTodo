#!/usr/bin/env python3
"""C: move load/verify/open/back pages hold 1,000-3,000 rows and at most 5 MB, open verifies
once, and the call counts stay small. Uses a synthetic SQLite Django fixture (>2,100 waitlist
rows and >6 MB of comments), a local Miniflare Worker, a counting HTTP proxy, and the real
move/load.py, move/verify.py and move/open.py. The same obj.dump_table loop is what back.py reads.
"""
from __future__ import annotations
import gzip
import http.client
import http.server
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKER = HERE.parent
ROOT = WORKER.parent
MOVE = WORKER / "move"
PY = ROOT / ".venv" / "bin" / "python"
if not PY.exists():
    PY = Path(sys.executable)
TMP = Path(os.environ.get("VTODO_TMP") or ("/tmp/opencode" if os.path.isdir("/tmp/opencode") else tempfile.gettempdir()))
TOKEN = "chunks-loader-token-0123456789"
LIMIT = 5 * 1024 * 1024

checks = 0
fails = []


def ok(cond, msg, more=""):
    global checks
    checks += 1
    if not cond:
        fails.append(msg)
        print("FAIL", msg, str(more)[:1000])


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def run(cmd, env=None, timeout=300):
    r = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(map(str, cmd[:3]))} failed ({r.returncode}):\n{r.stdout[-2500:]}\n{r.stderr[-2500:]}")
    return r


work = Path(tempfile.mkdtemp(prefix="vtodo-move-chunks-", dir=TMP))
worker_proc = None
proxy_server = None
try:
    env = os.environ.copy()
    source = work / "source.sqlite3"
    env.update({
        "DATABASE_URL": f"sqlite:///{source}",
        "SECRET_KEY": "chunks-secret-key-not-production-0123456789",
        "INTEGRATIONS_ENCRYPTION_KEY": "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=",
        "DEBUG": "0",
        "PYTHONPATH": str(ROOT),
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "PYTHONUNBUFFERED": "1",
        "DB_POOL": "False",
    })
    run([str(PY), str(MOVE / "make_fixture.py"), "--db", str(source)], env=env)
    con = sqlite3.connect(source)
    row = con.execute("SELECT body, created_at, task_id, author_id FROM tasks_taskcomment WHERE id = 1100").fetchone()
    created, task_id, author_id = row[1], row[2], row[3]
    con.executemany(
        "INSERT INTO waitlist_waitlistentry (id, email, joined_at) VALUES (?, ?, ?)",
        [(100000 + n, f"chunk-{n}@example.test", "2024-02-29 23:59:59.123456") for n in range(2100)],
    )
    con.executemany(
        "INSERT INTO tasks_taskcomment (id, body, created_at, task_id, author_id) VALUES (?, ?, ?, ?, ?)",
        [(200000 + n, "x" * 20000, created, task_id, author_id) for n in range(300)],
    )
    con.commit()
    con.close()
    dump = work / "dump"
    run([str(PY), str(MOVE / "export.py"), "--out", str(dump)], env=env)
    manifest = json.loads((dump / "manifest.json").read_text())
    counts = {t["name"]: t["count"] for t in manifest["tables"]}
    ok(counts["waitlist_waitlistentry"] >= 2100, "fixture has >2,100 waitlist rows", counts["waitlist_waitlistentry"])
    ok(counts["tasks_taskcomment"] >= 300, "fixture has >300 large comment rows", counts["tasks_taskcomment"])

    port = free_port()
    state = work / "state"
    state.mkdir()
    ready = work / "ready"
    logf = open(work / "worker.log", "w")
    worker_proc = subprocess.Popen(
        ["node", str(WORKER / "dev" / "serve_pages.mjs"), "--port", str(port), "--state", str(state),
         "--ready", str(ready), "--public-url", "https://todo.crowder.cloud", "--loader-token", TOKEN,
         "--secret-key", env["SECRET_KEY"]],
        cwd=str(WORKER), env=env, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True,
    )
    for _ in range(240):
        if ready.exists():
            break
        if worker_proc.poll() is not None:
            raise RuntimeError("Worker exited early:\n" + (work / "worker.log").read_text()[-3000:])
        time.sleep(0.1)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/up/", timeout=1).read()
            break
        except Exception:
            time.sleep(0.1)

    calls = []
    lock = threading.Lock()

    class Proxy(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def handle_one(self):
            length = int(self.headers.get("content-length") or 0)
            body = self.rfile.read(length) if length else b""
            entry = {"method": self.command, "path": self.path, "req": body, "status": 0, "resp": b""}
            with lock:
                calls.append(entry)
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
            headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection")}
            conn.request(self.command, self.path, body=body or None, headers=headers)
            res = conn.getresponse()
            data = res.read()
            hdrs = res.getheaders()
            conn.close()
            entry["status"] = res.status
            entry["resp"] = data
            self.send_response(res.status)
            for k, v in hdrs:
                if k.lower() in ("transfer-encoding", "connection"):
                    continue
                self.send_header(k, v)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = handle_one
        do_POST = handle_one

    proxy_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    proxied = f"http://127.0.0.1:{proxy_server.server_port}"
    threading.Thread(target=proxy_server.serve_forever, daemon=True).start()

    def since(mark):
        with lock:
            return calls[mark:]

    def path_entries(items, path):
        return [e for e in items if e["path"].split("?")[0] == path]

    # ---- load: default batches, <=3000 rows and <=5 MB per step ----
    mark = len(calls)
    r = run([str(PY), str(MOVE / "load.py"), "--url", proxied, "--dump", str(dump), "--token", TOKEN, "--run", "chunks-run"], env=env)
    load_calls = since(mark)
    steps = path_entries(load_calls, "/_load/step")
    by_table = {}
    for e in steps:
        b = json.loads(e["req"])
        rows = b["rows"]
        arr = json.loads(rows)
        by_table.setdefault(b["table"], []).append((len(arr), len(rows.encode("utf-8"))))
        ok(len(arr) <= 3000, f"load step rows <= 3000 for {b['table']}", len(arr))
        ok(len(rows.encode("utf-8")) <= LIMIT, f"load step bytes <= 5 MB for {b['table']}", len(rows.encode("utf-8")))
    wait_pages = by_table.get("waitlist_waitlistentry", [])
    ok([n for n, _ in wait_pages] == [2000, counts["waitlist_waitlistentry"] - 2000],
       "waitlist loads in 2,000-row pages then the tail", wait_pages)
    comment_pages = by_table.get("tasks_taskcomment", [])
    ok(len(comment_pages) >= 2 and all(n < 3000 for n, _ in comment_pages) and max(b for _, b in comment_pages) <= LIMIT,
       "large comments split by 5 MB even with few rows", comment_pages)
    ok("finished:" in r.stdout and "verified" not in r.stdout, "load finished without an extra verify", r.stdout[-300:])

    # ---- verify: pages of 1,000-3,000 rows / <=5 MB, counted calls ----
    mark = len(calls)
    r = run([str(PY), str(MOVE / "verify.py"), "--url", proxied, "--token", TOKEN, "--quiet"], env=env)
    vres = json.loads(r.stdout)
    vcalls = since(mark)
    dumps = path_entries(vcalls, "/_load/dump")
    table_dumps = {}
    for e in dumps:
        b = json.loads(e["req"])
        table_dumps[b["table"]] = table_dumps.get(b["table"], 0) + 1
        ok(b.get("limit", 0) <= 3000, f"dump limit <= 3000 for {b['table']}", b.get("limit"))
    ok(vres.get("ok") is True and vres.get("rows") == manifest["total_rows"], "verify passes row by row", vres)
    ok(table_dumps.get("waitlist_waitlistentry") == 2, "verify reads waitlist in 2 pages", table_dumps.get("waitlist_waitlistentry"))
    ok(table_dumps.get("tasks_taskcomment") == 2, "verify reads large comments in 2 byte-bounded pages", table_dumps.get("tasks_taskcomment"))
    expected_calls = len(manifest["tables"]) + 1 + 1  # one per table, +1 waitlist, +1 comments
    ok(len(dumps) == expected_calls, f"verify dump calls {len(dumps)} == {expected_calls}", table_dumps)
    for e in dumps:
        raw = gzip.decompress(e["resp"]) if e["resp"][:2] == b"\x1f\x8b" else e["resp"]
        page = json.loads(raw)
        if isinstance(page, dict) and isinstance(page.get("rows"), list):
            ok(len(page["rows"]) <= 3000, "dump page rows <= 3000", len(page["rows"]))
            ok(len(raw) <= LIMIT + 65536, f"dump page response <= 5 MB ({len(raw)})")
    ok(vres.get("calls", 10**9) <= len(dumps) + 2, f"verify object calls counted ({vres.get('calls')})")

    # ---- open: one final full verify, then open; no second verify pass ----
    mark = len(calls)
    r = run([str(PY), str(MOVE / "open.py"), "--url", proxied, "--token", TOKEN], env=env)
    ores = json.loads(r.stdout)
    ocalls = since(mark)
    odumps = path_entries(ocalls, "/_load/dump")
    ok(ores.get("ok") is True and ores.get("verified_rows") == manifest["total_rows"], "open verifies and opens", ores)
    ok(len(odumps) == expected_calls, f"open dumps every table once ({len(odumps)} == {expected_calls})")
    ok(len(path_entries(ocalls, "/_load/verify")) == 0, "open does not ask the object's verify endpoint")
    ok(ores.get("calls", 10**9) <= len(odumps) + 4, f"open counted calls stay small ({ores.get('calls')})")

    # ---- back reads the same tables through obj.dump_table: one full page pass ----
    mark = len(calls)
    code = "import sys, json; sys.path.insert(0, sys.argv[1]); import obj; a=obj.dump_table(sys.argv[2], sys.argv[3], 'waitlist_waitlistentry'); b=obj.dump_table(sys.argv[2], sys.argv[3], 'tasks_taskcomment'); print(json.dumps([len(a[1]), len(b[1])]))"
    r = run([str(PY), "-c", code, str(MOVE), proxied, TOKEN], env=env)
    got = json.loads(r.stdout)
    bcalls = path_entries(since(mark), "/_load/dump")
    ok(got == [counts["waitlist_waitlistentry"], counts["tasks_taskcomment"]], "obj.dump_table reads every back row once", got)
    ok(len(bcalls) == 4, "back's dump loop uses 2 pages for each big table", len(bcalls))
finally:
    if proxy_server:
        proxy_server.shutdown()
        proxy_server.server_close()
    if worker_proc:
        try:
            os.killpg(worker_proc.pid, 15)
            worker_proc.wait(10)
        except Exception:
            try:
                os.killpg(worker_proc.pid, 9)
            except Exception:
                pass
    try:
        logf.close()
    except Exception:
        pass
    shutil.rmtree(work, ignore_errors=True)

if fails:
    print(f"MOVE CHUNKS FAILED: {len(fails)} of {checks}")
    sys.exit(1)
print(f"MOVE CHUNKS PASS: {checks} checks")
