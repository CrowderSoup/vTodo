#!/usr/bin/env python3
"""B: vTodo's move tools name themselves (`vtodo-move/1`), so Cloudflare doesn't refuse
them with 403 error 1010 (the trial saw it reject Python's own user agent). A local
stand-in refuses missing/Python user agents exactly like Cloudflare, and the tools are
run against it; every request it saw must carry the tool's own name."""
from __future__ import annotations
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKER = HERE.parent
MOVE = WORKER / "move"
PY = sys.executable

seen = []
class StandIn(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def handle_one(self):
        ua = self.headers.get("user-agent") or ""
        seen.append(ua)
        if not ua or ua.startswith("Python") or ua.startswith("python"):
            body = b"error code: 1010"
            self.send_response(403)
        else:
            body = b'{"ok":false,"error":"stand-in"}'
            self.send_response(503)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    do_GET = handle_one
    do_POST = handle_one

srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_port}"

checks = 0
fails = []
def ok(cond, msg):
    global checks
    checks += 1
    if not cond:
        fails.append(msg)
        print("FAIL", msg)

tmp = Path(tempfile.mkdtemp(prefix="vtodo-move-agent-", dir=os.environ.get("VTODO_TMP") or ("/tmp/opencode" if os.path.isdir("/tmp/opencode") else None)))
try:
    (tmp / "manifest.json").write_text(json.dumps({"sha256": "h", "tables": [], "order": [], "total_rows": 0}))

    def run(tool, args, env=None, cwd=WORKER):
        before = len(seen)
        r = subprocess.run([PY, str(tool), *args], cwd=str(cwd), env=env, capture_output=True, text=True, timeout=60)
        wrote = seen[before:]
        ok(len(wrote) >= 1, f"{Path(tool).name} called the stand-in")
        ok(all(ua == "vtodo-move/1" for ua in wrote), f"{Path(tool).name} sent vtodo-move/1, saw {wrote}")
        ok(r.returncode != 0, f"{Path(tool).name} stops on the stand-in refusal")
        return r

    run(MOVE / "load.py", ["--url", url, "--dump", str(tmp), "--token", "t", "--run", "r"])
    run(MOVE / "close.py", ["--url", url, "--token", "t"])
    run(MOVE / "open.py", ["--url", url, "--token", "t"])
    run(MOVE / "back.py", ["--url", url, "--token", "t"])

    # verify.run_verify makes a fresh export first; replace only that with a tiny local manifest.
    child = r'''
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import verify
def fake(out_dir, env=None):
    p = Path(out_dir)
    p.mkdir(parents=True, exist_ok=True)
    (p / "manifest.json").write_text('{"sha256":"h","tables":[],"order":[],"total_rows":0}')
    return {"sha256": "h", "tables": [], "order": [], "total_rows": 0}
verify.fresh_export = fake
try:
    verify.run_verify(sys.argv[2], "t", quiet=True)
except Exception:
    pass
'''
    before = len(seen)
    r = subprocess.run([PY, "-c", child, str(MOVE), url], capture_output=True, text=True, timeout=60)
    wrote = seen[before:]
    ok(r.returncode == 0 and len(wrote) >= 1 and all(ua == "vtodo-move/1" for ua in wrote), f"verify's object client sent vtodo-move/1, saw {wrote}")

    # move_proof's own HTTP helper (and its health checks) names itself too.
    probe = '''
import sys
sys.path.insert(0, sys.argv[1])
import move_proof
move_proof.http("GET", sys.argv[2] + "/_load/state")
'''
    before = len(seen)
    r = subprocess.run([PY, "-c", probe, str(HERE), url], capture_output=True, text=True, timeout=60)
    wrote = seen[before:]
    ok(r.returncode == 0 and len(wrote) >= 1 and all(ua == "vtodo-move/1" for ua in wrote), f"move_proof http sent vtodo-move/1, saw {wrote}")

    # Every HTTP client file names itself; no bare urllib call remains without the header next to it.
    for f in sorted(MOVE.glob("*.py")) + [HERE / "move_proof.py"]:
        text = f.read_text()
        if "urllib.request.Request(" not in text:
            continue
        ok('"user-agent"' in text or "'user-agent'" in text, f"{f.name} sets its user agent")
        ok("add_header(\"user-agent\"" in text or '"user-agent": USER_AGENT' in text or '"user-agent": "vtodo-move/1"' in text, f"{f.name} adds the user-agent header")
finally:
    srv.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)

if fails:
    print(f"MOVE AGENT FAILED: {len(fails)} of {checks}")
    sys.exit(1)
print(f"MOVE AGENT PASS: {checks} checks")
