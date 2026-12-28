#!/usr/bin/env python3
"""M13: reset gives up a started load so a newer export can replace it, only before opening.
It is inside the object, protected by the move key, empties every table and load state, and is
refused for good once the app has ever been opened (also after close)."""
from __future__ import annotations
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKER = HERE.parent
MOVE = WORKER / "move"
PY = sys.executable
TMP = os.environ.get("VTODO_TMP") or ("/tmp/opencode" if os.path.isdir("/tmp/opencode") else tempfile.gettempdir())
TOKEN = "reset-loader-token-0123456789"
checks = 0
fails = []


def ok(cond, msg, more=""):
    global checks
    checks += 1
    if not cond:
        fails.append(msg)
        print("FAIL", msg, str(more)[:900])


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


work = Path(tempfile.mkdtemp(prefix="vtodo-move-reset-", dir=TMP))
proc = None
logf = None
try:
    port = free_port()
    state = work / "state"
    state.mkdir()
    ready = work / "ready"
    logf = open(work / "worker.log", "w")
    proc = subprocess.Popen(
        ["node", str(WORKER / "dev" / "serve_pages.mjs"), "--port", str(port), "--state", str(state),
         "--ready", str(ready), "--loader-token", TOKEN, "--secret-key", "reset-secret-key-0123456789abcdef"],
        cwd=str(WORKER), stdout=logf, stderr=subprocess.STDOUT, start_new_session=True,
    )
    for _ in range(240):
        if ready.exists():
            break
        if proc.poll() is not None:
            raise RuntimeError("Worker exited early:\n" + (work / "worker.log").read_text()[-3000:])
        time.sleep(0.1)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(urllib.request.Request(base + "/up/", headers={"user-agent": "vtodo-move/1"}), timeout=1).read()
            break
        except Exception:
            time.sleep(0.1)

    sys.path.insert(0, str(MOVE))
    import obj  # noqa: E402

    def call(method, path, body=None, token=TOKEN):
        return obj.call(base, token, method, path, body)

    def cli(*args):
        return subprocess.run([PY, str(MOVE / "reset.py"), "--url", base, *args], capture_output=True, text=True, timeout=60)

    def dump(table):
        return obj.dump_table(base, TOKEN, table)[1]

    # No load begun: refused, and without the key it is not callable.
    st, js, text, _ = call("POST", "/_load/reset", {"run": "x"})
    ok(st == 409 and js and js.get("ok") is False and "no move" in js.get("error", ""), "reset refuses when no load started", text)
    st, _, _, _ = call("POST", "/_load/reset", {"run": "x"}, token="wrong")
    ok(st == 403, "reset refuses a wrong move key", st)
    st, _, _, _ = call("POST", "/_load/reset", {"run": "x"}, token="")
    ok(st == 403, "reset refuses a missing move key", st)

    # Start a load and put rows in two tables; a wrong run is refused.
    st, js, _, _ = call("POST", "/_load/begin", {"run": "old-run", "manifest_hash": "h"})
    ok(st == 200 and js.get("ok") is True, "begin old run", js)
    st, js, _, _ = call("POST", "/_load/step", {"run": "old-run", "table": "waitlist_waitlistentry", "cursor": 0, "rows": '[[7,"old@example.test","2026-01-01T00:00:00Z"]]'})
    ok(st == 200 and js.get("ok") is True, "load old waitlist row", js)
    st, js, _, _ = call("POST", "/_load/step", {"run": "old-run", "table": "django_session", "cursor": 0, "rows": '[["sess-old","data","2030-01-01T00:00:00Z"]]'})
    ok(st == 200 and js.get("ok") is True, "load old session row", js)
    ok(len(dump("waitlist_waitlistentry")) == 1 and len(dump("django_session")) == 1, "old rows are in the object")
    r = cli("--token", TOKEN, "--run", "wrong-run")
    ok(r.returncode != 0 and "does not match" in r.stderr, "reset refuses a different run", r.stderr)
    r = cli("--token", "wrong", "--run", "old-run")
    ok(r.returncode != 0 and "403" in r.stderr, "reset CLI refuses the wrong key", r.stderr)

    # Reset with the started run: both tables and load state are gone, app still closed.
    r = cli("--token", TOKEN, "--run", "old-run")
    ok(r.returncode == 0 and "given up" in r.stdout, "reset CLI gives up the started load", r.stdout + r.stderr)
    st, js, text, _ = call("GET", "/_load/state")
    ok(js["open"] is False and js["loaded"] is False and js["ever_opened"] is False, "after reset app is still closed and fresh", text)
    ok(len(dump("waitlist_waitlistentry")) == 0 and len(dump("django_session")) == 0, "reset emptied the tables")

    # A newer run can load from cursor zero and keep running.
    st, js, _, _ = call("POST", "/_load/begin", {"run": "new-run", "manifest_hash": "h2"})
    ok(st == 200 and js.get("ok") is True and js.get("replayed") is not True, "begin new run after reset", js)
    st, js, _, _ = call("POST", "/_load/step", {"run": "new-run", "table": "waitlist_waitlistentry", "cursor": 0, "rows": '[[8,"new@example.test","2026-01-01T00:00:00Z"]]'})
    ok(st == 200 and js.get("ok") is True and js.get("inserted") == 1, "new run loads from cursor zero after reset", js)
    rows = dump("waitlist_waitlistentry")
    ok(len(rows) == 1 and rows[0][0] == 8, "only the new run row remains", rows)

    # Once opened, reset is refused inside the object, also after close.
    st, js, _, _ = call("POST", "/_load/open", {"test_open": True})
    ok(st == 200 and js.get("ok") is True, "open app for reset refusal", js)
    st, js, text, _ = call("POST", "/_load/reset", {"run": "new-run"})
    ok(st == 409 and js and js.get("ok") is False and "opened" in js.get("error", ""), "reset refused after opening", text)
    r = cli("--token", TOKEN, "--run", "new-run")
    ok(r.returncode != 0 and "opened" in r.stderr, "reset CLI refused after opening", r.stderr)
    ok(len(dump("waitlist_waitlistentry")) == 1, "refused reset changed no rows")
    st, js, _, _ = call("POST", "/_load/close", {})
    ok(st == 200 and js.get("closed") is True, "close after open", js)
    st, js, text, _ = call("POST", "/_load/reset", {"run": "new-run"})
    ok(st == 409 and js and "opened" in js.get("error", ""), "reset stays refused while closed after first open", text)
    ok(len(dump("waitlist_waitlistentry")) == 1, "refused reset while closed changed no rows")
finally:
    if proc:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(10)
        except Exception:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                pass
    if logf:
        logf.close()
    shutil.rmtree(work, ignore_errors=True)

if fails:
    print(f"MOVE RESET FAILED: {len(fails)} of {checks}")
    sys.exit(1)
print(f"MOVE RESET PASS: {checks} checks")
