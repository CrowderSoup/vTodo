#!/usr/bin/env python3
"""Rehearsal of the vTodo data move and way back on made-up data.

Starts its own throwaway Postgres (exact unique name, --rm), seeds made-up rows
through Django, starts the Worker locally, exports read-only, loads, verifies
against the OLD live database, proves a changed old row is caught and open has
no force option, opens, exercises receipts and the API/token/MCP paths, closes,
moves the WHOLE new state back to Django, and checks the old server still works.
No production data, servers or credentials are used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKER = HERE.parent
REPO = WORKER.parent
PY = REPO / ".venv" / "bin" / "python"
MOVE = WORKER / "move"
TMP = os.environ.get("VTODO_TMP") or ("/tmp/opencode" if os.path.isdir("/tmp/opencode") else tempfile.gettempdir())
TOKEN = "move-proof-loader-token-0123456789"
COUNT = 0
FAILS = []
# Cloudflare refuses Python's own user agent (403, error 1010).
USER_AGENT = "vtodo-move/1"


def log(msg=""):
    print(msg, flush=True)


def ok(name, cond, more=""):
    global COUNT
    COUNT += 1
    if cond:
        log("PASS " + name)
    else:
        FAILS.append(name)
        log("FAIL " + name + (": " + str(more)[:1200] if more else ""))
    return bool(cond)


def wait_memory():
    while True:
        m = re.search(r"^MemAvailable:\s+(\d+) kB", Path("/proc/meminfo").read_text(), re.M)
        avail = int(m.group(1)) / 1048576 if m else 0
        if avail >= 3:
            return
        log(f"waiting for 3 GB available (currently {avail:.1f} GB)")
        time.sleep(5)


def free_port(taken=None):
    for _ in range(100):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        if taken is None or p not in taken:
            if taken is not None:
                taken.add(p)
            return p
    raise RuntimeError("no free port")


def run(cmd, *, cwd=None, env=None, timeout=600, check=True):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"command failed ({r.returncode}): {' '.join(map(str, cmd[:4]))}\nSTDOUT:\n{(r.stdout or '')[-2000:]}\nSTDERR:\n{(r.stderr or '')[-3000:]}")
    return r


def http(method, url, body=None, headers=None, timeout=120):
    h = {"user-agent": USER_AGENT, **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body, separators=(",", ":")).encode("utf-8")
        h.setdefault("content-type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            raw = res.read()
            status = res.status
            rh = {k.lower(): v for k, v in res.headers.items()}
    except urllib.error.HTTPError as e:
        raw = e.read()
        status = e.code
        rh = {k.lower(): v for k, v in e.headers.items()}
    if raw[:2] == b"\x1f\x8b":
        import gzip
        raw = gzip.decompress(raw)
    text = raw.decode("utf-8", "replace")
    try:
        js = json.loads(text)
    except Exception:
        js = None
    return status, js, text, rh


def dj(env, code):
    r = run([str(PY), "manage.py", "shell", "-c", code], cwd=str(REPO), env=env)
    return (r.stdout or "").strip()


def run_timing(args):
    """Real-path move timing only: old app stopped, fresh export, load, full verify, open.

    Runs independent scenarios (default 452 baseline rows, 2000 and 20000 tasks with
    matching comments/activity/sessions) against a fresh made-up Postgres database and a
    fresh closed Worker. No old app server is started or running; nothing writes during export.
    """
    wait_memory()
    ident = f"{os.getpid()}-{hashlib.sha256(str(time.time()).encode()).hexdigest()[:6]}"
    work = Path(tempfile.mkdtemp(prefix="vtodo-move-timing-", dir=TMP))
    pg_name = f"vtodo-timing-pg-{ident}"
    pg_port = free_port()
    env = os.environ.copy()
    env.update({
        "DATABASE_URL": f"postgres://postgres:move@127.0.0.1:{pg_port}/vtodo",
        "SECRET_KEY": "move-timing-secret-key-not-production-0123456789abcdef",
        "INTEGRATIONS_ENCRYPTION_KEY": "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=",
        "DEBUG": "0",
        "ALLOWED_HOSTS": "testserver,127.0.0.1,localhost,todo.crowder.cloud,vtodo.crowdersoup.com",
        "VTODO_PUBLIC_URL": "https://todo.crowder.cloud",
        "VTODO_MCP_PUBLIC_URL": "https://todo.crowder.cloud/mcp",
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "PYTHONPATH": str(REPO),
        "PYTHONUNBUFFERED": "1",
        # Move scripts are single-threaded; Django's psycopg pool workers take ~20s to stop at exit.
        "DB_POOL": "False",
    })
    sizes = [int(x.strip()) for x in args.timing_sizes.split(",") if x.strip()]
    batch = int(args.timing_batch)
    started_pg = False
    worker_proc = None
    results = []

    def stop_worker():
        nonlocal worker_proc
        if not worker_proc:
            return
        try:
            if worker_proc.poll() is None:
                os.killpg(worker_proc.pid, signal.SIGTERM)
                try:
                    worker_proc.wait(10)
                except subprocess.TimeoutExpired:
                    os.killpg(worker_proc.pid, signal.SIGKILL)
        except Exception:
            pass
        worker_proc = None

    def py_script(script, extra=None, timeout=1800):
        cmd = [str(PY), str(script), *(extra or [])]
        started = time.time()
        r = run(cmd, cwd=str(REPO), env=env, timeout=timeout)
        return r, time.time() - started

    try:
        log(f"timing workdir {work}; pg {pg_name} :{pg_port}")
        log("old app stopped: no old server is running; each export is read-only from the old database")
        run(["docker", "run", "-d", "--rm", "--name", pg_name, "--memory=512m", "--cpus=2",
             "--tmpfs", "/var/lib/postgresql/data:rw",
             "-e", "POSTGRES_PASSWORD=move", "-e", "POSTGRES_DB=vtodo",
             "-p", f"127.0.0.1:{pg_port}:5432", "postgres:17"])
        started_pg = True
        deadline = time.time() + 90
        while time.time() < deadline:
            if run(["docker", "exec", pg_name, "pg_isready", "-U", "postgres"], check=False).returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("Postgres did not start")
        for _ in range(120):
            if run(["docker", "exec", pg_name, "psql", "-U", "postgres", "-d", "vtodo", "-c", "SELECT 1"], check=False).returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("Postgres did not finish creating its database")

        for size in sizes:
            label = str(size)
            log(f"\n=== timing scenario {label} ===")
            stop_worker()
            run(["docker", "exec", pg_name, "psql", "-U", "postgres", "-d", "vtodo", "-v", "ON_ERROR_STOP=1",
                 "-c", "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"])
            run([str(PY), "manage.py", "migrate", "--noinput"], cwd=str(REPO), env=env, timeout=600)
            seed_path = work / f"seed-{label}.json"
            run([str(PY), str(WORKER / "dev" / "seed_compare.py"), "--out", str(seed_path)], cwd=str(REPO), env=env, timeout=600)
            scale_note = "baseline fixture"
            scaled = size >= 1000
            if scaled:
                rscale, scale_s = py_script(WORKER / "dev" / "seed_scale.py", ["--tasks", str(size)])
                log(rscale.stdout.strip())
                scale_note = f"scaled tasks in {scale_s:.3f}s"
            # Old app stopped: only this Postgres and Django management commands; no server.
            dump = work / f"dump-{label}"
            r_exp, t_export = py_script(MOVE / "export.py", ["--out", str(dump)])
            log(r_exp.stdout.strip())
            manifest = json.loads((dump / "manifest.json").read_text())
            counts = {t["name"]: t["count"] for t in manifest["tables"]}
            state = work / f"worker-state-{label}"
            state.mkdir()
            worker_port = free_port()
            ready = work / f"ready-{label}"
            logf = open(work / f"worker-{label}.log", "w")
            worker_proc = subprocess.Popen(
                ["node", str(WORKER / "dev" / "serve_pages.mjs"), "--port", str(worker_port),
                 "--state", str(state), "--ready", str(ready),
                 "--public-url", "https://todo.crowder.cloud", "--loader-token", TOKEN,
                 "--secret-key", env["SECRET_KEY"]],
                cwd=str(WORKER), env=env, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True,
            )
            for _ in range(240):
                if ready.exists():
                    break
                if worker_proc.poll() is not None:
                    raise RuntimeError("timing worker exited early:\n" + (work / f"worker-{label}.log").read_text()[-3000:])
                time.sleep(0.25)
            if not ready.exists():
                raise RuntimeError("timing worker did not become ready")
            base = f"http://127.0.0.1:{worker_port}"
            for _ in range(200):
                try:
                    urllib.request.urlopen(urllib.request.Request(base + "/up/", headers={"user-agent": USER_AGENT}), timeout=1).read()
                    break
                except Exception:
                    time.sleep(0.1)
            else:
                raise RuntimeError("timing worker did not accept connections")
            # 1) load (sensible bounded batch; finish included)
            r_load, t_load = py_script(MOVE / "load.py", [
                "--url", base, "--dump", str(dump), "--token", TOKEN,
                "--run", f"timing-{label}", "--batch", str(batch), "--timing-report",
            ])
            log(r_load.stdout.strip())
            ltiming = {}
            for line in r_load.stdout.splitlines():
                if line.startswith("LOAD_TIMING "):
                    ltiming = json.loads(line[len("LOAD_TIMING "):])
            # 2) open: it runs the one final full live verification itself, then opens
            r_open, t_open = py_script(MOVE / "open.py", ["--url", base, "--token", TOKEN])
            ores = json.loads(r_open.stdout.strip().splitlines()[-1])
            if not ores.get("ok"):
                raise RuntimeError(f"timing open/verify failed: {ores}")
            res = {
                "scenario": f"{size} tasks" if scaled else f"{size} rows (baseline)", "tasks": counts.get("tasks_task", 0),
                "comments": counts.get("tasks_taskcomment", 0),
                "activity": counts.get("tasks_taskactivity", 0),
                "sessions": counts.get("django_session", 0),
                "total_rows": manifest.get("total_rows", 0),
                "batch": batch,
                "export_s": round(t_export, 3), "load_s": round(t_load, 3),
                "verify_s": None, "open_s": round(t_open, 3), "open_includes_verify": True,
                "open_verified_rows": ores.get("verified_rows"),
                "load_calls": ltiming.get("calls"),
                "load_max_call_ms": ltiming.get("max_call_ms"),
                "load_p95_call_ms": ltiming.get("p95_call_ms"),
                "load_over_50ms": ltiming.get("over_50ms"),
                "verify_max_call_ms": None,
                "verify_p95_call_ms": None,
                "verify_over_50ms": 0,
                "open_max_call_ms": ores.get("max_call_ms"),
                "open_p95_call_ms": ores.get("p95_call_ms"),
                "open_over_50ms": ores.get("over_50ms"),
                "open_calls": ores.get("calls"),
                "old_app": "stopped",
                "verify_source": "old live database (one fresh export inside open's verification)",
                "note": scale_note,
            }
            if not scaled and manifest.get("total_rows") != 452:
                raise RuntimeError(f"baseline fixture total_rows {manifest.get('total_rows')} != 452")
            if ores.get("verified_rows") != manifest.get("total_rows"):
                raise RuntimeError(f"open verified {ores.get('verified_rows')} rows, manifest has {manifest.get('total_rows')}")
            for step, gotten in (("load", ltiming.get("over_50ms")), ("open", ores.get("over_50ms"))):
                if gotten != 0:
                    raise RuntimeError(f"{step} had object call(s) over 50 ms: {gotten}")
            results.append(res)
            log("TIMING " + json.dumps(res, separators=(",", ":")))
            log(f"timing {label}: export={res['export_s']}s load={res['load_s']}s open(incl verify)={res['open_s']}s; "
                f"max object call ms load={res['load_max_call_ms']} open={res['open_max_call_ms']} (all <=50ms)")
            stop_worker()
            logf.close()
    finally:
        stop_worker()
        if started_pg:
            run(["docker", "rm", "-f", "-v", pg_name], check=False)
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
        else:
            log("workdir kept: " + str(work))
    log("TIMING SUMMARY " + json.dumps(results, separators=(",", ":")))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--timing", action="store_true", help="time only: export, load, full verify, open at 452/2k/20k tasks")
    ap.add_argument("--timing-sizes", default="452,2000,20000")
    ap.add_argument("--timing-batch", type=int, default=100)
    args = ap.parse_args()
    if args.timing:
        return run_timing(args)
    wait_memory()
    ident = f"{os.getpid()}-{hashlib.sha256(str(time.time()).encode()).hexdigest()[:6]}"
    work = Path(tempfile.mkdtemp(prefix="vtodo-move-proof-", dir=TMP))
    state = work / "worker-state"
    state.mkdir()
    raws = work / "raw"
    raws.mkdir()
    dumps = work / "dumps"
    dumps.mkdir()
    pg_name = f"vtodo-move-pg-{ident}"
    pg_port = free_port()
    worker_port = free_port()
    taken = {pg_port, worker_port}
    env = os.environ.copy()
    env.update({
        "DATABASE_URL": f"postgres://postgres:move@127.0.0.1:{pg_port}/vtodo",
        "SECRET_KEY": "move-proof-secret-key-not-production-0123456789abcdef",
        "INTEGRATIONS_ENCRYPTION_KEY": "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=",
        "DEBUG": "0",
        "ALLOWED_HOSTS": "testserver,127.0.0.1,localhost,todo.crowder.cloud,vtodo.crowdersoup.com",
        "VTODO_PUBLIC_URL": "https://todo.crowder.cloud",
        "VTODO_MCP_PUBLIC_URL": "https://todo.crowder.cloud/mcp",
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "PYTHONPATH": str(REPO),
        "PYTHONUNBUFFERED": "1",
        # Move scripts are single-threaded; Django's psycopg pool workers take ~20s to stop at exit.
        "DB_POOL": "False",
    })
    started_pg = False
    worker_proc = None
    times = {}

    def py_script(script, extra=None, check=True, env_override=None):
        cmd = [str(PY), str(script), *(extra or [])]
        return run(cmd, cwd=str(REPO), env=env_override or env, check=check)

    try:
        log(f"workdir {work}; pg {pg_name} :{pg_port}; worker :{worker_port}")
        r = run(["docker", "run", "-d", "--rm", "--name", pg_name, "--memory=512m", "--cpus=2",
                 "--tmpfs", "/var/lib/postgresql/data:rw",
                 "-e", "POSTGRES_PASSWORD=move", "-e", "POSTGRES_DB=vtodo",
                 "-p", f"127.0.0.1:{pg_port}:5432", "postgres:17"])
        started_pg = True
        deadline = time.time() + 90
        while time.time() < deadline:
            if run(["docker", "exec", pg_name, "pg_isready", "-U", "postgres"], check=False).returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("Postgres did not start")
        log("migrating and seeding made-up Django data ...")
        run([str(PY), "manage.py", "migrate", "--noinput"], cwd=str(REPO), env=env)
        seed_path = raws / "seed.json"
        run([str(PY), str(WORKER / "dev" / "seed_compare.py"), "--out", str(seed_path)], cwd=str(REPO), env=env)
        seed = json.loads(seed_path.read_text())
        api_token = seed["users"]["owner"]["api"]
        oauth_token = seed["users"]["owner"]["oauth"]
        # Ensure some tables that seed_compare leaves empty carry made-up rows too.
        extra_code = """
