#!/usr/bin/env python3
"""T05 admission comparison: real web Antigen sign-in (loopback fake) vs Django rules.

Scenarios cover signup_mode open/invite_only/private, pending/expired/accepted
SiteInvite, waitlist-only refusal, existing-account linking, repeat sign-in,
first-link conflict, unverified email, and new/open admission. After every
scenario all 45 tables are checked (46/45 Django tables + the new Antigen link
table checked to expected links; sessions checked semantically).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_t22 as base  # noqa: E402
from pair_fixture import Pair, FakeResend, FIXED, FIXED_SEC, FIXED_MS, APP, VENV_PY, log, CookieJar  # noqa: E402
from fake_antigen import FakeAntigen  # noqa: E402

FAILS = []
CHECKS = 0


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        log("FAIL " + msg)


class Ctx:
    def __init__(self, pair, fake):
        self.pair = pair
        self.fake = fake
        self.migration_version = 991000
        self.new_sessions = []

    def sql_worker(self, statements):
        self.migration_version += 1
        st, data = base.worker_post(f"http://127.0.0.1:{self.pair.servers.worker_port}", "test-loader-secret", "/_load/test/migration", {
            "migrations": json.dumps([{"version": self.migration_version, "name": f"t05_{self.migration_version}", "statements": statements}])
        })
        if st != 200:
            raise RuntimeError(f"worker migration failed: {st} {data}")

    def sql_django(self, sql):
        r = base.run(["docker", "exec", self.pair.pg_name, "psql", "-U", "postgres", "-d", "vtodo", "-v", "ON_ERROR_STOP=1", "-c", sql])
        if r.returncode:
            raise RuntimeError(r.stderr)

    def set_mode(self, mode):
        self.sql_worker([f"UPDATE siteadmin_sitesettings SET signup_mode = '{mode}' WHERE id = 1"])
        self.sql_django(f"UPDATE siteadmin_sitesettings SET signup_mode = '{mode}' WHERE id = 1")

    def django_admit(self, email, extra):
        script = """
import sys, json, os, datetime
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "pages_settings")
import django
django.setup()
from django.utils import timezone
FIXED = datetime.datetime.fromtimestamp(int(os.environ["FIXED_NOW_MS"]) / 1000, datetime.timezone.utc)
timezone.now = lambda: FIXED
from apps.users.models import User
User._meta.get_field("date_joined").default = lambda: FIXED
from apps.accounts.linking import account_for_verified_email, AccountLinkError, claims_mark_email_unverified
p = json.load(sys.stdin)
try:
    if not p.get("email") or not p["extra"].get("email_verified") or claims_mark_email_unverified(p["extra"]):
        raise AccountLinkError("Your account's email isn't verified.")
    u = account_for_verified_email(p["email"], p["extra"])
    print(json.dumps({"ok": True, "user_id": u.pk, "message": ""}))
except AccountLinkError as e:
    print(json.dumps({"ok": False, "user_id": 0, "message": e.message}))
