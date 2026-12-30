#!/usr/bin/env python3
"""vTodo's Antigen mapping tool: review by email, refusals for unmatched/double/
doubtful maps, a deliberate yes, and running it twice."""
import gzip, json, os, shutil, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKER = HERE.parent
TMP = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else tempfile.gettempdir()
TOKEN = "test-loader-secret"
failed = []


def ok(name, cond, more=""):
    if cond:
        print("PASS", name, flush=True)
    else:
        failed.append(name)
        print("FAIL", name, str(more)[:1800], flush=True)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def http(base, method, path, body=None, headers=None):
    h = {"user-agent": "vtodo-mapping-proof/1", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body, separators=(",", ":")).encode()
        h["content-type"] = "application/json"
    req = urllib.request.Request(base + "/" + path.lstrip("/"), data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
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


work = Path(tempfile.mkdtemp(prefix="vtodo-mapping-", dir=TMP))
proc = None
try:
    state = str(work / "state"); port = free_port(); base = f"http://127.0.0.1:{port}"
    log = open(work / "worker.log", "w")
    proc = subprocess.Popen(["node", str(HERE / "restore_worker.mjs"), state, str(port)], cwd=str(WORKER), stdout=log, stderr=subprocess.STDOUT)
    for _ in range(400):
        if proc.poll() is not None:
            raise RuntimeError("worker exited: " + (work / "worker.log").read_text()[-1000:])
        try:
            if http(base, "GET", "up/")[0] == 200:
                break
        except Exception:
            pass
        time.sleep(0.05)
    else:
        raise RuntimeError("worker didn't start")
    H = {"x-loader-token": TOKEN, "x-vtodo-now": "1800000000"}
    st, js, text = http(base, "POST", "_load/open", {"test_open": True}, H)
    assert st == 200 and js and js.get("ok") is True, text
    statements = [
        "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',NULL,0,'alice','Alice','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
        "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (2,'!',NULL,0,'bob','Bob','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
        "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (3,'!',NULL,0,'carol','Carol','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
        "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (4,'!',NULL,0,'dave','Dave','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
        "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (5,'!',NULL,0,'helper','Helper','',1,0,'2026-01-01T00:00:00Z','UTC','agent',1)",
        "INSERT OR REPLACE INTO emailauth_emailidentity (id,email,verified,created_at,user_id) VALUES (1,'alice@example.com',1,'2026-01-01T00:00:00Z',1)",
        "INSERT OR REPLACE INTO emailauth_emailidentity (id,email,verified,created_at,user_id) VALUES (2,'bob@example.com',1,'2026-01-01T00:00:00Z',2)",
        "INSERT OR REPLACE INTO emailauth_emailidentity (id,email,verified,created_at,user_id) VALUES (3,'carol@example.com',1,'2026-01-01T00:00:00Z',3)",
    ]
    st, js, text = http(base, "POST", "_load/test/migration", {"migrations": json.dumps([{"version": 99750, "name": "mapping_seed", "statements": statements}])}, H)
    assert st == 200 and js and js.get("ok") is True, text
    token_file = work / "token"; token_file.write_text(TOKEN + "\n"); os.chmod(token_file, 0o600)
    script = str(WORKER / "move" / "mapping.py")

    def write_map(name, accounts, issuer="https://id.test"):
        p = work / name
        p.write_text(json.dumps({"issuer": issuer, "accounts": accounts}))
        return p

    def run(mapping, *extra, stdin=""):
        r = subprocess.run([sys.executable, script, "--url", base, "--token-file", str(token_file), "--mapping", str(mapping), *extra],
                           input=stdin, capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def links():
        st, js, text = http(base, "POST", "_load/dump", {"table": "auth_account_links", "after": "", "limit": 100}, H)
        assert st == 200 and js and js.get("ok") is True, text
        return sorted((r[2], r[3], r[1]) for r in js["rows"])

    good = [
        {"account_id": 100, "email": "Alice@Example.com", "sub": "sub-alice"},
        {"account_id": 101, "email": "bob@example.com", "sub": "sub-bob"},
        {"account_id": 102, "email": "carol@example.com", "sub": "sub-carol"},
        {"account_id": 103, "username": "dave", "unlinked": True},
    ]
    # unmatched: one human account has no mapping entry
    m_missing = write_map("missing.json", [e for e in good if e.get("email") != "carol@example.com"])
    rc, out = run(m_missing, "--yes")
    ok("unmatched vTodo account stops before applying", rc == 1 and "unmatched" in out and "carol" in out and not links(), (rc, out))

    # unmatched: an entry matches nobody
    m_unknown = write_map("unknown.json", good + [{"email": "nobody@example.com", "sub": "sub-nobody"}])
    rc, out = run(m_unknown, "--yes")
    ok("mapping entry matching nobody stops", rc == 1 and "unmatched" in out and "nobody@example.com" in out and not links(), (rc, out))

    # another app's account_id is never vTodo's account id
    m_foreign_id = write_map("foreign_id.json", [{"account_id": 1, "sub": "sub-alice"}] + [e for e in good if e.get("email") != "Alice@Example.com"])
    rc, out = run(m_foreign_id, "--yes")
    ok("account_id from another app's file is refused, not used as a vTodo account id",
       rc == 1 and "unmatched" in out and "vtodo_account_id" in out and not links(), (rc, out))

    # vTodo's own number works only under its own name
    m_own_id = write_map("own_id.json", [{"vtodo_account_id": 1, "sub": "sub-alice"}] + [e for e in good if e.get("email") != "Alice@Example.com"])
    rc, out = run(m_own_id, stdin="no\n")
    ok("vtodo_account_id matches vTodo account 1, after showing it and awaiting yes",
       rc == 1 and "matched by vtodo_account_id" in out and "sub-alice" in out and "not applied" in out and not links(), (rc, out))
    m_own_conflict = write_map("own_conflict.json", [{"vtodo_account_id": 2, "email": "Alice@Example.com", "sub": "sub-alice"}] + [e for e in good if e.get("email") != "Alice@Example.com"])
    rc, out = run(m_own_conflict, "--yes")
    ok("vtodo_account_id disagreeing with the email match is refused as doubtful",
       rc == 1 and "doubtful" in out and not links(), (rc, out))

    # double: one Antigen sub for two accounts
    m_double = write_map("double.json", [dict(e, sub="sub-alice") if e.get("email") == "bob@example.com" else e for e in good])
    rc, out = run(m_double, "--yes")
    ok("double Antigen sub stops", rc == 1 and "double" in out and not links(), (rc, out))

    # deliberate yes: no --yes and empty input or "no" applies nothing
    rc, out = run(write_map("good.json", good))
    ok("shows who matches whom by email but waits for yes", rc == 1 and "matched by email" in out and "alice@example.com" in out and "not applied" in out and not links(), (rc, out))
    rc, out = run(work / "good.json", stdin="no\n")
    ok("an answer other than yes applies nothing", rc == 1 and "not applied" in out and not links(), (rc, out))

    # apply exactly once, then again (may be run twice)
    rc, out = run(work / "good.json", stdin="yes\n")
    ok("typing yes applies the links", rc == 0 and "applied 3 link(s)" in out and links() == [("sub-alice", 1, "https://id.test"), ("sub-bob", 2, "https://id.test"), ("sub-carol", 3, "https://id.test")], (rc, out, links()))
    rc, out = run(work / "good.json", "--yes")
    ok("running it twice applies nothing new", rc == 0 and "applied 0 link(s)" in out and len(links()) == 3, (rc, out, links()))

    # doubtful: the same account already linked to another sub
    m_changed = write_map("changed.json", [dict(e, sub="sub-alice2") if str(e.get("email", "")).lower() == "alice@example.com" else e for e in good])
    rc, out = run(m_changed, "--yes")
    ok("existing link to another sub stops as doubtful", rc == 1 and "doubtful" in out and links() == [("sub-alice", 1, "https://id.test"), ("sub-bob", 2, "https://id.test"), ("sub-carol", 3, "https://id.test")], (rc, out))
    proc.terminate(); proc.wait(10); proc = None
finally:
    if proc:
        try: proc.terminate(); proc.wait(10)
        except Exception: proc.kill()
    shutil.rmtree(work, ignore_errors=True)

if failed:
    print(f"\n{len(failed)} FAILED: {failed}"); sys.exit(1)
print("\nALL MAPPING CHECKS PASSED")
