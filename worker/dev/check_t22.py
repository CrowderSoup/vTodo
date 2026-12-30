#!/usr/bin/env python3
"""T22 comparison: landing, waitlist, /admin-panel/, invites, mail, rate limits.

Runs Django and the Worker on the same synthetic fixture (throwaway Postgres),
sends every request to both, and compares status, headers, HTML, sessions, emails
and every table. Mail goes to the loopback FakeResend server only.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import http.client
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.parse
import subprocess
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from pair_fixture import (  # noqa: E402
    Pair, FakeResend, FIXED, FIXED_SEC, FIXED_MS, ROOT, APP, VENV_PY, free_port, run, log,
    fetch,
)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(HERE))), "vSuite-blood", "common", "dev"))
from compare import norm_html  # noqa: E402
import check_actions as ca  # noqa: E402

TOKEN = "A" * 32
WRONG = "B" * 32
ROLES = [
    ("owner", "owner"),
    ("member", "member"),
    ("viewer", "viewer"),
    ("outsider", "outsider"),
    ("agent", "agent"),
    ("signed out", None),
]
HEADERS = [
    "content-type", "location", "allow", "www-authenticate", "x-frame-options",
    "x-content-type-options", "referrer-policy", "cross-origin-opener-policy",
    "strict-transport-security", "cache-control", "vary", "set-cookie",
]
def subprocess_run(cmd, *, cwd=None, env=None, input=None):
    return subprocess.run(cmd, cwd=cwd, env=env, input=input, capture_output=True, text=True, timeout=120)


FAILS = []
CHECKS = 0
ADDRESSES = set()


class Checker:
    def __init__(self, pair: Pair, resend: FakeResend):
        self.pair = pair
        self.resend = resend
        self.jars = {}
        self.session_checks = 0
        self.table_reports = []

    def jars_for(self, role, with_csrf=True, anon=False):
        if anon:
            key = f"anon:{id(self)}"
            if key not in self.jars:
                self.jars[key] = {"django": self.pair.cookiejar(None, "django"), "worker": self.pair.cookiejar(None, "worker")}
            js = self.jars[key]
            for j in js.values():
                if with_csrf and not j.get("csrftoken"):
                    j.set("csrftoken", TOKEN)
            return js
        if role not in self.jars:
            self.jars[role] = {"django": self.pair.cookiejar(role, "django"), "worker": self.pair.cookiejar(role, "worker")}
        js = self.jars[role]
        for j in js.values():
            if with_csrf and not j.get("csrftoken"):
                j.set("csrftoken", TOKEN)
        return js

    def post(self, side, role, path, data, *, csrf="valid", hx=False, extra_headers=None, anon=False, update_jar=True, cookie_jar=None):
        if csrf == "nocookie":
            jar = self.pair.cookiejar(role if not anon else None, side)
        else:
            js = self.jars_for(role, with_csrf=True, anon=anon)
            jar = cookie_jar if cookie_jar is not None else js[side]
        headers = {}
        if hx:
            headers["hx-request"] = "true"
        if extra_headers:
            headers.update(extra_headers)
        fields = dict(data or {})
        if csrf == "valid":
            if hx:
                headers["x-csrftoken"] = jar.get("csrftoken") or TOKEN
            else:
                fields["csrfmiddlewaretoken"] = jar.get("csrftoken") or TOKEN
        elif csrf == "wrong":
            val = WRONG
            if hx:
                headers["x-csrftoken"] = val
            else:
                fields["csrfmiddlewaretoken"] = val
        elif csrf == "short":
            val = "short"
            if hx:
                headers["x-csrftoken"] = val
            else:
                fields["csrfmiddlewaretoken"] = val
        elif csrf == "missing":
            pass
        if fields.pop("__multipart__", None):
            body, headers["content-type"] = ca.multipart_body(list(fields.items()))
        else:
            body = urllib.parse.urlencode(fields)
            headers["content-type"] = "application/x-www-form-urlencoded"
        port = self.pair.servers.django_port if side == "django" else self.pair.servers.worker_port
        resp = fetch(port, path, cookie=jar.header(), headers=headers, method="POST", body=body)
        if update_jar:
            jar.update(resp)
        resp["_jar"] = jar
        return resp

    def get(self, side, role, path, *, hx=False, extra_headers=None, anon=False, update_jar=True, cookie_jar=None, host=None):
        js = self.jars_for(role, with_csrf=False, anon=anon)
        jar = cookie_jar if cookie_jar is not None else js[side]
        headers = {}
        if hx:
            headers["hx-request"] = "true"
        if extra_headers:
            headers.update(extra_headers)
        port = self.pair.servers.django_port if side == "django" else self.pair.servers.worker_port
        resp = fetch(port, path, cookie=jar.header(), headers=headers, method="GET", host=host)
        if update_jar:
            jar.update(resp)
        resp["_jar"] = jar
        return resp

    # ---- response comparison ------------------------------------------------------------
    def norm_cookie(self, c):
        parts = [x.strip() for x in c.split(";")]
        if "=" in parts[0]:
            k, v = parts[0].split("=", 1)
            if k in ("sessionid", "csrftoken"):
                parts[0] = k + "=<token>"
        out = [parts[0]]
        for p in parts[1:]:
            lo = p.lower()
            if lo in ("httponly", "secure", "samesite=lax", "path=/"):
                out.append(lo)
            elif lo.startswith("max-age="):
                out.append(lo)
            elif lo.startswith("expires="):
                out.append("expires")
        return "; ".join(sorted(out[1:])) + " | " + out[0].split("=")[0]

    def mask_html(self, text):
        text = re.sub(r'(name="csrfmiddlewaretoken" value=")[^"]*(")', r"\1<CSRF>\2", text)
        text = re.sub(r'(data-csrf=")[^"]*(")', r"\1<CSRF>\2", text)
        return text

    def compare(self, label, od, wd, *, html=None, norm_body=None):
        global CHECKS
        CHECKS += 1
        probs = []
        ADDRESSES.add(label.split(" [")[0].split(" @")[0].split(" ")[0])
        if od["status"] != wd["status"]:
            probs.append(f"status django={od['status']} worker={wd['status']}")
        for name in HEADERS:
            def vals(r):
                out = [v for k, v in r["headers"] if k.lower() == name]
                if name == "set-cookie":
                    out = sorted(self.norm_cookie(x) for x in out)
                return out
            a, b = vals(od), vals(wd)
            if a != b:
                probs.append(f"header {name} django={a} worker={b}")
        if norm_body is not None:
            a, b = norm_body(od["body"]), norm_body(wd["body"])
        else:
            ctype = next((v for k, v in od["headers"] if k.lower() == "content-type"), "")
            if html is None:
                html = "text/html" in ctype
            if html:
                a = norm_html(self.mask_html(od["body"].decode("utf-8", "replace")))
                b = norm_html(self.mask_html(wd["body"].decode("utf-8", "replace")))
            else:
                a, b = od["body"], wd["body"]
        if a != b:
            if isinstance(a, str):
                aa, bb = a.split(), b.split()
                i = next((i for i, (x, y) in enumerate(zip(aa, bb)) if x != y), min(len(aa), len(bb)))
                probs.append(f"body differs piece {i}: django={aa[max(0,i-10):i+18]} worker={bb[max(0,i-10):i+18]}")
            else:
                i = next((i for i in range(min(len(a), len(b))) if a[i] != b[i]), min(len(a), len(b)))
                probs.append(f"body differs byte {i} len {len(a)}/{len(b)}: django={a[max(0,i-20):i+40]!r} worker={b[max(0,i-20):i+40]!r}")
        if probs:
            FAILS.append(f"{label}: " + "; ".join(probs[:5]))
            log(f"FAIL {label}")
            for p in probs[:5]:
                log("    " + p)
        else:
            log(f"ok   {label}")
        return probs

    def pair_get(self, addr, role, path, *, hx=False, extra_headers=None, anon=False, label=None):
        o = self.get("django", role, path, hx=hx, extra_headers=extra_headers, anon=anon)
        w = self.get("worker", role, path, hx=hx, extra_headers=extra_headers, anon=anon)
        lbl = label or f"{addr} [{role or 'signed out'}]{' @hx' if hx else ''}"
        self.compare(lbl, o, w)
        return o, w

    def pair_post(self, addr, role, path, data, *, csrf="valid", hx=False, extra_headers=None, anon=False, label=None):
        o = self.post("django", role, path, data, csrf=csrf, hx=hx, extra_headers=extra_headers, anon=anon)
        w = self.post("worker", role, path, data, csrf=csrf, hx=hx, extra_headers=extra_headers, anon=anon)
        lbl = label or f"{addr} [{role or 'signed out'}]{' @hx' if hx else ''} csrf={csrf}"
        self.compare(lbl, o, w)
        return o, w

    # ---- emails -------------------------------------------------------------------------
    def mail_pair(self, label, call_django, call_worker):
        start = len(self.resend.requests)
        o = call_django()
        d_mail = self.resend.requests[start:]
        mid = len(self.resend.requests)
        w = call_worker()
        w_mail = self.resend.requests[mid:]
        global CHECKS
        CHECKS += 1
        def norm_mail(msgs):
            out = []
            for m in msgs:
                mm = dict(m)
                for k in ("text", "subject"):
                    if isinstance(mm.get(k), str):
                        for port in (self.pair.servers.django_port, self.pair.servers.worker_port):
                            mm[k] = mm[k].replace(f"http://127.0.0.1:{port}", "<ORIGIN>")
                out.append(mm)
            return out
        dn, wn = norm_mail(d_mail), norm_mail(w_mail)
        if dn != wn:
            FAILS.append(f"mail {label}: django={d_mail} worker={w_mail}")
            log(f"FAIL mail {label}")
            log(f"    django={dn!r}")
            log(f"    worker={wn!r}")
        else:
            log(f"ok   mail {label} ({len(d_mail)} message(s))")
        return o, w, d_mail, w_mail

    # ---- sessions -----------------------------------------------------------------------
    def django_sessions(self):
        sql = "SELECT json_agg(json_build_object('key',session_key,'data',session_data,'expires',expire_date)) FROM django_session"
        r = run(["docker", "exec", self.pair.pg_name, "psql", "-U", "postgres", "-d", "vtodo", "-t", "-A", "-c", sql])
        if r.returncode:
            raise RuntimeError(r.stderr)
        rows = json.loads(r.stdout.strip() or "[]")
        return {row["key"]: row for row in rows}

    def worker_sessions(self):
        return worker_table(self.pair, "django_session")

    def norm_messages(self, v):
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except Exception:
                return v
        if not v:
            return []
        out = []
        for item in v:
            if isinstance(item, dict):
                out.append({"message": item.get("message", ""), "level": item.get("level", 20)})
            elif isinstance(item, list) and len(item) >= 4:
                out.append({"message": item[3], "level": item[2]})
            else:
                out.append(item)
        return out

    def decode_django_session_rows(self, raw):
        script = """