from django.contrib.sessions.models import Session
from django.utils import timezone
from allauth.socialaccount.models import SocialAccount, SocialApp
from django.contrib.sites.models import Site
from apps.siteadmin.models import SiteSettings
from apps.waitlist.models import WaitlistEntry
from django.db import connection
from oauth2_provider.models import AccessToken, RefreshToken
import uuid
with connection.cursor() as c:
    c.execute("SELECT count(*) FROM socialaccount_socialaccount")
    # What the family's real database had and made-up data didn't (rehearsal of 2026-12-28):
    # 1. a table of a sign-in method that is long gone,
    c.execute("CREATE TABLE indieauth_indieauthidentity (id bigint generated by default as identity primary key, me varchar(2000) not null, user_id bigint not null)")
    c.execute("INSERT INTO indieauth_indieauthidentity (me, user_id) SELECT 'https://made-up.example/', min(id) FROM users_user")
    # 2. the one row of settings, made with the fixed id 1 while its counter never moved.
    c.execute("INSERT INTO siteadmin_sitesettings (id, signup_mode) VALUES (1, 'open') ON CONFLICT (id) DO NOTHING")
    c.execute("SELECT setval(pg_get_serial_sequence('siteadmin_sitesettings', 'id'), 1, false)")
# 3. renewed sign-ins: the new access token names the old refresh token, and that one an access token.
first = AccessToken.objects.filter(application__isnull=False).order_by("id").first()
old = RefreshToken.objects.create(user=first.user, application=first.application, token="made-up-old-refresh", token_family=uuid.uuid4(), revoked=timezone.now())
new = AccessToken.objects.create(user=first.user, application=first.application, token="made-up-renewed-access", expires=timezone.now(), scope=first.scope, source_refresh_token=old)
RefreshToken.objects.create(user=first.user, application=first.application, token="made-up-new-refresh", token_family=old.token_family, access_token=new)
print("ok")
"""
        dj(env, extra_code)

        log("starting Worker ...")
        ready = work / "ready"
        logf = open(work / "worker.log", "w")
        worker_proc = subprocess.Popen(
            ["node", str(WORKER / "dev" / "serve_pages.mjs"), "--port", str(worker_port), "--state", str(state),
             "--ready", str(ready), "--public-url", "https://todo.crowder.cloud", "--loader-token", TOKEN,
             "--secret-key", env["SECRET_KEY"]],
            cwd=str(WORKER), env=env, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True,
        )
        for _ in range(240):
            if ready.exists():
                break
            if worker_proc.poll() is not None:
                raise RuntimeError("Worker exited early:\n" + (work / "worker.log").read_text()[-3000:])
            time.sleep(0.25)
        if not ready.exists():
            raise RuntimeError("Worker did not become ready")
        base = f"http://127.0.0.1:{worker_port}"
        for _ in range(200):
            try:
                urllib.request.urlopen(urllib.request.Request(base + "/up/", headers={"user-agent": USER_AGENT}), timeout=1).read()
                break
            except Exception:
                time.sleep(0.1)
        else:
            raise RuntimeError("Worker did not accept connections:\n" + (work / "worker.log").read_text()[-3000:])
        loader_h = {"x-loader-token": TOKEN}

        # ---- Fresh deployment is closed; export from old Postgres; load ----
        closed_started = time.time()
        st = http("GET", base + "/_load/state", headers=loader_h)[1]
        ok("fresh Worker is closed", st and st["open"] is False and st["loaded"] is False, st)
        api_closed = http("GET", base + "/api/v1/me/", headers={"authorization": "Token " + api_token})
        ok("fresh closed API answers 503 with Retry-After", api_closed[0] == 503 and api_closed[3].get("retry-after") == "30", api_closed[0])
        ok("fresh closed health is 200", http("GET", base + "/up/")[0] == 200)

        dump = dumps / "live"
        t0 = time.time()
        r = py_script(MOVE / "export.py", ["--out", str(dump)])
        log(r.stdout.strip())
        times["export_ms"] = int((time.time() - t0) * 1000)
        manifest = json.loads((dump / "manifest.json").read_text())
        ok("export is read-only and includes all 45 tables", manifest["source"] == "postgresql" and len(manifest["tables"]) == 45 and manifest["total_rows"] > 100, (manifest["source"], len(manifest["tables"]), manifest["total_rows"]))

        t0 = time.time()
        load_cmd = ["--url", base, "--dump", str(dump), "--token", TOKEN, "--run", "move-proof", "--batch", "100", "--verify"]
        r1 = py_script(MOVE / "load.py", load_cmd + ["--stop-after", "7"], check=False)
        ok("load can stop halfway", r1.returncode == 0 and "stopped halfway" in r1.stdout, (r1.returncode, r1.stdout[-200:], r1.stderr[-200:]))
        r2 = py_script(MOVE / "load.py", load_cmd, check=False)
        ok("rerunning load resumes idempotently and verifies", r2.returncode == 0 and "verified row by row" in r2.stdout, (r2.returncode, r2.stdout[-300:], r2.stderr[-300:]))
        times["load_ms"] = int((time.time() - t0) * 1000)
        st = http("GET", base + "/_load/state", headers=loader_h)[1]
        ok("loaded app is still closed", st["loaded"] is True and st["open"] is False, st)

        # ---- Verify against the OLD live database (not the copy): a changed old row is caught ----
        t0 = time.time()
        r = py_script(MOVE / "verify.py", ["--url", base, "--token", TOKEN, "--quiet"])
        ok("verify passes against old live DB", r.returncode == 0 and json.loads(r.stdout)["ok"] is True, r.stderr[-300:])
        times["verify_ms"] = int((time.time() - t0) * 1000)
        dj(env, "from apps.tasks.models import Task; Task.objects.filter(pk=100).update(title='OLD SERVER CHANGED')")
        r = py_script(MOVE / "verify.py", ["--url", base, "--token", TOKEN, "--quiet"], check=False)
        out = r.stderr + r.stdout
        ok("verify fails naming table, row number and column, never the old/new values",
           r.returncode != 0 and "tasks_task" in out and "row " in out and "title" in out and "OLD SERVER CHANGED" not in out,
           (r.returncode, out[-300:]))
        r = py_script(MOVE / "open.py", ["--url", base, "--token", TOKEN], check=False)
        st = http("GET", base + "/_load/state", headers=loader_h)[1]
        ok("open refuses and has no force option when verification fails", r.returncode != 0 and st["open"] is False, (r.returncode, (r.stderr or r.stdout)[-300:]))
        dj(env, "from apps.tasks.models import Task; Task.objects.filter(pk=100).update(title='Plan the week')")

        # ---- Open; tokens keep working (API Token, OAuth Bearer, MCP) ----
        t0 = time.time()
        r = py_script(MOVE / "open.py", ["--url", base, "--token", TOKEN])
        open_res = json.loads(r.stdout)
        times["open_ms"] = int((time.time() - t0) * 1000)
        times["closed_seconds"] = round(time.time() - closed_started, 3)
        st = http("GET", base + "/_load/state", headers=loader_h)[1]
        ok("open runs full verify and opens the app", st["open"] is True and open_res.get("verified_rows") == manifest["total_rows"], (st, open_res))
        ok("API token still works after move", http("GET", base + "/api/v1/me/", headers={"authorization": "Token " + api_token})[0] == 200)
        ok("OAuth Bearer still works after move", http("GET", base + "/api/v1/me/", headers={"authorization": "Bearer " + oauth_token})[0] == 200)
        mcp = http("POST", base + "/mcp", body={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_workspaces", "arguments": {}}}, headers={"authorization": "Bearer " + oauth_token, "accept": "application/json, text/event-stream"})
        ok("MCP OAuth token still works after move", mcp[0] == 200 and "Personal" in mcp[2], (mcp[0], mcp[2][:200]))
        # open again refused; load refused
        ok("open again refused without force", py_script(MOVE / "open.py", ["--url", base, "--token", TOKEN], check=False).returncode != 0)
        ok("load refused after opening", py_script(MOVE / "load.py", load_cmd, check=False).returncode != 0)

        # ---- Receipt: response lost after commit then retry same id applies once ----
        rec = {"id": "proof-receipt-1", "email": "receipt-proof@example.test", "joined_at": "2026-01-01T00:00:00.000000Z", "now": "2026-01-01T00:00:00.000000Z", "drop": True}
        dropped = http("POST", base + "/_load/test/receipt", body=rec, headers=loader_h)
        ok("simulated response lost after commit is 503", dropped[0] == 503, dropped[0])
        rec2 = {k: v for k, v in rec.items() if k != "drop"}
        got = http("POST", base + "/_load/test/receipt", body=rec2, headers=loader_h)
        ok("receipt retry returns first answer without duplicating", got[0] == 200 and got[1].get("replayed") is True, got[:3])

        # ---- Mutate whole state through the new app (create/update/comment/project/delete) ----
        shared = {"x-workspace-id": "14", "authorization": "Token " + api_token}
        created = http("POST", base + "/api/v1/tasks/", body={
            "title": "Made in new app", "notes": "proof", "due_date": "2026-12-31", "due_time": "09:30", "tags": ["new"],
            "custom_fields": {"Waiting on": 2, "Notes": "proof field", "Priority": "Normal", "Score": 2.5, "Flag": True, "When": "2026-10-01"},
            "field_reasons": {"Waiting on": "need member"},
        }, headers=shared)
        ok("create task in new app", created[0] == 201 and created[1].get("id", 0) > 0, created[:3])
        new_id = created[1]["id"]
        patched = http("PATCH", base + f"/api/v1/tasks/{new_id}/", body={"title": "Changed in new app", "status": "in_progress"}, headers=shared)
        ok("patch task in new app", patched[0] == 200 and patched[1].get("title") == "Changed in new app", patched[:3])
        comment = http("POST", base + f"/api/v1/tasks/{new_id}/comments/", body={"body": "new comment from port"}, headers=shared)
        ok("comment in new app", comment[0] == 201, comment[:3])
        proj = http("POST", base + "/api/v1/projects/", body={"name": "Proof Project", "color": "teal"}, headers=shared)
        ok("project in new app", proj[0] == 201, proj[:3])
        patched_old = http("PATCH", base + "/api/v1/tasks/101/", body={"title": "Changed old task in new app"}, headers=shared)
        ok("patch existing seeded task in new app", patched_old[0] == 200 and patched_old[1].get("title") == "Changed old task in new app", patched_old[:3])
        deleted = http("DELETE", base + "/api/v1/tasks/100/", headers=shared)
        ok("delete seeded task in new app", deleted[0] == 204, deleted[:3])
        # Port-only rows: session key > 40 chars and an auth_account_links row.
        long_key = "f" * 64
        mig = {"migrations": json.dumps([
            {"version": 99090, "name": "proof_port_rows", "statements": [
                f"INSERT OR REPLACE INTO django_session (session_key, session_data, expire_date) VALUES ('{long_key}', '{{\"user_id\":1}}', '2030-01-01T00:00:00.000000Z')",
                "INSERT OR REPLACE INTO auth_account_links (id, issuer, sub, user_id, created_at) VALUES (1, 'https://id.crowder.cloud', 'proof-sub-1', 1, '2026-01-01T00:00:00.000000Z')",
            ]},
        ])}
        migr = http("POST", base + "/_load/test/migration", body=mig, headers=loader_h)
        ok("port-only session and auth link rows inserted", migr[0] == 200, migr[:3])

        # ---- Close; closed API 503; reopen/close again ----
        t0 = time.time()
        r = py_script(MOVE / "close.py", ["--url", base, "--token", TOKEN])
        times["close_ms"] = int((time.time() - t0) * 1000)
        ok("close reports closed", json.loads(r.stdout).get("closed") is True, r.stdout)
        closed_api = http("GET", base + "/api/v1/me/", headers={"authorization": "Token " + api_token})
        ok("closed API answers 503 with Retry-After", closed_api[0] == 503 and closed_api[3].get("retry-after") == "30", (closed_api[0], closed_api[3].get("retry-after")))
        ok("closed health stays 200", http("GET", base + "/up/")[0] == 200)
        ok("load refused while closed after first open", py_script(MOVE / "load.py", load_cmd, check=False).returncode != 0)
        ok("open refused while closed after first open", py_script(MOVE / "open.py", ["--url", base, "--token", TOKEN], check=False).returncode != 0)
        # Reopen then close again for the way back.
        code = "import sys; sys.path.insert(0,'worker/move'); import obj; print(obj.reopen_app(%r, %r))" % (base, TOKEN)
        rr = run([str(PY), "-c", code], cwd=str(REPO), env=env)
        ok("reopen works deliberately", "reopened" in rr.stdout and http("GET", base + "/api/v1/me/", headers={"authorization": "Token " + api_token})[0] == 200, rr.stdout)
        r = py_script(MOVE / "close.py", ["--url", base, "--token", TOKEN])
        ok("closed again before going back", json.loads(r.stdout).get("closed") is True, r.stdout)

        # Typed comparison: same instant/JSON value written differently is equal; real changes differ.
        cmp_code = (
            "import sys; sys.path.insert(0, " + repr(str(MOVE)) + "); import verify\n"
            "print('TS1', verify.cmp_cell('2026-01-01T00:00:00.001Z') == verify.cmp_cell('2026-01-01T00:00:00.001000Z'))\n"
            "print('TS2', verify.cmp_cell('2026-01-01T00:00:00Z') == verify.cmp_cell('2026-01-01T00:00:00.000000Z'))\n"
            "print('TS3', verify.cmp_cell('2026-01-01T00:00:00.001Z') != verify.cmp_cell('2026-01-01T00:00:00.002Z'))\n"
            "print('JSON', verify.cmp_cell('{\"b\":2,\"a\":1}') == verify.cmp_cell('{\"a\": 1, \"b\": 2}'))\n"
            "print('JSONDIFF', verify.cmp_cell('{\"a\":1}') != verify.cmp_cell('{\"a\":2}'))\n"
        )
        rc = run([str(PY), "-c", cmp_code], cwd=str(REPO), env=env)
        ok("typed compare accepts timestamp and JSON spelling differences only", all(x in rc.stdout for x in ("TS1 True", "TS2 True", "TS3 True", "JSON True", "JSONDIFF True")), rc.stdout + rc.stderr)

        # ---- Way back: dry run checks, then apply and verify old server whole state ----
        # Run back.py exactly like WINDOW-1.md: no PYTHONPATH supplied.
        back_env = {k: v for k, v in env.items() if k != "PYTHONPATH"}
        old_task_100 = dj(env, "from apps.tasks.models import Task; print(Task.objects.filter(pk=100).exists())")
        ok("old server still has seeded task before back", old_task_100.strip().splitlines()[-1] == "True", old_task_100)

        # Old-side additions, changes and deletions since the move snapshot stop back before any write.
        owner_session = seed["users"]["owner"]["session"]["django"]
        member_session = seed["users"]["member"]["session"]["django"]
        session_state = work / "proof_old_sessions.json"
        dj(env, f"""