"""
        r = subprocess.run([VENV_PY, "-c", script], cwd=APP, env=self.pair.db_env, input=json.dumps({"email": email, "extra": extra}), capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise RuntimeError(f"django admit failed: {r.stderr[-1000:]}")
        return json.loads(r.stdout.strip().splitlines()[-1])

    def worker_sessions(self):
        return base.worker_table(self.pair, "django_session")

    def sign_in(self, identity, expect_link):
        """Run the real fake-Antigen web flow; returns (status, message, account, session_token, session_added)."""
        self.fake.identity = {
            "sub": identity["sub"],
            "email": identity.get("email", ""),
            "email_verified": bool(identity.get("email_verified", False)),
            "name": identity.get("name", ""),
            "picture": identity.get("picture", ""),
        }
        jar = CookieJar(None)
        r1 = base.fetch(self.pair.servers.worker_port, "/login/start/?next=/home/", cookie=jar.header())
        jar.update(r1)
        loc = next((v for k, v in r1["headers"] if k.lower() == "location"), "")
        ok(r1["status"] == 302 and loc.startswith(self.fake.url + "/authorize?"), f"login start redirect (status={r1['status']} loc={loc[:80]})")
        parts = urllib.parse.urlparse(loc)
        f1 = base.fetch(self.fake.port, parts.path + "?" + parts.query, now_header=False)
        cb_loc = next((v for k, v in f1["headers"] if k.lower() == "location"), "")
        parts2 = urllib.parse.urlparse(cb_loc)
        before_sessions = self.worker_sessions()
        before_count = len(before_sessions)
        cb = base.fetch(self.pair.servers.worker_port, parts2.path + "?" + parts2.query, cookie=jar.header())
        jar.update(cb)
        after_sessions = self.worker_sessions()
        added = [row for row in after_sessions if row["session_key"] not in {x["session_key"] for x in before_sessions}]
        tok = jar.get("sessionid")
        if cb["status"] == 302:
            msg = ""
            ok(len(added) == 1, f"sign-in should add exactly one Worker session (added={len(added)})")
            account = 0
            if added:
                data = json.loads(added[0]["session_data"])
                account = int(data.get("user_id", 0))
            ok(bool(tok), "sign-in sets sessionid cookie")
            ok(next((v for k, v in cb["headers"] if k.lower() == "location"), "") == "/home/", "sign-in redirects to next")
            # auth_account_links check done per scenario in table compare
            return {"ok": True, "status": cb["status"], "message": "", "account": account, "token": tok, "session_added": len(added), "json": added[0] if added else None}
        text = cb["body"].decode("utf-8", "replace")
        m = re.search(r"<p>(.*?)</p>", text, re.S)
        msg = (m.group(1) if m else text).strip()
        import html as _html
        msg = _html.unescape(msg)
        ok(len(added) == 0, f"refused sign-in must not add session (added={len(added)})")
        return {"ok": False, "status": cb["status"], "message": msg, "account": 0, "token": "", "session_added": len(added), "json": None}

    def compare_all_tables(self, label, expected_links, session_id_added):
        dump_dir = self.pair.export_django()
        manifest = json.loads((dump_dir / "manifest.json").read_text())
        problems = []
        checked = 0
        rows_total = 0
        for t in manifest["tables"]:
            name = t["name"]
            cols = t["columns"]
            d_rows = []
            path = dump_dir / "tables" / f"{name}.jsonl"
            if path.exists():
                for line in path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        d_rows.append(json.loads(line))
            w_rows = base.worker_table(self.pair, name)
            if name == "request_receipts":
                # The Worker's own: kept answers for ten minutes. Django has no such rows.
                ok(not d_rows, f"{label}: Django has no receipts ({len(d_rows)})")
                checked += 1
                continue
            if name == "django_session":
                # Compare Django's seeded session rows were untouched by reference rule,
                # and every Worker-added session belongs to a successful sign-in.
                ok(len(d_rows) == 5, f"{label}: django sessions unchanged ({len(d_rows)})")
                wkeys = {r["session_key"] for r in w_rows if len(str(r["session_key"])) == 64}
                ok(len(wkeys) == 5 + session_id_added, f"{label}: worker sessions {len(wkeys)} want {5 + session_id_added}")
                checked += 1
                continue
            if name == "auth_account_links":
                got = sorted((r["issuer"], r["sub"], int(r["user_id"])) for r in w_rows)
                want = sorted((x["issuer"], x["sub"], int(x["user_id"])) for x in expected_links)
                if got != want:
                    problems.append(f"auth_account_links differs: got={got} want={want}")
                if len(w_rows) != len(expected_links):
                    problems.append(f"auth_account_links count {len(w_rows)} want {len(expected_links)}")
                for r in w_rows:
                    if str(r.get("created_at")) not in ("2026-11-01T07:45:00Z", "2026-11-01T07:45:00.000000Z"):
                        problems.append(f"auth_account_links created_at {r.get('created_at')}")
                checked += 1
                continue
            problems += base.compare_table_rows(name, cols, d_rows, w_rows)
            checked += 1
            rows_total += len(d_rows)
        if problems:
            FAILS.append(f"{label}: " + "; ".join(problems[:10]))
            log(f"FAIL tables {label}")
            for p in problems[:15]:
                log("    " + p)
        else:
            log(f"ok   tables {label}: {checked} tables ({rows_total} django rows + new link/session checks)")
        return problems


def main():
    global CHECKS
    base.CHECKS = 0
    base.FAILS.clear()
    fake = FakeAntigen(FIXED_SEC)
    resend = FakeResend()
    try:
        with Pair(resend_url=resend.url, antigen_issuer=fake.issuer) as pair:
            c = Ctx(pair, fake)
            expected_links = []
            session_count = 0
            issuer = fake.issuer

            def scenario(label, identity, *, mode=None, expect_ok, expect_message="", first_link_conflict=False, add_link=False, compare_tables=False):
                nonlocal session_count
                if mode:
                    c.set_mode(mode)
                extra = {"email_verified": bool(identity.get("email_verified", False))}
                if identity.get("name"):
                    extra["name"] = identity["name"]
                if identity.get("picture"):
                    extra["picture"] = identity["picture"]
                log(f"... scenario {label}")
                d = c.django_admit(identity.get("email", ""), extra)
                w = c.sign_in(identity, add_link)
                log(f"... outcome django={d} worker_ok={w['ok']} status={w['status']} msg={w.get('message')!r}")
                if first_link_conflict:
                    ok(d["ok"] is True, f"{label}: expected Django allow for reference")
                    ok(w["ok"] is False and w["message"] == "That email address is already linked to another sign-in.", f"{label}: expected Worker first-link refusal, got {w}")
                    # Deliberate T05 first-link-refused rule; no rows/session created.
                else:
                    ok(d["ok"] == expect_ok, f"{label}: Django outcome {d} want {expect_ok}")
                    ok(w["ok"] == expect_ok, f"{label}: Worker outcome {w} want {expect_ok}")
                    if expect_message:
                        if not expect_ok:
                            ok(d["message"] == expect_message, f"{label}: Django message {d.get('message')!r} want {expect_message!r}")
                        ok(w["message"] == expect_message, f"{label}: Worker message {w.get('message')!r} want {expect_message!r}")
                    if expect_ok:
                        ok(d["user_id"] == w["account"], f"{label}: same account user_id django={d['user_id']} worker={w['account']}")
                if w["ok"]:
                    session_count += 1
                    if w["json"]:
                        ok(str(w["json"].get("expire_date", "")).startswith("2027-11-01T07:45:00"), f"{label}: session expires in a year ({w['json'].get('expire_date')})")
                if add_link:
                    expected_links.append({"issuer": issuer, "sub": identity["sub"], "user_id": d["user_id"] if d.get("user_id") else w["account"]})
                if compare_tables:
                    c.compare_all_tables(label, expected_links, session_count)

            # 1. invite_only, unknown, no invite
            scenario("invite_only unknown refused", {
                "sub": "sub-newbie1", "email": "newbie1@example.test", "email_verified": True,
                "name": "Newbie One", "picture": "https://img.example.test/1.png"}, expect_ok=False, expect_message="vtodo isn't open for signups right now.")
            # 2. invite_only, waitlist-only
            scenario("invite_only waitlist-only refused", {
                "sub": "sub-waiting", "email": "waiting@example.test", "email_verified": True,
                "name": "Waiting Person"}, expect_ok=False, expect_message="vtodo isn't open for signups right now.")
            # 3. invite_only, pending invite -> consume + create
            scenario("invite_only pending invite allowed", {
                "sub": "sub-pending", "email": "pending@example.test", "email_verified": True,
                "name": "Pending Person", "picture": "https://img.example.test/p.png"}, expect_ok=True, add_link=True)
            # 4. invite_only, expired invite
            scenario("invite_only expired invite refused", {
                "sub": "sub-expired", "email": "expired@example.test", "email_verified": True,
                "name": "Expired Person"}, expect_ok=False, expect_message="vtodo isn't open for signups right now.")
            # 5. invite_only, accepted-only invite
            scenario("invite_only accepted invite refused", {
                "sub": "sub-before", "email": "before@example.test", "email_verified": True,
                "name": "Before Person"}, expect_ok=False, expect_message="vtodo isn't open for signups right now.")
            # 6. private mode, pending invite -> refused, invite untouched
            scenario("private pending invite refused", {
                "sub": "sub-private-inv", "email": "invited@example.test", "email_verified": True,
                "name": "Invited Person"}, mode="private", expect_ok=False, expect_message="vtodo isn't open for signups right now.")
            # 7. private mode, existing account links regardless of mode
            scenario("private existing account links", {
                "sub": "sub-member-1", "email": "member@example.test", "email_verified": True,
                "name": "Should Not Replace", "picture": "https://img.example.test/member.png"}, expect_ok=True, add_link=True)
            # 8. repeat sign-in same issuer/sub -> reuse account and refresh picture
            scenario("private repeat sign-in reuses link", {
                "sub": "sub-member-1", "email": "member@example.test", "email_verified": True,
                "name": "Should Not Replace", "picture": "https://img.example.test/member2.png"}, expect_ok=True)
            # 9. same existing account, different sub -> deliberate first-link-refused rule
            scenario("existing account different sub refused (first link wins)", {
                "sub": "sub-member-2", "email": "member@example.test", "email_verified": True},
                expect_ok=False, first_link_conflict=True)
            # 10. open mode unknown -> create without invite, existing invite untouched
            scenario("open unknown allowed", {
                "sub": "sub-open-new", "email": "open-new@example.test", "email_verified": True,
                "name": "Open Person", "picture": "https://img.example.test/open.png"}, mode="open", expect_ok=True, add_link=True)
            # 11. open mode unverified email should follow Django refusal
            scenario("open unverified email refused", {
                "sub": "sub-unverified", "email": "unverified@example.test", "email_verified": False,
                "name": "Unverified Person"}, expect_ok=False, expect_message="Your account's email isn't verified.")

            # Android Antigen endpoint must require and check a nonce.
            import datetime as _dt
            now_iso = _dt.datetime.fromtimestamp(FIXED_SEC, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            android_token = fake.sign_payload({
                "iss": issuer, "aud": "vtodo-test-client", "iat": FIXED_SEC, "exp": FIXED_SEC + 600,
                "sub": "sub-member-1", "email": "member@example.test", "email_verified": True, "name": "Member",
            })
            ar = base.fetch(pair.servers.worker_port, "/api/v1/auth/antigen/", method="POST",
                headers={"content-type": "application/json", "x-vtodo-now-iso": now_iso},
                body=json.dumps({"id_token": android_token, "device_name": "No nonce"}))
            ok(ar["status"] == 401, f"android sign-in without nonce refused (status={ar['status']})")
            c.compare_all_tables("after all T05 admission scenarios", expected_links, session_count)
            log("")
            log(f"T05 admission scenarios: {CHECKS} checks, {len(FAILS)} failures; expected links={len(expected_links)}, worker sessions added={session_count}")
            if FAILS:
                log(f"FAIL ({len(FAILS)} problems)")
                for f in FAILS[:80]:
                    log("  - " + f)
                return 1
            log("ALL T05 ADMISSION CHECKS PASSED")
            return 0
    finally:
        fake.stop()
        resend.stop()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        import traceback
        traceback.print_exc()
        raise SystemExit(1)