import json, sys, os
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "pages_settings")
import django
django.setup()
from django.contrib.sessions.backends.db import SessionStore
rows = json.load(sys.stdin)
out = {}
for k, v in rows.items():
    try:
        out[k] = SessionStore().decode(v)
    except Exception as e:
        out[k] = {"__error__": str(e)}
print(json.dumps(out))
"""
        r = subprocess_run([VENV_PY, "-c", script], cwd=APP, env=self.pair.db_env, input=json.dumps({k: v["data"] for k, v in raw.items()}))
        if r.returncode:
            raise RuntimeError(f"decode sessions failed: {r.stderr[-1000:]}")
        decoded = json.loads(r.stdout)
        return {k: {**raw[k], "data": decoded[k]} for k in raw}

    def check_sessions(self, label):
        global CHECKS
        CHECKS += 1
        d = self.decode_django_session_rows(self.django_sessions())
        wrows = self.worker_sessions()
        w = {r["session_key"]: r for r in wrows if len(str(r["session_key"])) == 64}
        probs = []
        for _rl, role in ROLES:
            if role is None:
                continue
            dk = self.pair.sessions[role]["django"]
            wk = hashlib.sha256(self.pair.sessions[role]["port"].encode()).hexdigest()
            if dk not in d:
                probs.append(f"{role}: django session missing")
                continue
            if wk not in w:
                probs.append(f"{role}: worker session missing")
                continue
            try:
                dj = d[dk]["data"]
                wj = json.loads(w[wk]["session_data"])
            except Exception as exc:
                probs.append(f"{role}: session json {exc}")
                continue
            dj = dict(dj)
            wj = dict(wj)
            if "_auth_user_id" in dj:
                dj["user_id"] = int(dj.pop("_auth_user_id"))
                dj.pop("_auth_user_backend", None)
                dj.pop("_auth_user_hash", None)
            dj["_messages"] = self.norm_messages(dj.get("_messages"))
            wj["_messages"] = self.norm_messages(wj.get("_messages"))
            if dj.get("_messages") == []: dj["_messages"] = None
            if wj.get("_messages") == []: wj["_messages"] = None
            if dj != wj:
                diff = sorted(set(dj) | set(wj))
                detail = {k: (dj.get(k), wj.get(k)) for k in diff if dj.get(k) != wj.get(k)}
                probs.append(f"{role}: data differs {detail}")
        # No extra sessions should exist.
        if len(d) != len([r for r in ROLES if r[1] is not None]) or len(w) != len([r for r in ROLES if r[1] is not None]):
            probs.append(f"session row count django={len(d)} worker={len(w)}")
        if probs:
            FAILS.append(f"sessions {label}: " + "; ".join(probs))
            log(f"FAIL sessions {label}")
            for p in probs:
                log("    " + p)
        else:
            log(f"ok   sessions {label} ({len(d)} rows)")
        self.session_checks += 1

    # ---- all tables ---------------------------------------------------------------------
    def compare_tables(self, label):
        global CHECKS
        CHECKS += 1
        dump_dir = self.pair.export_django()
        manifest = json.loads((dump_dir / "manifest.json").read_text())
        probs = []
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
            w_rows = worker_table(self.pair, name)
            if name == "request_receipts":
                # The Worker's own: kept answers for ten minutes. Django has no such rows.
                probs += [f"{name}: Django has {len(d_rows)} rows"] if d_rows else []
                checked += 1
                continue
            if name == "django_session":
                # Session rows are compared semantically in check_sessions; keys differ by design.
                checked += 1
                continue
            probs += compare_table_rows(name, cols, d_rows, w_rows)
            checked += 1
            rows_total += len(d_rows)
        self.table_reports.append((checked, rows_total))
        if probs:
            FAILS.append(f"tables {label}: " + "; ".join(probs[:12]))
            log(f"FAIL tables {label}")
            for p in probs[:40]:
                log("    " + p)
        else:
            log(f"ok   tables {label}: {checked} tables, {rows_total} rows")
        return checked, rows_total


def worker_table(pair, table):
    base = f"http://127.0.0.1:{pair.servers.worker_port}"
    token = "test-loader-secret"
    rows = []
    cols = None
    after = ""
    while True:
        status, data = worker_post(base, token, "/_load/dump", {"table": table, "after": after, "limit": 100000})
        if status != 200 or not data.get("ok"):
            raise RuntimeError(f"worker dump {table}: {status} {data}")
        if cols is None:
            cols = data.get("columns", [])
        for row in data.get("rows", []):
            rows.append(dict(zip(cols, row)))
        if data.get("done"):
            break
        nxt = str(data.get("next_after", ""))
        if not nxt or nxt == after:
            break
        after = nxt
    return rows


def worker_post(base, token, path, obj):
    u = urllib.parse.urlparse(base)
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=60)
    c.request("POST", path, body=json.dumps(obj), headers={"content-type": "application/json", "x-loader-token": token})
    r = c.getresponse()
    body = r.read()
    c.close()
    if len(body) > 2 and body[0] == 0x1F and body[1] == 0x8B:
        import zlib
        try:
            body = zlib.decompress(body, 16 + zlib.MAX_WBITS)
        except Exception:
            pass
    try:
        return r.status, json.loads(body)
    except Exception:
        return r.status, {"raw": body.decode("utf-8", "replace")}


def canon_ts(v):
    if isinstance(v, str) and len(v) >= 19 and v[4] == "-" and v[7] == "-" and v[10] in ("T", " "):
        s = v.replace("Z", "+00:00")
        try:
            dt = datetime.datetime.fromisoformat(s)
            if dt.tzinfo is not None:
                dt = dt.astimezone(datetime.timezone.utc)
            return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        except Exception:
            return v
    return v


def normalize_row(table, row):
    row = dict(row)
    for k in list(row):
        if isinstance(row[k], (str, int, float)) and (k.endswith("_at") or k in ("created", "updated", "expires", "joined_at", "last_login", "date_joined", "expire_date", "completed_at", "created_at")):
            row[k] = canon_ts(row[k])
    if table == "users_user":
        if str(row.get("password", "")).startswith("!"):
            row["password"] = "<unusable>"
        u = str(row.get("username", ""))
        if re.fullmatch(r"[0-9a-f]{16}", u):
            row["username"] = "<random>"
    elif table == "authtoken_token":
        row["key"] = "<token>"
    elif table == "api_devicetoken":
        row["key_hash"] = "<hash>"
    elif table == "tasks_taskfield":
        raw = row.get("options")
        if isinstance(raw, str):
            try:
                opts = json.loads(raw)
                row["options"] = [{k: v for k, v in o.items() if k != "id"} for o in opts]
            except Exception:
                pass
    for k in ("tags", "field_values", "field_reasons", "filter_config", "resource", "extra_data", "metadata"):
        v = row.get(k)
        if isinstance(v, str):
            try:
                row[k] = json.loads(v)
            except Exception:
                pass
    if table == "tasks_task" and isinstance(row.get("field_values"), dict):
        fv = {}
        for k, v in row["field_values"].items():
            # New select fields/options use random 8-hex ids per side; compare presence,
            # while the option labels are compared in activity new_value and field chips.
            fv[k] = "<optid>" if isinstance(v, str) and re.fullmatch(r"[0-9a-f]{8}", v) else v
        row["field_values"] = fv
    return row


def compare_table_rows(name, cols, d_rows, w_rows):
    probs = []
    pk = "id"
    if name == "authtoken_token":
        pk = "key"
    if name == "django_session":
        pk = "session_key"
    if pk not in cols:
        # Identify by full row.
        dmap = {}
        for r in d_rows:
            nr = normalize_row(name, dict(zip(cols, r)))
            dmap[json.dumps(nr, sort_keys=True)] = nr
        wmap = {}
        for r in w_rows:
            nr = normalize_row(name, r)
            wmap[json.dumps(nr, sort_keys=True)] = nr
        if set(dmap) != set(wmap):
            return [f"{name}: row sets differ ({len(dmap)} vs {len(wmap)})"]
        return []
    dmap = {}
    for r in d_rows:
        row = dict(zip(cols, r))
        if name == "authtoken_token":
            key = row.get("user_id")
        else:
            key = row.get(pk)
        norm = normalize_row(name, row)
        dmap[str(key)] = norm
    wmap = {}
    for r in w_rows:
        row = dict(r)
        if name == "authtoken_token":
            key = row.get("user_id")
        else:
            key = row.get(pk)
        wmap[str(key)] = normalize_row(name, row)
    for k in dmap:
        if k not in wmap:
            probs.append(f"{name} pk {k} missing in worker")
            continue
        a = {c: canon_ts(v) for c, v in dmap[k].items()}
        b = {c: canon_ts(v) for c, v in wmap[k].items()}
        if table_sort_json(a) != table_sort_json(b):
            diff = {c: (a.get(c), b.get(c)) for c in set(a) | set(b) if table_sort_json(a.get(c)) != table_sort_json(b.get(c))}
            probs.append(f"{name} {k} differs {diff}")
    for k in wmap:
        if k not in dmap:
            probs.append(f"{name} extra worker row {k}")
    return probs


def table_sort_json(v):
    if isinstance(v, (dict, list)):
        return json.dumps(v, sort_keys=True)
    return v


def main():
    global CHECKS
    resend = FakeResend()
    try:
        with Pair(resend_url=resend.url, resend_timeout_ms=1000) as pair:
            c = Checker(pair, resend)
            log(f"fixture: Django {pair.servers.django_port}, Worker {pair.servers.worker_port}, mail {resend.url}")

            # ---- GET addresses: six people, with and without HX -------------------------
            for addr, path in [
                ("/", "/"),
                ("/waitlist/", "/waitlist/"),
                ("/admin-panel/", "/admin-panel/"),
            ]:
                for _rl, role in ROLES:
                    c.pair_get(addr, role, path)
                    c.pair_get(addr, role, path, hx=True)
            c.check_sessions("after GETs")

            # ---- landing/waitlist POST: CSRF variants x roles x HX ------------------------
            for _rl, role in ROLES:
                for csrf in ("missing", "wrong", "short", "nocookie"):
                    c.pair_post("/waitlist/", role, "/waitlist/", {"email": "csrf@example.test"}, csrf=csrf)
                c.pair_post("/waitlist/", role, "/waitlist/", {"email": "csrf@example.test"}, csrf="valid", hx=True)
            c.check_sessions("after CSRF variants")

            # ---- waitlist validation, honeypot, variants, mail ---------------------------
            c.pair_post("/waitlist/", None, "/waitlist/", {"email": ""}, extra_headers={"x-forwarded-for": "10.0.0.11"})
            c.pair_post("/waitlist/", None, "/waitlist/", {"email": "nope"}, extra_headers={"x-forwarded-for": "10.0.0.12"})
            c.pair_post("/waitlist/", None, "/waitlist/", {"email": "a@b.com\nBcc: x@y.com"}, extra_headers={"x-forwarded-for": "10.0.0.13"})
            c.pair_post("/waitlist/", None, "/waitlist/", {"email": "ada@example.com", "company": "Spam Inc"}, extra_headers={"x-forwarded-for": "10.0.0.14"})

            # new address -> email and landing status page; mail body compared exactly.
            def d_new():
                return c.post("django", None, "/waitlist/", {"email": " Ada@Example.com "}, anon=True, extra_headers={"x-forwarded-for": "10.0.0.15"})
            def w_new():
                return c.post("worker", None, "/waitlist/", {"email": " Ada@Example.com "}, anon=True, extra_headers={"x-forwarded-for": "10.0.0.15"})
            od, wd, dm, wm = c.mail_pair("waitlist new", d_new, w_new)
            c.compare("/waitlist/ [signed out] csrf=valid new", od, wd)
            # extract confirm links (should be identical if signer compatible)
            def link_of(mails, base):
                text = mails[0]["text"]
                m = re.search(r"(/waitlist/confirm/[^\s]+)", text)
                return m.group(1) if m else None
            dl = link_of(dm, pair.servers.django_port)
            wl = link_of(wm, pair.servers.worker_port)
            ok_link = bool(dl and wl)
            global CHECKS
            CHECKS += 1
            if dl != wl:
                FAILS.append(f"waitlist confirm link differs: django={dl} worker={wl}")
                log(f"FAIL waitlist confirm link django={dl} worker={wl}")
            else:
                log("ok   waitlist confirm link tokens match")

            # existing account and already-on-list email variants
            def d_acct():
                return c.post("django", None, "/waitlist/", {"email": "member@example.test"}, anon=True, extra_headers={"x-forwarded-for": "10.0.0.16"})
            def w_acct():
                return c.post("worker", None, "/waitlist/", {"email": "member@example.test"}, anon=True, extra_headers={"x-forwarded-for": "10.0.0.16"})
            od, wd, dm, wm = c.mail_pair("waitlist existing account", d_acct, w_acct)
            c.compare("/waitlist/ [signed out] existing account", od, wd)

            def d_already():
                return c.post("django", None, "/waitlist/", {"email": "waiting@example.test"}, anon=True, extra_headers={"x-forwarded-for": "10.0.0.17"})
            def w_already():
                return c.post("worker", None, "/waitlist/", {"email": "waiting@example.test"}, anon=True, extra_headers={"x-forwarded-for": "10.0.0.17"})
            od, wd, dm, wm = c.mail_pair("waitlist already", d_already, w_already)
            c.compare("/waitlist/ [signed out] already on list", od, wd)

            # mail timeout: fake Resend delays past the 1s client timeout on both sides.
            resend.delay = 1.6
            def d_to():
                return c.post("django", None, "/waitlist/", {"email": "timeout@example.test"}, anon=True, extra_headers={"x-forwarded-for": "10.0.0.19"})
            def w_to():
                return c.post("worker", None, "/waitlist/", {"email": "timeout@example.test"}, anon=True, extra_headers={"x-forwarded-for": "10.0.0.19"})
            od, wd, dm, wm = c.mail_pair("waitlist mail timeout", d_to, w_to)
            resend.delay = 0.0
            c.compare("/waitlist/ [signed out] mail timeout", od, wd)
            c.check_sessions("after waitlist timeout")
            c.compare_tables("after waitlist timeout")

            # mail failure gives the same 400 and sends nothing new
            resend.fail = True
            def d_fail():
                return c.post("django", None, "/waitlist/", {"email": "fail@example.test"}, anon=True, extra_headers={"x-forwarded-for": "10.0.0.18"})
            def w_fail():
                return c.post("worker", None, "/waitlist/", {"email": "fail@example.test"}, anon=True, extra_headers={"x-forwarded-for": "10.0.0.18"})
            od, wd, dm, wm = c.mail_pair("waitlist mail failure", d_fail, w_fail)
            resend.fail = False
            c.compare("/waitlist/ [signed out] mail failure", od, wd)

            # confirm link: valid twice, tampered, expired, bad signature drink
            if dl and wl:
                for side, link, role in [("django", dl, None), ("worker", wl, None)]:
                    pass
                for n in range(2):
                    c.pair_get("/waitlist/confirm/<token>/", None, dl, anon=True)
                # slashless redirects like Django APPEND_SLASH
                c.pair_get("/waitlist/confirm/<token>/", None, dl[:-1], anon=True, label="/waitlist/confirm/<token> [signed out] slashless")
                # tamper same path
                bad = dl[:-2] + "xx/"
                c.pair_get("/waitlist/confirm/<token>/", None, bad, anon=True, label="/waitlist/confirm/<token>/ [signed out] tampered")
                # expired: signed for ada@example.com with timestamp 3 days ago using Django signer
                exp_code = run([VENV_PY, "-c", (
                    "import django,os;os.environ['DJANGO_SETTINGS_MODULE']='pages_settings';django.setup();"
                    "from django.core import signing;"
                    "print(signing.dumps('ada@example.com', salt='waitlist-confirm', timestamp=1700000000))"
                )], cwd=APP, env={**os.environ, **pair.db_env}).stdout.strip()
                c.pair_get("/waitlist/confirm/<token>/", None, "/waitlist/confirm/" + exp_code + "/", anon=True, label="/waitlist/confirm/<token>/ [signed out] expired")
                # signed for another salt
                wrong_salt = run([VENV_PY, "-c", (
                    "import django,os;os.environ['DJANGO_SETTINGS_MODULE']='pages_settings';django.setup();"
                    "from django.core import signing;"
                    "print(signing.dumps('ada@example.com', salt='other'))"
                )], cwd=APP, env={**os.environ, **pair.db_env}).stdout.strip()
                c.pair_get("/waitlist/confirm/<token>/", None, "/waitlist/confirm/" + wrong_salt + "/", anon=True, label="/waitlist/confirm/<token>/ [signed out] wrong salt")
            c.check_sessions("after waitlist")
            c.compare_tables("after waitlist")

            # ---- admin panel CSRF and method variants per role ---------------------------
            for _rl, role in ROLES:
                rkey = role
                anon = rkey is None
                for csrf in ("missing", "wrong", "short", "nocookie"):
                    c.pair_post("/admin-panel/signup-mode/", role, "/admin-panel/signup-mode/", {"signup_mode": "open"}, csrf=csrf, anon=anon)
                    c.pair_post("/admin-panel/signup-mode/", role, "/admin-panel/signup-mode/", {"signup_mode": "open", "__multipart__": "1"}, csrf=csrf, anon=anon, label=f"/admin-panel/signup-mode/ [{role or 'signed out'}] multipart csrf={csrf}")
                    c.pair_post("/admin-panel/invites/", role, "/admin-panel/invites/", {"email": "x@example.test"}, csrf=csrf, anon=anon)
                c.pair_post("/admin-panel/signup-mode/", role, "/admin-panel/signup-mode/", {"signup_mode": "open"}, csrf="valid", hx=True, anon=anon)
                c.pair_post("/admin-panel/invites/", role, "/admin-panel/invites/", {"email": "x@example.test"}, csrf="valid", hx=True, anon=anon)
                c.pair_get("/admin-panel/", role if not anon else None, "/admin-panel/signup-mode/", label="/admin-panel/signup-mode/ [" + (role or "signed out") + "] GET")
            c.check_sessions("after admin CSRF variants")
            c.compare_tables("after admin CSRF variants")

            # ---- admin signup-mode valid as owner + non-admin ---------------------------
            c.pair_post("/admin-panel/signup-mode/", "owner", "/admin-panel/signup-mode/", {"signup_mode": "open"}, label="/admin-panel/signup-mode/ [owner] valid open")
            c.check_sessions("after signup-mode open")
            c.compare_tables("after signup-mode open")
            for mode in ("private", "invite_only", "bogus", ""):
                c.pair_post("/admin-panel/signup-mode/", "owner", "/admin-panel/signup-mode/", {"signup_mode": mode}, label=f"/admin-panel/signup-mode/ [owner] {mode or 'empty'}")
            c.check_sessions("after signup-mode invalid")
            c.compare_tables("after signup-mode invalid")
            # GET admin panel now invite_only in UI
            for _rl, role in ROLES:
                c.pair_get("/admin-panel/", role, "/admin-panel/")

            # ---- admin invite validation / mail / rollback / rate limit -----------------
            c.pair_post("/admin-panel/invites/", "owner", "/admin-panel/invites/", {"email": ""}, label="/admin-panel/invites/ [owner] empty")
            resend.delay = 1.6
            def d_inv_to():
                return c.post("django", "owner", "/admin-panel/invites/", {"email": "invitetimeout@example.test"})
            def w_inv_to():
                return c.post("worker", "owner", "/admin-panel/invites/", {"email": "invitetimeout@example.test"})
            od, wd, dm, wm = c.mail_pair("invite timeout", d_inv_to, w_inv_to)
            resend.delay = 0.0
            c.compare("/admin-panel/invites/ [owner] mail timeout rollback", od, wd)
            c.check_sessions("after invite timeout rollback")
            c.compare_tables("after invite timeout rollback")
            resend.fail = True
            def d_inv_fail():
                return c.post("django", "owner", "/admin-panel/invites/", {"email": "invitefail@example.test"})
            def w_inv_fail():
                return c.post("worker", "owner", "/admin-panel/invites/", {"email": "invitefail@example.test"})
            od, wd, dm, wm = c.mail_pair("invite failure", d_inv_fail, w_inv_fail)
            resend.fail = False
            c.compare("/admin-panel/invites/ [owner] mail failure", od, wd)
            c.check_sessions("after invite failure")
            c.compare_tables("after invite failure")

            def d_inv_ok():
                return c.post("django", "owner", "/admin-panel/invites/", {"email": "newperson@example.test"})
            def w_inv_ok():
                return c.post("worker", "owner", "/admin-panel/invites/", {"email": "newperson@example.test"})
            od, wd, dm, wm = c.mail_pair("invite success", d_inv_ok, w_inv_ok)
            c.compare("/admin-panel/invites/ [owner] success", od, wd)
            c.check_sessions("after invite success")
            c.compare_tables("after invite success")
            c.pair_get("/admin-panel/", "owner", "/admin-panel/")

            # rate limit 5/hour per email: invite same email 5 more times (first was 1)
            for i in range(5):
                def d_i():
                    return c.post("django", "owner", "/admin-panel/invites/", {"email": "rate@example.test"})
                def w_i():
                    return c.post("worker", "owner", "/admin-panel/invites/", {"email": "rate@example.test"})
                od, wd, dm, wm = c.mail_pair(f"invite rate {i}", d_i, w_i)
                c.compare(f"/admin-panel/invites/ [owner] rate {i}", od, wd)
            # 6th for rate@example.test should be limited (count 5 sent)
            def d_rate6():
                return c.post("django", "owner", "/admin-panel/invites/", {"email": "rate@example.test"})
            def w_rate6():
                return c.post("worker", "owner", "/admin-panel/invites/", {"email": "rate@example.test"})
            start = len(resend.requests)
            od = d_rate6(); wd = w_rate6()
            CHECKS += 1
            if resend.requests[start:] != []:
                FAILS.append(f"invite rate limit sent mail: {resend.requests[start:]}")
                log("FAIL invite rate limit still sent mail")
            else:
                log("ok   invite rate limit sends no mail")
            c.compare("/admin-panel/invites/ [owner] rate limited", od, wd)
            c.check_sessions("after invite rate")
            c.compare_tables("after invite rate")

            # waitlist IP/email limits
            for i in range(3):
                def d_ip():
                    return c.post("django", None, "/waitlist/", {"email": "limited@example.test"}, anon=True, extra_headers={"x-forwarded-for": "10.9.9.9"})
                def w_ip():
                    return c.post("worker", None, "/waitlist/", {"email": "limited@example.test"}, anon=True, extra_headers={"x-forwarded-for": "10.9.9.9"})
                od, wd, dm, wm = c.mail_pair(f"waitlist email rate {i}", d_ip, w_ip)
                c.compare(f"/waitlist/ [signed out] email rate {i}", od, wd)
            def d_ip4():
                return c.post("django", None, "/waitlist/", {"email": "limited@example.test"}, anon=True, extra_headers={"x-forwarded-for": "10.9.9.9"})
            def w_ip4():
                return c.post("worker", None, "/waitlist/", {"email": "limited@example.test"}, anon=True, extra_headers={"x-forwarded-for": "10.9.9.9"})
            od, wd, dm, wm = c.mail_pair("waitlist email rate limited", d_ip4, w_ip4)
            c.compare("/waitlist/ [signed out] email rate limited", od, wd)
            c.check_sessions("after waitlist rate")
            c.compare_tables("after waitlist rate")

            # ---- old signed link at old host redirects and confirms ----------------------
            if wl:
                old_host = "vtodo.old.localhost"
                o = fetch(pair.servers.worker_port, wl, host=old_host)
                w = fetch(pair.servers.worker_port, wl)
                CHECKS += 1
                oloc = next((v for k, v in o["headers"] if k.lower() == "location"), "")
                if o["status"] not in (302, 307) or not str(oloc).endswith(wl):
                    FAILS.append(f"old host waitlist confirm redirect: {o['status']} {o['headers']}")
                    log(f"FAIL old host waitlist confirm redirect status={o['status']}")
                else:
                    log("ok   old host waitlist confirm redirects to new host with token")
                CHECKS += 1
                if w["status"] != 200:
                    FAILS.append(f"new host waitlist confirm status {w['status']}")
                    log(f"FAIL new host waitlist confirm status {w['status']}")

            log("")
            log(f"addresses/actions exercised: {len(ADDRESSES)} groups; responses compared: {CHECKS - c.session_checks - len(c.table_reports)}; session checks: {c.session_checks}; table checks: {c.table_reports}")
            if FAILS:
                log(f"FAIL ({len(FAILS)} problems)")
                for f in FAILS[:120]:
                    log("  - " + f)
                return 1
            log("ALL T22 CHECKS PASSED")
            return 0
    finally:
        resend.stop()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        import traceback
        traceback.print_exc()
        raise SystemExit(1)
