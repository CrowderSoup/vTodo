#!/usr/bin/env python3
"""move/obj.py accepts one gzip layer only; a double-gzipped answer is not silently unpacked."""
from __future__ import annotations

import gzip
import http.server
import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
MOVE = HERE.parent / "move"
sys.path.insert(0, str(MOVE))
import obj  # noqa: E402

payload = gzip.compress(gzip.compress(json.dumps({"ok": True}).encode()))
single = gzip.compress(json.dumps({"ok": True}).encode())


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = single if self.path == "/single" else payload
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-encoding", "gzip")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
base = f"http://127.0.0.1:{server.server_address[1]}"
checks = 0
fails = []


def ok(cond, msg):
    global checks
    checks += 1
    if not cond:
        fails.append(msg)
        print("FAIL", msg)


try:
    status, parsed, text, _ = obj.call(base, "token", "GET", "/single")
    ok(status == 200 and parsed == {"ok": True}, f"one gzip layer is decoded: {status} {parsed!r} {text[:80]!r}")
    status, parsed, text, _ = obj.call(base, "token", "GET", "/double")
    ok(status == 200 and parsed is None, f"two gzip layers are not unpacked by obj.py: {status} {parsed!r} {text[:80]!r}")
finally:
    server.shutdown()
    server.server_close()

if fails:
    print(f"obj one-layer check FAILED: {len(fails)} of {checks}")
    sys.exit(1)
print(f"obj one-layer check PASS: {checks} checks")