import datetime, json
from django.contrib.sessions.models import Session
state = {{}}
for key in ({owner_session!r}, {member_session!r}):
    s = Session.objects.get(session_key=key)
    state[key] = {{"data": s.session_data, "expire": s.expire_date.isoformat()}}
open({str(session_state)!r}, "w").write(json.dumps(state))
Session.objects.create(session_key="proof-old-added-session", session_data="SECRET-OLD-ADDED", expire_date=datetime.datetime(2030, 1, 1, tzinfo=datetime.timezone.utc))
Session.objects.filter(session_key={member_session!r}).delete()
Session.objects.filter(session_key={owner_session!r}).update(session_data="SECRET-OLD-CHANGED")
""")
        r = py_script(MOVE / "back.py", ["--url", base, "--token", TOKEN, "--apply"], check=False, env_override=back_env)
        old_out = r.stderr + r.stdout
        conflicts = [ln for ln in old_out.splitlines() if ln.startswith("CONFLICT ")]
        ok("back refuses old-side added, changed and deleted rows since the move snapshot, naming only table and row",
           r.returncode == 2 and len(conflicts) == 3 and all(re.fullmatch(r"CONFLICT django_session row \d+", ln) for ln in conflicts)
           and "SECRET-OLD" not in old_out and owner_session not in old_out and member_session not in old_out
           and f"CONFLICT tasks_task row " not in old_out, (r.returncode, old_out[-800:], conflicts))
        untouched = dj(env, f"""
