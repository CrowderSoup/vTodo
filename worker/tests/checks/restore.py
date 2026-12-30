#!/usr/bin/env python3
"""vTodo comes back from the encrypted backup alone into a new, empty Worker object
and bucket through worker/move/restore.py: tables, rows, all sequences and the open
marker; refusals for a non-empty object or bucket; and the restored app works."""
import gzip, json, os, shutil, socket, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKER = HERE.parents[1]
REPO = WORKER.parents[1]
COMMON = REPO / "vSuite-blood" / "common" / "backup"
sys.path.insert(0, str(COMMON))
import rehearsal

TMP = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else tempfile.gettempdir()
TOKEN = "test-loader-secret"
NOW = 1800000000
failed = []


def ok(name, cond, more=""):
    if cond:
        print("PASS", name, flush=True)
    else:
        failed.append(name)
        print("FAIL", name, str(more)[:1800], flush=True)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def http(base, method, path, body=None, headers=None, timeout=120):
    h = {"user-agent": "vtodo-restore-proof/1", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body, separators=(",", ":")).encode()
        h["content-type"] = "application/json"
    req = urllib.request.Request(base + "/" + path.lstrip("/"), data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw, status = r.read(), r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    text = raw.decode("utf-8", "replace")
    try:
        js = json.loads(text)
    except Exception:
        js = None
    return status, js, text


class Worker:
    def __init__(self, state, logpath):
        self.state, self.port = state, free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.log = open(logpath, "w")
        self.proc = subprocess.Popen(["node", str(HERE / "restore_worker.mjs"), state, str(self.port)], cwd=str(WORKER), stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(400):
            if self.proc.poll() is not None:
                raise RuntimeError("worker exited: " + Path(logpath).read_text()[-1000:])
            try:
                if http(self.base, "GET", "up/")[0] == 200:
                    return
            except Exception:
                pass
            time.sleep(0.05)
        raise RuntimeError("worker didn't start")

    def call(self, method, path, body=None, headers=None):
        return http(self.base, method, path, body, headers)

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill(); self.proc.wait()
        self.log.close()


def dump_all(w):
    H = {"x-loader-token": TOKEN}
    out = {}
    for table in TABLE_NAMES:
        rows, after = [], ""
        while True:
            st, js, text = w.call("POST", "_load/dump", {"table": table, "after": after, "limit": 2000}, H)
            if st != 200 or not js or js.get("ok") is not True:
                raise RuntimeError(f"dump {table}: {st} {text[:300]}")
            rows.extend(js["rows"])
            if js.get("done"):
                break
            nxt = str(js.get("next_after", ""))
            if not nxt or nxt == after:
                raise RuntimeError("dump cursor stuck")
            after = nxt
        out[table] = rows
    return out


def seqs(w):
    st, js, text = w.call("GET", "_load/sequences", None, {"x-loader-token": TOKEN})
    assert st == 200 and js and js.get("ok"), text
    return {s["name"]: str(s["seq"]) for s in js["sequences"]}


# The exact reviewed 45-table list from common apps config.
TABLE_NAMES = json.loads((COMMON / "apps.json").read_text())[0]["tables"]
assert len(TABLE_NAMES) == 45

work = Path(tempfile.mkdtemp(prefix="vtodo-restore-", dir=TMP))
os.environ["LOADER_TOKEN"] = TOKEN
workers = []
R = None
try:
    # ---- source Worker: made-up data, a real export ----
    src_state = str(work / "src")
    src = Worker(src_state, work / "src.log"); workers.append(src)
    H = {"x-loader-token": TOKEN, "x-vtodo-now": str(NOW)}
    st, js, text = src.call("POST", "_load/open", {"test_open": True}, H)
    ok("source test app opens", st == 200 and js and js.get("ok") is True, text)
    stmts = [
        "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',NULL,0,'alice','Alice','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
        "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (2,'!',NULL,0,'agent','Agent','',1,0,'2026-01-01T00:00:00Z','UTC','agent',1)",
        "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (14,'Personal','personal','2026-01-01T00:00:00Z',1)",
        "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner','2026-01-01T00:00:00Z',1,14)",
        "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (1,'To Do','todo',0,'',0,14,1)",
        "INSERT OR REPLACE INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (1,'Board','2026-01-01T00:00:00Z',14,1)",
        "INSERT OR REPLACE INTO tasks_project (id,name,color,is_archived,created_at,created_by_id,workspace_id) VALUES (30,'Chores','teal',0,'2026-01-01T00:00:00Z',1,14)",
        "INSERT OR REPLACE INTO authtoken_token (key,created,user_id) VALUES ('tok1','2026-01-01T00:00:00Z',1)",
        "INSERT OR REPLACE INTO django_session (session_key,session_data,expire_date) VALUES ('sess1','{\"user_id\":1}','2030-01-01T00:00:00Z')",
        "INSERT OR REPLACE INTO auth_account_links (id,issuer,sub,user_id,created_at) VALUES (1,'https://id.crowder.cloud','sub-1',1,'2026-01-01T00:00:00Z')",
        "INSERT OR REPLACE INTO request_receipts (id,answer,created_at) VALUES ('r1','42','2026-01-01T00:00:00Z')",
        "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (100,'First','notes','todo',0,NULL,'[\"home\"]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,1,0,NULL,'completion','',NULL,NULL,14,2,NULL,NULL,'u100',30,'{}','{}')",
        "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (101,'Second','','todo',1,NULL,'[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,1,0,NULL,'completion','',NULL,NULL,14,2,NULL,NULL,'u101',NULL,'{}','{}')",
        "DELETE FROM tasks_task WHERE id=101",
        "INSERT OR REPLACE INTO tasks_taskcomment (id,task_id,author_id,body,created_at) VALUES (300,100,1,'hello','2026-01-01T00:00:00Z')",
        "INSERT OR REPLACE INTO waitlist_waitlistentry (id,email,joined_at) VALUES (1,'a@example.test','2026-01-01T00:00:00Z')",
        "INSERT OR REPLACE INTO waitlist_waitlistentry (id,email,joined_at) VALUES (5,'gone@example.test','2026-01-01T00:00:00Z')",
        "DELETE FROM waitlist_waitlistentry WHERE id=5",
    ]
    st, js, text = src.call("POST", "_load/test/migration", {"migrations": json.dumps([{"version": 99700, "name": "restore_seed", "statements": stmts}])}, H)
    ok("source seed applied", st == 200 and js and js.get("ok") is True, text[:500])
    st, js, text = src.call("POST", "api/_test/scheduled", {"action": "export", "nowMs": NOW * 1000}, H)
    ok("source export published", st == 200 and js and js["jobs"][0]["detail"]["ok"] is True, text[:800])
    lost = dump_all(src)
    lost["request_receipts"] = []  # answers are kept for ten minutes and never exported
    lost_seq = seqs(src)
    ok("source has an auth link, a sequence ahead of MAX(id), and the export drops receipts",
       len(lost["auth_account_links"]) == 1 and lost_seq.get("waitlist_waitlistentry") == "5"
       and lost_seq.get("tasks_task") == "101" and lost["request_receipts"] == [], (lost_seq.get("waitlist_waitlistentry"), lost_seq.get("tasks_task")))
    src.stop(); workers.remove(src)

    # ---- the nightly backup, encrypted, then everything local is lost ----
    R = rehearsal.Rehearsal(str(work / "backup"), "vtodo", "vtodo-test-files")
    with rehearsal.s3(str(WORKER), src_state, "vtodo-test-files") as endpoint:
        said = R.backup(endpoint, NOW + 3600)
    ok("an encrypted backup of the night's export", "backup ok" in said and (R.offsite / "vtodo" / "index.json.age").exists(), said)
    back_piece = next((R.offsite / "vtodo" / "exports").glob("*.age"))
    ok("the backup files on disk are encrypted", back_piece.read_bytes().startswith(b"age-encryption.org/v1\n"), back_piece)
    shutil.rmtree(src_state); shutil.rmtree(R.state)

    script = str(WORKER / "move" / "restore.py")
    target = lambda w: f"worker={w.base},bucket=vtodo-test-files"

    # Refuses a target with a row (closed, started load) and changes nothing.
    badrow_state = str(work / "badrow")
    badrow = Worker(badrow_state, work / "badrow.log"); workers.append(badrow)
    HB = {"x-loader-token": TOKEN}
    st, js, text = badrow.call("POST", "_load/begin", {"run": "not-this-one", "manifest_hash": "x"}, HB)
    ok("bad target begins its own partial load", st == 200 and js and js.get("ok") is True, text)
    st, js, text = badrow.call("POST", "_load/dump", {"table": "users_user", "after": "", "limit": 1}, HB)
    user_cols = js["columns"]
    row77 = {"id": 77, "password": "!", "last_login": None, "is_superuser": 0, "username": "bo", "display_name": "Bo", "avatar_url": "", "is_active": 1, "is_staff": 0, "date_joined": "2026-01-01T00:00:00Z", "timezone": "UTC", "kind": "human", "parent_id": None}
    st, js, text = badrow.call("POST", "_load/step", {"run": "not-this-one", "table": "users_user", "cursor": 0, "rows": json.dumps([[row77[c] for c in user_cols]])}, HB)
    ok("bad target has one row", st == 200 and js and js.get("ok") is True and js.get("inserted") == 1, text)
    with rehearsal.s3(str(WORKER), badrow_state, "vtodo-test-files") as endpoint:
        r = R.restore(script, target(badrow), endpoint)
    ok("restore refuses a target that has rows", r.returncode == 1 and "isn't empty" in r.stderr and "users_user has rows" in r.stderr, (r.returncode, r.stdout, r.stderr))
    ok("refused target was left alone", len(dump_all(badrow)["users_user"]) == 1 and badrow.call("GET", "_load/state", None, HB)[1]["open"] is False)
    badrow.stop(); workers.remove(badrow); shutil.rmtree(badrow_state)

    # Refuses a target bucket with an object, and writes no row.
    badbucket_state = str(work / "badbucket")
    badbucket = Worker(badbucket_state, work / "badbucket.log"); workers.append(badbucket)
    with rehearsal.s3(str(WORKER), badbucket_state, "vtodo-test-files") as endpoint:
        rehearsal.put(rehearsal.client(endpoint), "vtodo-test-files", "exports/latest.json", b"{}")
        r = R.restore(script, target(badbucket), endpoint)
        ok("restore refuses a bucket with an object", r.returncode == 1 and "bucket vtodo-test-files has objects" in r.stderr, (r.returncode, r.stdout, r.stderr))
    ok("refused bucket target has no rows and is still closed", dump_all(badbucket)["users_user"] == [] and badbucket.call("GET", "_load/state", None, HB)[1]["open"] is False)
    badbucket.stop(); workers.remove(badbucket); shutil.rmtree(badbucket_state)

    # ---- the real restore into a fresh, empty Worker and bucket, from the off-site copy alone ----
    dst_state = str(work / "dst")
    dst = Worker(dst_state, work / "dst.log"); workers.append(dst)
    with rehearsal.s3(str(WORKER), dst_state, "vtodo-test-files") as endpoint:
        t0 = time.time(); r = R.restore(script, target(dst), endpoint); print(r.stdout.rstrip() + f" ({time.time() - t0:.1f} s)")
        ok("restored from the encrypted off-site backup alone", r.returncode == 0 and "RESTORED vtodo from " in r.stdout and not R.left_behind(), (r.returncode, r.stdout, r.stderr, R.left_behind()))
        again = R.restore(script, target(dst), endpoint)
        ok("a second restore is refused and changes nothing", again.returncode == 1 and "already been loaded or opened" in again.stderr and dump_all(dst) == lost, (again.returncode, again.stderr))
    got = dump_all(dst)
    ok("every table has every row, including auth links and no kept answers", got == lost and len(got) == 45 and got["auth_account_links"] == lost["auth_account_links"] and got["request_receipts"] == [],
       [t for t in lost if got.get(t) != lost[t]][:5])
    got_seq = seqs(dst)
    ok("every id-table sequence is restored exactly, also ahead of MAX(id)", got_seq == lost_seq and got_seq.get("waitlist_waitlistentry") == "5" and got_seq.get("tasks_task") == "101", (got_seq, lost_seq))
    st, js, text = dst.call("GET", "_load/state", None, HB)
    ok("the restored app is open", st == 200 and js and js.get("loaded") is True and js.get("open") is True and js.get("ever_opened") is True, text)
    st, js, text = dst.call("POST", "api/v1/tasks/", {"title": "After restore"}, {"authorization": "Token tok1", "x-workspace-id": "14", "x-vtodo-now": str(NOW)})
    ok("a new task works and gets the next task id above the restored sequence", st == 201 and js and js.get("id") == 102, (st, text[:300]))
    st, js, text = dst.call("GET", "api/v1/me/", None, {"authorization": "Token tok1", "x-vtodo-now": str(NOW)})
    ok("the restored API token and account work", st == 200 and js and js.get("username") == "alice", (st, text[:300]))
    dst.stop(); workers.remove(dst)
finally:
    for w in workers:
        try: w.stop()
        except Exception: pass
    shutil.rmtree(work, ignore_errors=True)

if failed:
    print(f"\n{len(failed)} FAILED: {failed}"); sys.exit(1)
print("\nALL RESTORE CHECKS PASSED")
