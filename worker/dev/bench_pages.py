#!/usr/bin/env python3
"""Measures Board/List page speed against Django at 2,000 and 20,000 tasks.

Starts its own --rm throwaway Postgres and Miniflare object, seeds PAGES_TASKS
tasks, loads the export and compares Django vs Worker median HTTP time and
body size, plus Worker object rows/bytes/timing from x-bench headers.
Usage: python3 worker/dev/bench_pages.py --tasks 2000 [--no-build]
"""
from __future__ import annotations
import argparse, datetime, json, os, shutil, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_pages as cp

WORK = Path(f"{os.environ.get('VTODO_TMP', '/tmp/opencode')}/vtodo-bench-check")

def percentile(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs)-1, int(round((len(xs)-1)*p)))]

def measure(fn, n=5):
    vals = []
    first = None
    for _ in range(n):
        t0 = time.perf_counter()
        r = fn()
        dt = (time.perf_counter() - t0) * 1000
        vals.append(dt)
        if first is None: first = r
    return vals, first

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", type=int, default=2000)
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--runs", type=int, default=5)
    args = ap.parse_args()
    cp.wait_memory(3.0)
    if WORK.exists(): shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    if not args.no_build:
        env = os.environ.copy(); env["PATH"] = os.path.expanduser("~/.blood/bin") + os.pathsep + env.get("PATH", "")
        for cmd, cwd in ((["node","tools/static.mjs"], cp.ROOT), (["npx","artery","build"], cp.ROOT)):
            r = cp.run(cmd, cwd=cwd, env=env)
            if r.returncode: raise RuntimeError(r.stdout + r.stderr)
    (WORK/"pages_settings.py").write_text(cp.SETTINGS_PY)
    (WORK/"freeze_asgi.py").write_text(cp.FREEZE_ASGI_PY)
    pg_name = f"vtodo-bench-pg-{os.getpid()}-{os.urandom(2).hex()}"
    pg_port = cp.free_port()
    started = False
    servers = None
    try:
        r = cp.run(["docker","run","-d","--rm","--name",pg_name,"--memory=512m","--cpus=2","--tmpfs","/var/lib/postgresql/data:rw","-p",f"127.0.0.1:{pg_port}:5432","-e","POSTGRES_PASSWORD=pages","-e","POSTGRES_DB=vtodo","postgres:17"])
        if r.returncode: raise RuntimeError(r.stderr)
        started = True
        for _ in range(360):
            if cp.run(["docker","exec",pg_name,"pg_isready","-U","postgres"]).returncode == 0: break
            time.sleep(0.25)
        else: raise RuntimeError("postgres not ready")
        db_env = os.environ.copy()
        db_env.update({
            "DJANGO_SETTINGS_MODULE":"pages_settings","CHECK_PAGES_WORK":str(WORK),"FIXED_NOW_MS":str(cp.FIXED_MS),
            "PYTHONPATH":f"{WORK}:{cp.APP}","PAGES_TASKS":str(args.tasks),
            "DATABASE_URL":f"postgres://postgres:pages@127.0.0.1:{pg_port}/vtodo",
            "SECRET_KEY":"check-pages-secret-key-not-production-0123456789",
            "INTEGRATIONS_ENCRYPTION_KEY":"Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=",
            "ADMIN_EMAILS":"owner@example.test",
        })
        for cmd in (["manage.py","migrate","--noinput"], ["manage.py","collectstatic","--noinput","--clear","-v","0"]):
            rr = cp.run([cp.VENV_PY,*cmd], cwd=cp.APP, env=db_env)
            if rr.returncode: raise RuntimeError(rr.stdout + rr.stderr)
        rr = cp.run([cp.VENV_PY, str(HERE/"seed_pages.py")], cwd=cp.APP, env=db_env)
        if rr.returncode: raise RuntimeError(rr.stdout + rr.stderr)
        print(rr.stdout.strip())
        meta = json.loads((WORK/"meta.json").read_text())
        dump = WORK/"dump"
        rr = cp.run([cp.VENV_PY, str(Path(cp.ROOT)/"move"/"export.py"), "--out", str(dump)], cwd=cp.APP, env=db_env)
        if rr.returncode: raise RuntimeError(rr.stdout + rr.stderr)
        servers = cp.Servers(work=WORK, pg_name=pg_name, pg_port=pg_port)
        servers.start_django(); servers.start_worker()
        rr = cp.run([cp.VENV_PY, str(Path(cp.ROOT)/"move"/"load.py"), "--url", f"http://127.0.0.1:{servers.worker_port}", "--dump", str(dump), "--token", "test-loader-secret", "--run", f"bench-{os.getpid()}", "--batch", "200"], cwd=cp.APP, env=db_env)
        if rr.returncode: raise RuntimeError(rr.stdout + rr.stderr)
        import check_actions as ca
        ca.open_worker(servers.worker_port)
        stmts = []
        for ws in meta["worker_sessions"]:
            data = ws["data"].replace("'", "''")
            stmts.append(f"INSERT OR REPLACE INTO django_session (session_key, session_data, expire_date) VALUES ('{ws['key']}', '{data}', '{ws['expires']}')")
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", servers.worker_port, timeout=120)
        c.request("POST", "/_load/test/migration", body=json.dumps({"migrations": json.dumps([{"version": 100101, "name": "bench_sessions", "statements": stmts}])}), headers={"content-type":"application/json","x-loader-token":"test-loader-secret","x-vtodo-now":str(cp.FIXED_SEC)})
        rr = c.getresponse(); rr.read(); c.close()
        if rr.status != 200: raise RuntimeError("worker sessions failed")
        sessions = meta["sessions"]
        results = []
        for role in ("owner", "member", "viewer"):
            for page_name, path in (("board","/board/"),("list","/list/")):
                cd = sessions[role]["django"]; cw = sessions[role]["port"]
                # warm once
                cp.fetch(servers.django_port, path, cd)
                cp.fetch(servers.worker_port, path, cw, headers={"x-bench":"1"}, now_header=True)
                dj_vals, dj_r = measure(lambda: cp.fetch(servers.django_port, path, cd), args.runs)
                wk_vals, wk_r = measure(lambda: cp.fetch(servers.worker_port, path, cw, headers={"x-bench":"1"}, now_header=True), args.runs)
                hdr = {k.lower(): v for k, v in wk_r["headers"]}
                results.append({
                    "role": role, "page": page_name, "tasks": args.tasks,
                    "django_ms": round(percentile(dj_vals, 0.5), 1),
                    "worker_ms": round(percentile(wk_vals, 0.5), 1),
                    "django_bytes": len(dj_r["body"]), "worker_bytes": len(wk_r["body"]),
                    "object_ms": int(hdr.get("x-bench-object-ms", 0) or 0),
                    "rows_read": int(hdr.get("x-bench-rows", 0) or 0),
                    "tasks_returned": int(hdr.get("x-bench-tasks", 0) or 0),
                    "task_json_bytes": int(hdr.get("x-bench-task-json-bytes", 0) or 0),
                    "worker_total_ms": int(hdr.get("x-bench-worker-ms", 0) or 0),
                    "status": [dj_r["status"], wk_r["status"]],
                })
        out = WORK / f"bench-{args.tasks}.json"
        out.write_text(json.dumps(results, indent=1))
        print(f"{'role':<8} {'page':<6} {'tasks':>6} {'django ms':>9} {'worker ms':>9} {'object ms':>9} {'rows':>7} {'tasks out':>9} {'json B':>9} {'django B':>9} {'worker B':>9}")
        for x in results:
            print(f"{x['role']:<8} {x['page']:<6} {x['tasks']:>6} {x['django_ms']:>9} {x['worker_ms']:>9} {x['object_ms']:>9} {x['rows_read']:>7} {x['tasks_returned']:>9} {x['task_json_bytes']:>9} {x['django_bytes']:>9} {x['worker_bytes']:>9}")
        copy = Path("/tmp/opencode") / f"bench-{args.tasks}.json"
        copy.write_text(json.dumps(results, indent=1))
    finally:
        if servers: servers.stop()
        if started: cp.run(["docker","rm","-f",pg_name])
        try: shutil.rmtree(WORK)
        except Exception: pass

if __name__ == "__main__":
    main()