from django.contrib.sessions.models import Session
from apps.tasks.models import Task
print("NEWABSENT", not Task.objects.filter(pk={new_id}).exists())
print("ADDED", Session.objects.filter(session_key="proof-old-added-session", session_data="SECRET-OLD-ADDED").exists())
print("CHANGED", Session.objects.filter(session_key={owner_session!r}, session_data="SECRET-OLD-CHANGED").exists())
print("DELETED", not Session.objects.filter(session_key={member_session!r}).exists())
""")
        ok("refused old-side changes stopped before writing anything in old Postgres",
           all(x in untouched for x in ("NEWABSENT True", "ADDED True", "CHANGED True", "DELETED True")), untouched)
        dj(env, f"""
import datetime, json
from django.contrib.sessions.models import Session
state = json.load(open({str(session_state)!r}))
Session.objects.filter(session_key="proof-old-added-session").delete()
for key, val in state.items():
    Session.objects.update_or_create(session_key=key, defaults={{"session_data": val["data"], "expire_date": datetime.datetime.fromisoformat(val["expire"])}})
""")

        r = py_script(MOVE / "back.py", ["--url", base, "--token", TOKEN], env_override=back_env)
        dry = json.loads(r.stdout)
        ok("back dry run finds changes without writing", dry["dry_run"] is True and dry["rows_insert"] + dry["rows_update"] + dry["rows_delete"] > 0 and dry["skipped_new_tables"], dry)
        ok("back dry run counts only real updates and reports deletions",
           dry["rows_update"] == 4 and dry["rows_delete"] == 5 and dry["rows_update"] + dry["rows_insert"] + dry["rows_delete"] < manifest["total_rows"], dry)
        ok("back dry run left old DB untouched", dj(env, "from apps.tasks.models import Task; print(Task.objects.filter(pk=100).exists())").strip().splitlines()[-1] == "True")
        # A real mismatch found during verification rolls the whole back transaction back.
        dj(env, f"""
