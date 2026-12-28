#!/usr/bin/env python3
"""M19: the private export folder made by move/verify.py is mode 0700 and removed after
an error, Ctrl-C (SIGINT) and SIGTERM. Other move tools here create no temp folders."""
from __future__ import annotations
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MOVE = HERE.parent / "move"
PY = sys.executable
WORK = Path(tempfile.mkdtemp(prefix="vtodo-move-temp-check-", dir=os.environ.get("VTODO_TMP") or ("/tmp/opencode" if os.path.isdir("/tmp/opencode") else None)))
checks = 0
fails = []
def ok(cond, msg):
    global checks
    checks += 1
    if not cond:
        fails.append(msg)
        print("FAIL", msg)

# Child harness: run verify.run_verify with a fake fresh_export that records its folder.
CHILD = r'''
import os, sys, time, signal
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import verify
mode = sys.argv[2]
def fake(out_dir, env=None):
    p = Path(out_dir)
    (p / "secret-export.txt").write_text("old data\n")
    print("READY " + str(p) + " " + oct(os.stat(p).st_mode & 0o777), flush=True)
    if mode == "error":
        time.sleep(0.5)
        raise RuntimeError("simulated export failure")
    while True:
        time.sleep(60)
verify.fresh_export = fake
try:
    verify.run_verify("http://127.0.0.1:1", "token", quiet=True)
except BaseException as e:
    sys.exit(2)
'''

def child(mode):
    return subprocess.Popen([PY, "-c", CHILD, str(MOVE), mode], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

def read_ready(proc):
    line = proc.stdout.readline().strip()
    if not line.startswith("READY "):
        raise RuntimeError("child did not report folder: " + line + " " + proc.stderr.read())
    _, path, mode = line.split(" ")
    return Path(path), mode

try:
    # no other move tool creates its own temp folder
    for f in sorted(MOVE.glob("*.py")):
        if f.name == "verify.py":
            continue
        text = f.read_text()
        ok(not re.search(r"mkdtemp|TemporaryDirectory|NamedTemporaryFile|/tmp/", text), f"{f.name} creates no temp folder")

    # error: folder 0700 and gone afterwards
    p = child("error")
    folder, mode = read_ready(p)
    ok(mode == "0o700", f"error folder is 0700 (got {mode})")
    ok(folder.is_dir() and (folder / "secret-export.txt").exists(), "error folder had export data")
    p.wait(timeout=10)
    ok(p.returncode != 0, "error child failed")
    ok(not folder.exists(), "export folder removed after error")

    for mode_name, sig in (("ctrl-c", signal.SIGINT), ("sigterm", signal.SIGTERM)):
        p = child("sleep")
        folder, fmode = read_ready(p)
        ok(fmode == "0o700", f"{mode_name} folder is 0700 (got {fmode})")
        ok(folder.is_dir() and (folder / "secret-export.txt").exists(), f"{mode_name} folder had export data")
        p.send_signal(sig)
        p.wait(timeout=10)
        ok(p.returncode != 0, f"{mode_name} child exited nonzero")
        ok(not folder.exists(), f"export folder removed after {mode_name}")
        ok(not list(folder.parent.glob(folder.name + "*")), f"{mode_name} left no sibling folder")
finally:
    shutil.rmtree(WORK, ignore_errors=True)

if fails:
    print(f"M19 FAILED: {len(fails)} of {checks}")
    sys.exit(1)
print(f"M19 PASS: {checks} checks")