from django.db import connection
with connection.cursor() as c:
    c.execute("CREATE OR REPLACE FUNCTION vtodo_proof_back_fail() RETURNS trigger AS $$ BEGIN IF NEW.id = {new_id} THEN NEW.title := 'changed by trigger'; END IF; RETURN NEW; END; $$ LANGUAGE plpgsql")
    c.execute("DROP TRIGGER IF EXISTS vtodo_proof_back_fail ON tasks_task")
    c.execute("CREATE TRIGGER vtodo_proof_back_fail BEFORE INSERT OR UPDATE ON tasks_task FOR EACH ROW EXECUTE FUNCTION vtodo_proof_back_fail()")
""")
        rf = py_script(MOVE / "back.py", ["--url", base, "--token", TOKEN, "--apply"], check=False, env_override=back_env)
        ok("back verification failure exits nonzero", rf.returncode != 0 and "back verification failed" in (rf.stderr + rf.stdout), (rf.returncode, rf.stderr[-300:]))
        unchanged = dj(env, f"""
from apps.tasks.models import Task, TaskComment, Project
print('NEW', Task.objects.filter(pk={new_id}).exists())
print('OLD100', Task.objects.filter(pk=100).exists())
print('COMMENT', TaskComment.objects.filter(task_id={new_id}).exists())
print('PROJECT', Project.objects.filter(name='Proof Project').exists())
""")
        for line in unchanged.splitlines(): log("  " + line)
        ok("failed back verification rolled back every write", "NEW False" in unchanged and "OLD100 True" in unchanged and "COMMENT False" in unchanged and "PROJECT False" in unchanged, unchanged)
        dj(env, """
from django.db import connection
with connection.cursor() as c:
    c.execute("DROP TRIGGER IF EXISTS vtodo_proof_back_fail ON tasks_task")
    c.execute("DROP FUNCTION IF EXISTS vtodo_proof_back_fail()")
""")
        cut = py_script(MOVE / "back.py", ["--url", base, "--token", TOKEN, "--apply"], check=False, env_override={**back_env, "VTODO_TEST_CUT_BEFORE_PROMOTE": "1"})
        ok("cut after Postgres commit before baseline promotion stops with a pending baseline",
           cut.returncode == 3 and "cut after Postgres commit before baseline promotion" in (cut.stderr + cut.stdout), (cut.returncode, cut.stderr[-300:]))
        after_cut = dj(env, f"from apps.tasks.models import Task; print('NEW', Task.objects.filter(pk={new_id}, title='Changed in new app').exists())")
        ok("the old database has the committed changes after that cut", "NEW True" in after_cut, after_cut)
        t0 = time.time()
        r = py_script(MOVE / "back.py", ["--url", base, "--token", TOKEN, "--apply"], env_override=back_env)
        back_res = json.loads(r.stdout)
        times["back_ms"] = int((time.time() - t0) * 1000)
        ok("back after that cut accepts the pending baseline, changes nothing and promotes it",
           back_res["dry_run"] is False and back_res.get("rows_insert") == 0 and back_res.get("rows_update") == 0 and back_res.get("rows_delete") == 0, back_res)
        ok("back applies whole state and verifies", back_res["dry_run"] is False and back_res.get("verified_rows", 0) > 0, back_res)
        check = dj(env, f"""
from apps.tasks.models import Task, TaskComment, Project
from apps.waitlist.models import WaitlistEntry
from django.contrib.sessions.models import Session
from django.test import Client
print('T100', Task.objects.filter(pk=100).exists())
print('NEW', Task.objects.filter(pk={new_id}, title='Changed in new app', notes='proof').exists())
print('CHANGED_OLD', Task.objects.filter(pk=101, title='Changed old task in new app').exists())
print('COMMENT', TaskComment.objects.filter(task_id={new_id}, body='new comment from port').exists())
print('PROJECT', Project.objects.filter(name='Proof Project').exists())
print('RECEIPT', WaitlistEntry.objects.filter(email='receipt-proof@example.test').count())
print('LONG_SESSION', Session.objects.filter(session_key='{long_key}').exists())
c = Client()
r = c.get('/api/v1/me/', HTTP_AUTHORIZATION='Token {api_token}')
print('TOKEN_ME', r.status_code, r.json().get('id') if r.status_code == 200 else '')
r2 = c.get('/api/v1/me/', HTTP_AUTHORIZATION='Bearer {oauth_token}')
print('OAUTH_ME', r2.status_code, r2.json().get('id') if r2.status_code == 200 else '')
""")
        for line in check.splitlines():
            log("  " + line)
        ok("deleted task is gone from old DB", "T100 False" in check, check)
        ok("new/changed task arrived in old DB", "NEW True" in check, check)
        ok("existing task changed in the new app was updated in old DB", "CHANGED_OLD True" in check, check)
        ok("new comment arrived in old DB", "COMMENT True" in check, check)
        ok("new project arrived in old DB", "PROJECT True" in check, check)
        ok("receipt-created waitlist row arrived in old DB once", "RECEIPT 1" in check, check)
        ok("port-only long session key was not written to Django", "LONG_SESSION False" in check, check)
        ok("old API token still works after back", "TOKEN_ME 200 1" in check, check)
        ok("old OAuth token still works after back", "OAUTH_ME 200 1" in check, check)
        # Sequences: old Postgres next values must continue above the object's ids.
        seq_ok = dj(env, """
from django.db import connection
with connection.cursor() as c:
    cur = c
    cur.execute("SELECT pg_get_serial_sequence('tasks_task','id')")
    seq = cur.fetchone()[0]
    cur.execute(f"SELECT last_value, is_called FROM {seq}")
    last_value, is_called = cur.fetchone()
print('SEQ', last_value, is_called)
""")
        line = seq_ok.strip().splitlines()[-1]
        parts = line.split()
        ok("old Postgres sequence continues above new object ids", parts[0] == "SEQ" and int(parts[1]) >= new_id and parts[2] in ("t", "True"), seq_ok)

        # Going back again with the old app untouched stays possible.
        r = py_script(MOVE / "back.py", ["--url", base, "--token", TOKEN, "--apply"], env_override=back_env)
        back2 = json.loads(r.stdout)
        ok("going back twice with old app untouched succeeds", back2.get("dry_run") is False and back2.get("verified_rows") == back_res.get("verified_rows"), (r.returncode, back2))
        ok("second way back counts no inserts, updates or deletions",
           back2.get("rows_insert") == 0 and back2.get("rows_update") == 0 and back2.get("rows_delete") == 0, back2)
        # An old-side change since the last way back stops the next one before writing.
        dj(env, "from apps.tasks.models import Task; Task.objects.filter(pk=101).update(title='SECRET-OLD-SINCE-LAST')")
        r = py_script(MOVE / "back.py", ["--url", base, "--token", TOKEN, "--apply"], check=False, env_override=back_env)
        last_out = r.stderr + r.stdout
        last_conflicts = [ln for ln in last_out.splitlines() if ln.startswith("CONFLICT ")]
        ok("second way back refuses an old-side change since the last way back, naming only table and row",
           r.returncode == 2 and len(last_conflicts) == 1 and re.fullmatch(r"CONFLICT tasks_task row \d+", last_conflicts[0])
           and "SECRET-OLD-SINCE-LAST" not in last_out, (r.returncode, last_out[-500:], last_conflicts))
        kept = dj(env, "from apps.tasks.models import Task; print(Task.objects.get(pk=101).title)")
        ok("refused second way back left the old-side change untouched", kept.strip().splitlines()[-1] == "SECRET-OLD-SINCE-LAST", kept)
        dj(env, "from apps.tasks.models import Task; Task.objects.filter(pk=101).update(title='Changed old task in new app')")

        log("TIMES " + json.dumps(times))
        log(f"closed seconds: {times.get('closed_seconds')}")
        if FAILS:
            log("PROOF FAILED: " + ", ".join(FAILS))
            return 1
        log(f"PROOF PASSED ({COUNT} checks)")
        return 0
    finally:
        try:
            if worker_proc and worker_proc.poll() is None:
                os.killpg(worker_proc.pid, signal.SIGTERM)
                try:
                    worker_proc.wait(10)
                except subprocess.TimeoutExpired:
                    os.killpg(worker_proc.pid, signal.SIGKILL)
        except Exception:
            pass
        if started_pg:
            run(["docker", "rm", "-f", "-v", pg_name], check=False)
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
        else:
            log("workdir kept: " + str(work))


if __name__ == "__main__":
    sys.exit(main())
