#!/usr/bin/env python3
"""Compare the Project, Workspace, member and task attachment addresses with Django.

The same request goes to Django (throwaway PostgreSQL container) and to the local
Worker, each from the same starting rows. Compared after every request: status,
headers, HTML/JSON/bytes, the sessions, every table, and what each side asked of
its own fake vUpload. Uses check_pages.py and check_actions.py for the plumbing.

  python3 worker/dev/check_projects.py [--no-build] [--keep] [--only TEXT]... [--extra] [--count]

Only starts and stops its own container (exact name) and servers.
"""
from __future__ import annotations

import concurrent.futures
import copy
import http.server
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.parse
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_actions as ca  # noqa: E402
import check_pages as cp  # noqa: E402

HERE, ROOT, APP = ca.HERE, ca.ROOT, ca.APP
WORK = Path(f"{os.environ.get('VTODO_TMP', '/tmp/opencode')}/vtodo-projects-check-{os.getpid()}")
LOADER = {"x-loader-token": "test-loader-secret"}
VUP_KEY = "dev-vupload-key"
MIN_GB = 4.0
log = cp.log


# ── fake vUpload, one per side ───────────────────────────────────────────────

UP_OK = "aaaaaaaa-0000-4000-8000-000000000001"  # uploaded, workspace 14
UP_EMPTY = "aaaaaaaa-0000-4000-8000-000000000002"  # nothing PUT yet
UP_BAD = "aaaaaaaa-0000-4000-8000-000000000003"  # wrong bytes
UP_OTHER = "aaaaaaaa-0000-4000-8000-000000000004"  # belongs to workspace 15
UP_READY = "aaaaaaaa-0000-4000-8000-000000000005"  # already completed once
UP_NAME = "aaaaaaaa-0000-4000-8000-000000000006"  # awkward file name


def vup_files():
    def f(fid, owner, name, ctype, size, status):
        return {"id": fid, "owner": f"workspace:{owner}", "filename": name, "content_type": ctype, "size": size, "status": status}

    rows = [
        f("11111111-1111-4111-8111-111111111111", 14, "brief.txt", "text/plain", 120, "ready"),
        f("22222222-2222-4222-8222-222222222222", 14, "photo.png", "image/png", 4567, "ready"),
        f("33333333-3333-4333-8333-333333333333", 14, "launch.pdf", "application/pdf", 89012, "ready"),
        f("44444444-4444-4444-8444-444444444444", 10, "personal.txt", "text/plain", 10, "ready"),
        f("55555555-5555-4555-8555-555555555555", 15, "solo.txt", "text/plain", 5, "ready"),
        f("66666666-6666-4666-8666-666666666666", 14, "from-team.txt", "text/plain", 6, "ready"),
        f("77777777-7777-4777-8777-777777777777", 14, "note.pdf", "application/pdf", 2048, "ready"),
        f("88888888-8888-4888-8888-888888888888", 14, "shot.webp", "image/webp", 3000000, "ready"),
        f(UP_OK, 14, "report.pdf", "application/pdf", 1234, "uploaded"),
        f(UP_EMPTY, 14, "slow.txt", "text/plain", 9, "pending"),
        f(UP_BAD, 14, "fake.png", "image/png", 9, "bad"),
        f(UP_OTHER, 15, "theirs.txt", "text/plain", 9, "uploaded"),
        f(UP_READY, 14, "again.txt", "text/plain", 1, "ready"),
        f(UP_NAME, 14, "résumé <b>\"&'🚀.png", "image/png", 1536, "uploaded"),
    ]
    return {r["id"]: r for r in rows}


class FakeVUpload:
    """vUpload's API (apps/attachments/testing.py) over HTTP, with steady ids."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def handle_any(self):
                raw = self.rfile.read(int(self.headers.get("content-length") or 0))
                outer.answer(self, raw)

            do_GET = do_POST = do_DELETE = handle_any

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def reset(self, mode=""):
        with self.lock:
            self.files, self.calls, self.made, self.mode = vup_files(), [], 0, mode

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def answer(self, h, raw):
        with self.lock:
            status, body = self.route(h, raw)
        if status == 0:
            h.close_connection = True
            h.connection.close()
            return
        data = b"" if body is None else json.dumps(body).encode()
        h.send_response(status)
        h.send_header("content-type", "application/json")
        h.send_header("content-length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)

    def route(self, h, raw):
        err = lambda st, code, msg="x": (st, {"error": {"code": code, "message": msg}})  # noqa: E731
        path, _, query = h.path.partition("?")
        body = json.loads(raw) if raw else None
        self.calls.append((h.command, urllib.parse.unquote(path), query, body, h.headers.get("authorization")))
        if self.mode == "close":
            return 0, None
        if self.mode == "500":
            return 500, {"nope": True}
        if self.mode == "complete-503" and path.endswith("/complete"):
            return err(503, "unavailable")
        if h.headers.get("authorization") != f"Bearer {VUP_KEY}":
            return err(401, "unauthorized")
        if h.command == "POST" and path == "/v1/uploads":
            if self.mode == "quota":
                return err(409, "quota_exceeded")
            if self.mode == "type":
                return err(415, "unsupported_type")
            if self.mode == "large":
                return err(413, "file_too_large")
            self.made += 1
            fid = f"bbbbbbbb-0000-4000-8000-{self.made:012d}"
            self.files[fid] = {"id": fid, **{k: body[k] for k in ("owner", "filename", "content_type", "size")}, "status": "pending"}
            return 201, {"file": self.files[fid], "upload_url": f"https://bucket.test/vtodo/{fid}?sig=1&x=é", "upload_method": "PUT",
                         "upload_headers": {"Content-Type": body["content_type"], "X-Len": str(body["size"])}, "expires_at": "2026-11-13T18:15:00Z"}
        m = re.fullmatch(r"/v1/files/([^/]+)(/complete|/url)?", path)
        if m:
            f = self.files.get(m[1])
            if h.command == "DELETE":
                if f is None:
                    return err(404, "not_found")
                del self.files[m[1]]
                return 204, None
            if f is None:
                return err(404, "not_found")
            if m[2] == "/complete":
                if f["status"] == "pending":
                    return err(409, "upload_missing")
                if f["status"] == "bad":
                    del self.files[m[1]]
                    return err(422, "upload_rejected")
                f["status"] = "ready"
                return 200, f
            if m[2] == "/url":
                if f["status"] != "ready":
                    return err(409, "not_ready")
                return 200, {"url": f"https://bucket.test/vtodo/{m[1]}?get=1&{query}"}
            return 200, f
        m = re.fullmatch(r"/v1/owners/([^/]+)", urllib.parse.unquote(path))
        if m and h.command == "DELETE":
            gone = [i for i, f in self.files.items() if f["owner"] == m[1]]
            for i in gone:
                del self.files[i]
            return 200, {"deleted": len(gone)}
        return err(404, "not_found")


# ── cases ────────────────────────────────────────────────────────────────────

ROLES = ("owner", "member", "viewer", "outsider", "agent", None)
CASES = []
ADDRESSES = [
    "/projects/new/", "/projects/<pk>/", "/projects/<pk>/edit/", "/projects/<pk>/archive/", "/projects/<pk>/delete/",
    "/workspaces/switch/", "/workspaces/<pk>/", "/workspaces/<pk>/inbox/", "/workspaces/fold/", "/workspaces/new/",
    "/workspaces/members/add/", "/workspaces/members/<pk>/role/", "/workspaces/members/<pk>/remove/",
    "/tasks/<pk>/attachments/start/", "/tasks/<pk>/attachments/finish/",
    "/tasks/<pk>/attachments/<pk>/", "/tasks/<pk>/attachments/<pk>/delete/",
]


def address_of(path):
    return re.sub(r"/\d+(?=/)", "/<pk>", path.split("?")[0])


def add(name, path, role, **kw):
    CASES.append({"name": name, "path": path, "role": role, **kw})


# Django answers these with its 500 page (port/BUGS.md); the Worker refuses the value properly.
# Tables, sessions and vUpload calls must still be equal.
DJANGO_500 = {}


def crash(name, status):
    DJANGO_500[name] = status


def matrix(name, path, *, methods=("POST",), form=None, js=None):
    """Every role with and without HTMX, every CSRF state, and the other methods."""
    data = {"json": js} if js is not None else {"form": form or []}
    for m in methods:
        send = data if m == "POST" else {}
        for role in ROLES:
            for hx in (False, True):
                add(f"{name}-{m.lower()}-{role or 'signed-out'}{'-hx' if hx else ''}", path, role, method=m, **send,
                    **({"hx-request": True, "hx_current_url": "http://127.0.0.1/list/"} if hx else {}))
        add(f"{name}-{m.lower()}-inactive", path, "member", method=m, deactivate=True, **send)
        for ws in ("14", "10", "13", "999", "abc", " 14 ", "0"):
            add(f"{name}-{m.lower()}-header-{ws.strip()}{'-sp' if ' ' in ws else ''}", path, "owner", method=m, workspace_header=ws, **send)
        add(f"{name}-{m.lower()}-stale-session", path, "owner-stale", method=m, **send)
        add(f"{name}-{m.lower()}-unset-session", path, "owner-unset", method=m, **send)
    if "POST" in methods:
        for csrf in ("no_cookie", "no_token", "wrong", "none") + (() if js is not None else ("form",)):
            add(f"{name}-csrf-{csrf}", path, "owner", csrf=csrf, **data)
            add(f"{name}-csrf-{csrf}-hx", path, "owner", csrf=csrf, **{"hx-request": True}, **data)
        add(f"{name}-csrf-none-signed-out", path, None, csrf="none", **data)
        add(f"{name}-origin-same", path, "owner", same_origin=True, **data)
        add(f"{name}-origin-other", path, "owner", headers={"origin": "https://evil.example"}, **data)
    for m in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
        if m in methods:
            continue
        add(f"{name}-method-{m}", path, "owner", method=m)
        add(f"{name}-method-{m}-signed-out", path, None, method=m)
    add(f"{name}-no-slash", path.split("?")[0].rstrip("/"), "owner", method=methods[0], **(data if methods[0] == "POST" else {}))


def build_cases():
    # Projects ------------------------------------------------------------
    matrix("project-create", "/projects/new/", form=[("workspace", "14"), ("name", "Garden"), ("color", "")])
    P = "/projects/new/"
    names = {
        "blank": "", "spaces": "   ", "inner": "  Two \t words\n here ", "100": "x" * 100, "101": "x" * 101, "emoji100": "🚀" * 100,
        "taken": "Chores", "taken-case": "cHORES", "archived-name": "Old Project", "html": "<b>&\"'</b>", "nbsp": "a\u00a0b", "ideo": "\u3000日本\u3000x",
        "unit-sep": "a\x1fb\x85c\u2028d", "accent": "Éclair",
    }
    for k, v in names.items():
        add(f"project-create-name-{k}", P, "owner", form=[("workspace", "14"), ("name", v), ("color", "")])
    for k, v in {"ok": "plum", "upper": " PLUM ", "bad": "neon", "blank": "  "}.items():
        add(f"project-create-color-{k}", P, "owner", form=[("workspace", "14"), ("name", "New one"), ("color", v)])
    for k, v in {"none": None, "empty": "", "text": "abc", "other": "13", "missing": "999", "negative": "-14", "huge": "9" * 25,
                 "space": " 14", "viewer-role": "16", "personal": "10", "arabic": "١٤", "superscript": "²"}.items():
        add(f"project-create-ws-{k}", P, "owner", form=([] if v is None else [("workspace", v)]) + [("name", "N"), ("color", "")])
    crash("project-create-ws-superscript", 404)
    add("project-create-empty", P, "owner", form=[])
    add("project-create-twice-values", P, "owner", form=[("workspace", "10"), ("workspace", "14"), ("name", "A"), ("name", "B")])
    add("project-create-json", P, "owner", json={"workspace": "14", "name": "J"})
    add("project-create-dup-and-color", P, "owner", form=[("workspace", "14"), ("name", "chores"), ("color", "neon")])
    for hx in (False, True):
        add(f"project-create-error-referer{'-hx' if hx else ''}", P, "owner", form=[("workspace", "14"), ("name", "")],
            headers={"referer": "http://127.0.0.1/board/?x=1"}, **({"hx-request": True} if hx else {}))
    add("project-create-first-color", P, "owner-long", form=[("workspace", "17"), ("name", "First")])
    add("project-create-query", P + "?workspace=14&name=Q", "owner", form=[])

    matrix("project-open", "/projects/30/", methods=("GET", "HEAD"))
    for q in ("view=board", "view=list", "view=calendar", "view=", "view=nope", "task=100", "task=abc", "task=²", "task=١٢", "task=-1",
              "view=board&task=7", "task=1&task=2", "view=list&view=board", "task="):
        for role in ("owner", "viewer"):
            add(f"project-open-q-{q}-{role}", "/projects/30/?" + urllib.parse.quote(q, safe="=&"), role, method="GET")
    for pk in ("31", "40", "43", "44", "54", "999", "0", "00030", "99999999999999999999"):
        add(f"project-open-pk-{pk}", f"/projects/{pk}/", "owner", method="GET")
    add("project-open-pk-text", "/projects/abc/", "owner", method="GET")
    add("project-open-signed-out-q", "/projects/30/?task=1&x=a%20b", None, method="GET")
    add("project-open-filter-kept", "/projects/40/", "owner-personal", method="GET")

    matrix("project-edit", "/projects/30/edit/", form=[("name", "Chores 2"), ("color", "plum")])
    E = "/projects/30/edit/"
    for k, v in names.items():
        add(f"project-edit-name-{k}", E, "member", form=[("name", v)])
    for k, form in {
        "nothing": [], "same": [("name", "Chores")], "house": [("name", "house")], "color-only": [("color", "sky")], "color-blank": [("color", "")],
        "color-bad": [("color", "neon")], "house-bad-color": [("name", "House"), ("color", "neon")], "blank-bad-color": [("name", ""), ("color", "neon")],
        "ok-bad-color": [("name", "Fine"), ("color", "neon")], "twice": [("name", "One"), ("name", "Two")],
    }.items():
        for hx in (False, True):
            add(f"project-edit-{k}{'-hx' if hx else ''}", E, "owner", form=form, **({"hx-request": True} if hx else {}))
    for pk in ("31", "40", "43", "44", "54", "999"):
        add(f"project-edit-pk-{pk}", f"/projects/{pk}/edit/", "owner", form=[("name", "Renamed")])

    matrix("project-archive", "/projects/30/archive/", form=[])
    for k, form in {"1": [("archived", "1")], "0": [("archived", "0")], "blank": [("archived", "")], "twice": [("archived", "1"), ("archived", "0")]}.items():
        for pk in ("30", "31", "53"):  # 53 can't come back: its name is taken
            for hx in (False, True):
                add(f"project-archive-{pk}-{k}{'-hx' if hx else ''}", f"/projects/{pk}/archive/", "owner", form=form, **({"hx-request": True} if hx else {}))
    for pk in ("40", "43", "44", "54", "999"):
        add(f"project-archive-pk-{pk}", f"/projects/{pk}/archive/", "owner", form=[])

    matrix("project-delete", "/projects/30/delete/", form=[])
    for pk in ("31", "33", "40", "43", "44", "50", "54", "999"):
        add(f"project-delete-pk-{pk}", f"/projects/{pk}/delete/", "owner", form=[])

    # Workspaces ----------------------------------------------------------
    matrix("workspace-switch", "/workspaces/switch/", form=[("workspace", "14"), ("next", "/list/")])
    S = "/workspaces/switch/"
    for k, v in {"none": None, "blank": "", "text": "abc", "personal": "10", "other": "13", "missing": "999", "space": " 14", "negative": "-1",
                 "huge": "9" * 25, "zero": "014", "arabic": "١٤", "superscript": "²"}.items():
        add(f"workspace-switch-ws-{k}", S, "owner", form=[] if v is None else [("workspace", v)])
        add(f"workspace-switch-agent-ws-{k}", S, "agent", form=[] if v is None else [("workspace", v)])
    crash("workspace-switch-ws-superscript", 404)
    crash("workspace-switch-agent-ws-superscript", 404)
    for i, v in enumerate(("", "/", "/board/?q=a b", "//evil.example/", "https://evil.example/", "list/", "/\\evil.example", "/é/?x=ü&y=%20", "/a\nb", "/x#frag",
                           "/%zz", "/a'b\"<c>|{d}`^", "/tab\there")):
        add(f"workspace-switch-next-{i}", S, "owner", form=[("workspace", "10"), ("next", v)])

    matrix("workspace-open", "/workspaces/14/", methods=("GET", "HEAD"))
    matrix("workspace-inbox", "/workspaces/14/inbox/", methods=("GET", "HEAD"))
    for tail in ("", "inbox/"):
        for pk in ("10", "13", "15", "16", "999", "0"):
            add(f"workspace-open-{pk}-{tail or 'all'}", f"/workspaces/{pk}/{tail}", "owner", method="GET")
        for q in ("view=board&task=5", "view=calendar", "task=x"):
            add(f"workspace-open-q-{q}-{tail or 'all'}", f"/workspaces/14/{tail}?{q}", "member", method="GET")
        add(f"workspace-open-calendar-last-{tail or 'all'}", f"/workspaces/10/{tail}", "owner-stale", method="GET")

    matrix("workspace-new", "/workspaces/new/", methods=("GET", "HEAD", "POST"), form=[("name", "Household")])
    N = "/workspaces/new/"
    for k, v in {"blank": "", "spaces": "  \t ", "trim": "  Two  words  ", "255": "w" * 255, "256": "w" * 256, "emoji255": "🚀" * 255, "emoji256": "🚀" * 256,
                 "html": "<b>&\"'</b>", "html-long": "<&\"'>" * 60, "nbsp": "\u00a0Home\u00a0", "same": "Team"}.items():
        for role in ("owner", "agent"):
            add(f"workspace-new-name-{k}-{role}", N, role, form=[("name", v)])
        add(f"workspace-new-name-{k}-hx", N, "outsider", form=[("name", v)], **{"hx-request": True})
    add("workspace-new-no-name", N, "owner", form=[])
    add("workspace-new-twice", N, "owner", form=[("name", "A"), ("name", "B")])
    add("workspace-new-get-query", N + "?name=x", "owner", method="GET")
    add("workspace-new-get-no-csrf-cookie", N, "owner", method="GET", csrf="none")
    add("workspace-new-error-messages", N, "member", form=[("name", "")])
    add("workspace-new-get-messages", N, "member", method="GET")

    matrix("workspace-fold", "/workspaces/fold/", form=[("target", "10")])
    F = "/workspaces/fold/"
    for role in ("owner-solo", "agent-solo", "owner-long", "owner-chores", "owner-personal", "owner-club", "owner-two", "member-two", "viewer-two"):
        for target in ("14", "10"):
            for hx in (False, True):
                add(f"workspace-fold-{role}-to-{target}{'-hx' if hx else ''}", F, role, form=[("target", target)], **({"hx-request": True} if hx else {}))
    for k, v in {"none": None, "blank": "", "text": "abc", "self": "15", "viewer-only": "16", "other": "13", "missing": "999", "space": " 14 ",
                 "plus": "+14", "underscore": "1_4", "negative": "-14", "float": "14.0", "huge": "9" * 25, "arabic": "١٤"}.items():
        add(f"workspace-fold-target-{k}", F, "owner-solo", form=[] if v is None else [("target", v)])
    add("workspace-fold-into-solo", F, "owner-chores", form=[("target", "15")])
    add("workspace-fold-vupload-down", F, "owner-solo", form=[("target", "10")], vup="close")
    add("workspace-fold-vupload-500", F, "owner-solo", form=[("target", "10")], vup="500")

    # Members -------------------------------------------------------------
    matrix("member-add", "/workspaces/members/add/", form=[("email", "newcomer@example.test"), ("role", "member")])
    A = "/workspaces/members/add/"
    for k, form in {
        "viewer": [("email", "newcomer@example.test"), ("role", "viewer")], "owner": [("email", " NEWCOMER@example.TEST "), ("role", "owner")],
        "no-role": [("email", "newcomer@example.test")], "blank-role": [("email", "newcomer@example.test"), ("role", "")],
        "bad-role": [("email", "newcomer@example.test"), ("role", "admin")], "unknown": [("email", "nobody@example.test"), ("role", "member")],
        "unknown-bad-role": [("email", "nobody@example.test"), ("role", "boss")], "unverified": [("email", "unverified@example.test"), ("role", "member")],
        "blank": [("email", ""), ("role", "member")], "none": [], "already": [("email", "member@example.test"), ("role", "member")],
        "promote": [("email", "viewer@example.test"), ("role", "owner")], "demote-self": [("email", "owner@example.test"), ("role", "viewer")],
        "wildcard": [("email", "newcomer%"), ("role", "member")], "underscore": [("email", "newcomer_example.test"), ("role", "member")],
        "agent": [("email", "owner-agent@example.test"), ("role", "member")], "display": [("email", "New <newcomer@example.test>"), ("role", "member")],
    }.items():
        add(f"member-add-{k}", A, "owner", form=form)
    for role in ("owner-personal", "owner-solo", "owner-club", "owner-two", "member-two", "viewer-two", "agent-solo"):
        add(f"member-add-as-{role}", A, role, form=[("email", "newcomer@example.test"), ("role", "member")])

    matrix("member-role", "/workspaces/members/6/role/", form=[("role", "viewer")])
    for r in ("owner", "member", "viewer", "", "admin", "OWNER", " member"):
        for pk in ("5", "6", "7"):
            add(f"member-role-{pk}-{r or 'blank'}", f"/workspaces/members/{pk}/role/", "owner", form=[("role", r)])
    add("member-role-none", "/workspaces/members/6/role/", "owner", form=[])
    for pk in ("1", "2", "20", "999", "0"):
        add(f"member-role-pk-{pk}", f"/workspaces/members/{pk}/role/", "owner", form=[("role", "member")])
    for role, pk in (("owner-two", "25"), ("owner-two", "26"), ("member-two", "25"), ("viewer-two", "25"), ("owner-personal", "1"), ("owner-solo", "20")):
        add(f"member-role-{role}-{pk}", f"/workspaces/members/{pk}/role/", role, form=[("role", "viewer")])

    matrix("member-remove", "/workspaces/members/6/remove/", form=[])
    for pk in ("5", "7", "1", "2", "20", "999", "0"):
        add(f"member-remove-pk-{pk}", f"/workspaces/members/{pk}/remove/", "owner", form=[])
    for role, pk in (("owner-two", "25"), ("owner-two", "26"), ("member-two", "26"), ("viewer-two", "27"), ("owner-personal", "1"), ("owner-solo", "20")):
        add(f"member-remove-{role}-{pk}", f"/workspaces/members/{pk}/remove/", role, form=[])

    # Attachments ---------------------------------------------------------
    good = {"filename": "notes.md", "content_type": "", "size": 12}
    matrix("att-start", "/tasks/100/attachments/start/", js=good)
    T = "/tasks/100/attachments/start/"
    bodies = {
        "png": {"filename": "a.png", "content_type": "image/png", "size": 5}, "params": {"filename": "a", "content_type": " Text/Plain; charset=utf-8", "size": 5},
        "octet": {"filename": "A.HEIC", "content_type": "application/octet-stream", "size": 5}, "exe": {"filename": "a.exe", "content_type": "application/x-msdownload", "size": 5},
        "no-name": {"content_type": "image/png", "size": 5}, "space-name": {"filename": "  ", "content_type": "image/png", "size": 5},
        "null-name": {"filename": None, "content_type": "image/png", "size": 5}, "num-name": {"filename": 12.5, "content_type": "image/png", "size": 5},
        "bool-name": {"filename": True, "content_type": "image/png", "size": 5}, "list-name": {"filename": ["a", 1, None], "content_type": "image/png", "size": 5},
        "dict-name": {"filename": {"a": "b"}, "content_type": "image/png", "size": 5}, "null-type": {"filename": "a.pdf", "content_type": None, "size": 5},
        "zero": {"filename": "a.txt", "size": 0}, "negative": {"filename": "a.txt", "size": -1}, "max": {"filename": "a.txt", "size": 26214400},
        "over": {"filename": "a.txt", "size": 26214401}, "no-size": {"filename": "a.txt"}, "null-size": {"filename": "a.txt", "size": None},
        "str-size": {"filename": "a.txt", "size": " 12 "}, "str-under": {"filename": "a.txt", "size": "1_2"}, "str-float": {"filename": "a.txt", "size": "1.5"},
        "float-size": {"filename": "a.txt", "size": 12.9}, "neg-float": {"filename": "a.txt", "size": -0.5}, "bool-size": {"filename": "a.txt", "size": True},
        "text-size": {"filename": "a.txt", "size": "big"}, "list-size": {"filename": "a.txt", "size": [1]}, "huge-size": {"filename": "a.txt", "size": 10**30},
        "unicode": {"filename": "résumé 🚀 \"q\".pdf", "content_type": "", "size": 3}, "long": {"filename": "n" * 400 + ".pdf", "size": 3}, "empty": {},
    }
    for k, b in bodies.items():
        add(f"att-start-{k}", T, "owner", json=b)
    for k, raw in {"no-body": "", "not-json": "{", "list": "[]", "string": '"x"', "number": "5", "null": "null", "nan": '{"filename":"a.txt","size":NaN}',
                   "inf": '{"filename":"a.txt","size":Infinity}', "dup": '{"size":1,"size":2,"filename":"a.txt"}', "form": "filename=a.txt&size=3",
                   "exp": '{"filename":"a.txt","size":1e2}', "bad-utf8": b'{"filename":"\xff.txt","size":3}', "bom": "\ufeff{}"}.items():
        add(f"att-start-raw-{k}", T, "owner", body=raw, content_type="application/json")
    for k in ("list", "string", "number", "null", "inf"):
        crash(f"att-start-raw-{k}", 400)
    for mode in ("", "close", "500", "quota"):
        add(f"att-start-stale-vup-{mode or 'ok'}", f"/tasks/1/attachments/start/", "owner-stale", vup=mode,
            json={"filename": "a.txt", "content_type": "text/plain", "size": 3})
    for mode in ("close", "500", "quota", "type", "large"):
        add(f"att-start-vup-{mode}", T, "owner", json=good, vup=mode)
    for pk in ("105", "200", "206", "300", "999", "0"):
        add(f"att-start-task-{pk}", f"/tasks/{pk}/attachments/start/", "owner", json=good)
    add("att-start-solo-header", "/tasks/300/attachments/start/", "owner", json=good, workspace_header="15")

    matrix("att-finish", "/tasks/100/attachments/finish/", form=[("file_id", UP_OK)])
    D = "/tasks/100/attachments/finish/"
    # How attachments.js sends it.
    for role in ROLES:
        add(f"att-finish-multipart-{role or 'signed-out'}", D, role, form=[("file_id", UP_OK)], multipart=True)
    add("project-new-multipart", "/projects/new/", "owner", form=[("workspace", "14"), ("name", "Multi & part + é")], multipart=True)
    add("member-add-multipart", "/workspaces/members/add/", "owner", form=[("email", "newcomer@example.test"), ("role", "viewer")], multipart=True)
    ids = {
        "none": None, "blank": "", "text": "abc", "unknown": "cccccccc-0000-4000-8000-000000000001", "empty": UP_EMPTY, "bad": UP_BAD, "other-ws": UP_OTHER,
        "ready": UP_READY, "name": UP_NAME, "upper": UP_OK.upper(), "hex": UP_OK.replace("-", ""), "braces": "{" + UP_OK + "}", "urn": "urn:uuid:" + UP_OK,
        "space": f" {UP_OK} ", "odd-dashes": "aaaaaaaa00004000-8000000000000001-", "again": "11111111-1111-4111-8111-111111111111",
        "other-task": "33333333-3333-4333-8333-333333333333", "comment-file": "77777777-7777-4777-8777-777777777777",
    }
    for k, v in ids.items():
        add(f"att-finish-{k}", D, "owner", form=[] if v is None else [("file_id", v)])
        add(f"att-finish-{k}-hx", D, "member", form=[] if v is None else [("file_id", v)], **{"hx-request": True})
    for mode in ("close", "500", "complete-503"):
        add(f"att-finish-vup-{mode}", D, "owner", form=[("file_id", UP_OK)], vup=mode)
    for pk in ("105", "107", "200", "300", "999"):
        add(f"att-finish-task-{pk}", f"/tasks/{pk}/attachments/finish/", "owner", form=[("file_id", UP_OK)])
    add("att-finish-solo-header", "/tasks/300/attachments/finish/", "owner", form=[("file_id", UP_OTHER)], workspace_header="15")

    matrix("att-get", "/tasks/100/attachments/500/", methods=("GET", "HEAD"))
    for q in ("", "?inline=1", "?inline=true", "?inline=0", "?inline=1&inline=0"):
        for att in ("500", "501", "513"):
            add(f"att-get-{att}{q}", f"/tasks/100/attachments/{att}/{q}", "viewer", method="GET")
    for task, att in (("200", "503"), ("110", "502"), ("100", "502"), ("300", "511"), ("301", "510"), ("999", "500"), ("100", "999"), ("100", "512"), ("100", "514")):
        for role in ("owner", "member", "agent"):
            add(f"att-get-{task}-{att}-{role}", f"/tasks/{task}/attachments/{att}/", role, method="GET")
    for mode in ("close", "500"):
        for role in ("owner", "member", "viewer"):
            add(f"att-get-vup-{mode}-{role}", "/tasks/100/attachments/500/", role, method="GET", vup=mode)
        add(f"att-get-vup-{mode}-hx", "/tasks/100/attachments/500/", "owner", method="GET", vup=mode, **{"hx-request": True})

    matrix("att-delete", "/tasks/100/attachments/500/delete/", form=[])
    for att in ("501", "502", "512", "513", "514", "999", "0"):
        for role in ("owner", "member", "viewer", "agent"):
            add(f"att-delete-{att}-{role}", f"/tasks/100/attachments/{att}/delete/", role, form=[], **{"hx-request": True})
    for task, att in (("200", "503"), ("110", "502"), ("999", "500")):
        add(f"att-delete-{task}-{att}", f"/tasks/{task}/attachments/{att}/delete/", "owner", form=[])
    for mode in ("close", "500"):
        add(f"att-delete-vup-{mode}", "/tasks/100/attachments/500/delete/", "owner", form=[], vup=mode)


# ── running ──────────────────────────────────────────────────────────────────


def norm_calls(calls):
    return [(m, p, q, b, a) for m, p, q, b, a in calls]


class Bench:
    def __init__(self, servers, helper, meta, schema, move_export, vups):
        self.servers, self.helper, self.meta = servers, helper, meta
        self.schema, self.move_export, self.vups = schema, move_export, vups
        self.json_cols = {tuple(x) for x in schema["json_cols"]}
        self.took = [0.0, 0.0, 0.0]
        self.split = [0.0, 0.0, 0.0, 0.0]  # Django, Worker, Django dump, Worker dump
        self.base_field = max(r["id"] for r in self.table("tasks_taskfield"))

    def reset(self, mode=""):
        self.helper.call({"cmd": "reset"})
        ca.restore_worker(self.servers.worker_port)
        for v in self.vups.values():
            v.reset(mode)

    def send(self, side, case, extra=None):
        h, body = ca.build_request(case, case.get("role"), self.meta, side="django" if side == "django" else "port")
        port = self.servers.django_port if side == "django" else self.servers.worker_port
        if side == "worker":
            h["x-vtodo-now"] = str(cp.FIXED_SEC)
        if case.get("same_origin"):
            h["origin"] = f"http://127.0.0.1:{port}"
        h.update(extra or {})
        return ca.fetch_raw(port, case.get("method", "POST"), urllib.parse.quote(case["path"], safe="/?=&%"), h, body)

    def both(self, case):
        t = time.time()
        old = self.send("django", case)
        self.split[0] += time.time() - t
        t = time.time()
        new = self.send("worker", case)
        self.split[1] += time.time() - t
        return old, new

    def state_problems(self):
        t = time.time()
        dd = self.helper.call({"cmd": "dump"})
        self.split[2] += time.time() - t
        t = time.time()
        wd = ca.dump_worker(self.servers.worker_port)
        self.split[3] += time.time() - t
        # The reason a connection failed is each language's own words; the row and its count must match.
        pend = dd["tables"].get("attachments_pendingdeletion")
        cols = self.schema["tables"]["attachments_pendingdeletion"]["columns"]
        at = cols.index("last_error")
        for rows in (pend["rows"] if pend else [], wd["tables"].get("attachments_pendingdeletion", [])):
            for r in rows:
                if str(r[at]).startswith("0 unreachable:"):
                    r[at] = "0 unreachable:"
        # A new workspace's Priority choices get random ids on both sides: check their form, then number them.
        self.norm_new_fields(dd["tables"]["tasks_taskfield"]["rows"])
        self.norm_new_fields(wd["tables"]["tasks_taskfield"])
        probs = ca.compare_sessions(dd, wd, self.meta)
        probs += ca.compare_tables(dd, wd, self.schema, self.move_export, self.json_cols)
        a, b = norm_calls(self.vups["django"].calls), norm_calls(self.vups["worker"].calls)
        if self.vups["worker"].mode == "close":
            # workerd itself sends a GET or DELETE once more when the connection drops; the port's own
            # loop is two tries, as in Django (the POST cases show that count).
            a, b = [[c for i, c in enumerate(x) if c[0] == "POST" or c not in x[:i]] for x in (a, b)]
        if a != b:
            probs.append(f"vUpload calls: django={a} worker={b}")
        return probs

    def table(self, name):
        cols = self.schema["tables"][name]["columns"]
        rows = ca.dump_worker(self.servers.worker_port)["tables"].get(name, [])
        return [dict(zip(cols, r)) for r in rows]

    def norm_new_fields(self, rows):
        """Check the shape of random option ids on fields created after seeding, then number them."""
        cols = self.schema["tables"]["tasks_taskfield"]["columns"]
        at, pk = cols.index("options"), cols.index("id")
        for r in rows:
            if r[pk] <= self.base_field:
                continue
            opts = json.loads(r[at]) if isinstance(r[at], str) else r[at]
            ids = [o["id"] for o in opts]
            if len(set(ids)) == len(ids) and all(re.fullmatch(r"[0-9a-f]{8}", i) for i in ids):
                for n, o in enumerate(opts):
                    o["id"] = f"new-{n}"
                r[at] = json.dumps(opts) if isinstance(r[at], str) else opts

    def mask_new_option_ids(self, resp, rows):
        cols = self.schema["tables"]["tasks_taskfield"]["columns"]
        at, pk = cols.index("options"), cols.index("id")
        swaps = []
        for r in rows:
            if r[pk] <= self.base_field:
                continue
            opts = json.loads(r[at]) if isinstance(r[at], str) else r[at]
            for n, o in enumerate(opts):
                if re.fullmatch(r"[0-9a-f]{8}", str(o["id"])):
                    swaps.append((str(o["id"]).encode(), f"new-{n}".encode()))
        if not swaps:
            return resp
        body = resp["body"]
        if isinstance(body, bytes):
            for a, b in swaps:
                body = body.replace(a, b)
            resp = {**resp, "body": body}
        else:
            for a, b in swaps:
                body = body.replace(a.decode(), b.decode())
            resp = {**resp, "body": body}
        return resp

    def compare(self, case):
        start = time.time()
        self.reset(case.get("vup", ""))
        if case.get("deactivate"):
            self.helper.call({"cmd": "sql", "sql": "UPDATE users_user SET is_active = false WHERE id = 2"})
            self.test_hook("deactivate_member")
        t0 = time.time()
        old, new = self.both(case)
        t1 = time.time()
        want = DJANGO_500.get(case["name"])
        if want:
            probs = [] if (old["status"], new["status"]) == (500, want) else [f"expected Django 500 and Worker {want}: {old['status']}/{new['status']}"]
        else:
            probs = ca.compare_response(old, new)
        probs += self.state_problems()
        self.took[0] += t0 - start
        self.took[1] += t1 - t0
        self.took[2] += time.time() - t1
        return old, new, probs

    def gate(self, name):
        """Close or reopen the object with the commands a move uses."""
        r = ca.fetch_raw(self.servers.worker_port, "POST", f"/_load/{name}", {**LOADER, "content-type": "application/json"}, body="{}")
        if r["status"] != 200:
            raise RuntimeError(f"test gate {name}: {r['status']}")

    def test_hook(self, name):
        r = ca.fetch_raw(self.servers.worker_port, "POST", f"/__test/t19/{name}", {**LOADER, "content-type": "application/json"}, body="{}")
        if r["status"] != 200:
            raise RuntimeError(f"test hook {name}: {r['status']}")


# One change per action, used for the retry, 503, closed and withdrawn-rights checks.
CHANGES = [
    ("project create", "/projects/new/", "member", {"form": [("workspace", "14"), ("name", "Once")]}, "tasks_project", 1),
    ("attachment start", "/tasks/100/attachments/start/", "member", {"json": {"filename": "a.txt", "content_type": "text/plain", "size": 3}}, "tasks_task", 0),
    ("project edit", "/projects/30/edit/", "member", {"form": [("name", "Once")]}, "tasks_project", 0),
    ("project archive", "/projects/30/archive/", "member", {"form": []}, "tasks_project", 0),
    ("project delete", "/projects/30/delete/", "member", {"form": []}, "tasks_project", -1),
    ("workspace create", "/workspaces/new/", "member", {"form": [("name", "Once")]}, "workspaces_workspace", 1),
    ("workspace fold", "/workspaces/fold/", "owner-solo", {"form": [("target", "14")]}, "workspaces_workspace", -1),
    ("member add", "/workspaces/members/add/", "owner", {"form": [("email", "newcomer@example.test"), ("role", "member")]}, "workspaces_membership", 1),
    ("member role", "/workspaces/members/6/role/", "owner", {"form": [("role", "viewer")]}, "workspaces_membership", 0),
    ("member remove", "/workspaces/members/6/remove/", "owner", {"form": []}, "workspaces_membership", -1),
    ("attachment finish", "/tasks/100/attachments/finish/", "member", {"form": [("file_id", UP_OK)]}, "attachments_attachment", 1),
    ("attachment delete", "/tasks/100/attachments/501/delete/", "member", {"form": []}, "attachments_attachment", -1),
]
READS = [
    ("project open", "/projects/30/", "member"), ("workspace open", "/workspaces/14/", "member"), ("inbox open", "/workspaces/14/inbox/", "member"),
    ("workspace form", "/workspaces/new/", "member"), ("attachment download", "/tasks/100/attachments/500/", "member"),
]


def run_extra(b):
    failed = 0

    def check(name, ok, detail=""):
        nonlocal failed
        failed += 0 if ok else 1
        log(f"EXTRA {'PASS' if ok else 'FAIL'} {name}" + (f": {detail}" if not ok else ""))

    def worker_rows():
        tables = {k: v for k, v in ca.dump_worker(b.servers.worker_port)["tables"].items() if k not in ("request_receipts",)}
        for k in ("tasks_taskfield",):
            if k in tables:
                b.norm_new_fields(tables[k])
        return tables

    for name, path, role, data, table, delta in CHANGES:
        case = {"path": path, "role": role, **data}
        # The answer is lost after the object saved: the second try must return it, not do it again.
        b.reset()
        n0 = len(b.table(table))
        plain = b.send("worker", case)
        want = worker_rows()
        plain_calls = list(b.vups["worker"].calls)
        b.reset()
        got = b.send("worker", case, {**LOADER, "x-test-fault": "after:1"})
        n1 = len(b.table(table))
        got_calls = list(b.vups["worker"].calls)
        check(f"{name}: lost answer, done once", got["status"] == plain["status"] and not ca.compare_response(plain, got) and n1 == n0 + delta and worker_rows() == want and got_calls == plain_calls,
              f"{plain['status']}/{got['status']} rows {n0}->{n1} vup {len(plain_calls)}/{len(got_calls)}")
        b.reset()
        before = worker_rows()
        got = b.send("worker", case, {**LOADER, "x-test-fault": "before:9"})
        check(f"{name}: storage trouble is 503", got["status"] == 503 and ca.header_values(got, "retry-after") == ["30"] and worker_rows() == before, got["status"])
        b.reset()
        before = worker_rows()
        b.gate("close")
        got = b.send("worker", case)
        b.gate("reopen")
        check(f"{name}: closed object changes nothing", got["status"] == 503 and ca.header_values(got, "retry-after") == ["30"] and worker_rows() == before, got["status"])
        # Without the test token the fault header does nothing.
        b.reset()
        got = b.send("worker", case, {"x-test-fault": "before:9"})
        check(f"{name}: fault header needs the test token", got["status"] == plain["status"], got["status"])
    for name, path, role in READS:
        for fault in ("before:9", "closed"):
            b.reset()
            if fault == "closed":
                b.gate("close")
            got = b.send("worker", {"path": path, "role": role, "method": "GET"}, {**LOADER, "x-test-fault": fault})
            if fault == "closed":
                b.gate("reopen")
            check(f"{name}: {fault} is 503", got["status"] == 503 and ca.header_values(got, "retry-after") == ["30"], got["status"])

    # Rights withdrawn between the page and the click: both sides must refuse alike.
    for name, path, role, data, *_ in CHANGES:
        if role != "member" or name == "workspace create":
            continue
        b.reset()
        b.both({"path": "/list/", "role": role, "method": "GET"})
        b.helper.call({"cmd": "sql", "sql": "UPDATE workspaces_membership SET role = 'viewer' WHERE workspace_id = 14 AND user_id = 2"})
        b.test_hook("member_viewer")
        old, new = b.both({"path": path, "role": role, **data})
        probs = ca.compare_response(old, new) + b.state_problems()
        check(f"{name}: rights withdrawn before the click", old["status"] == 403 and not probs, f"{old['status']}/{new['status']} {probs[:2]}")

    # Two owners step down at the same moment: one must stay.
    for path_of, form in ((lambda pk: f"/workspaces/members/{pk}/role/", [("role", "member")]), (lambda pk: f"/workspaces/members/{pk}/remove/", [])):
        b.reset()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(b.send, "worker", {"path": path_of(pk), "role": role, "form": form}) for role, pk in (("owner-two", 25), ("member-two", 26))]
            codes = [j.result()["status"] for j in jobs]
        owners = [m for m in b.table("workspaces_membership") if m["workspace_id"] == 19 and m["role"] == "owner"]
        check(f"last owner stays: {path_of(0)}", len(owners) == 1, f"{codes} owners {len(owners)}")

    # The page after an action shows its message once, on both sides.
    for label, act, land in (
        ("create", {"path": "/workspaces/new/", "role": "owner", "form": [("name", "Shown")]}, "/list/"),
        ("project error", {"path": "/projects/new/", "role": "owner", "form": [("workspace", "14"), ("name", "")]}, "/board/"),
        ("delete", {"path": "/projects/30/delete/", "role": "member", "form": []}, "/list/"),
        ("rename", {"path": "/projects/30/edit/", "role": "owner", "form": [("name", "<Renamed> & \"co\"")]}, "/workspaces/new/"),
    ):
        b.reset()
        b.both(act)
        for turn in ("first", "second"):
            old, new = b.both({"path": land, "role": act["role"], "method": "GET"})
            old = b.mask_new_option_ids(old, b.helper.call({"cmd": "dump"})["tables"]["tasks_taskfield"]["rows"])
            new = b.mask_new_option_ids(new, ca.dump_worker(b.servers.worker_port)["tables"].get("tasks_taskfield", []))
            probs = ca.compare_response(old, new)
            check(f"{label}: {turn} page after it", not probs, probs[:2])
        probs = b.state_problems()
        check(f"{label}: session after both pages", not probs, probs[:2])
    b.reset()
    return failed


UI_STATES = [
    ("project-list", "/projects/30/?view=list"),
    ("project-board", "/projects/30/?view=board"),
    ("workspace-open", "/workspaces/14/?view=list"),
    ("workspace-inbox", "/workspaces/14/inbox/?view=list"),
    ("workspace-new", "/workspaces/new/"),
    ("workspace-new-error", "/workspaces/new/"),
    ("project-menu", "/projects/30/?view=list"),
    ("new-project-menu", "/list/"),
    ("project-delete-dialog", "/projects/30/?view=list"),
    ("attachment-unavailable", "/tasks/100/attachments/500/"),
]

UI_JS = r"""
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
const cfg = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const pw = await import(pathToFileURL(cfg.playwright).href);
const chromium = pw.chromium ?? pw.default?.chromium;
const browser = await chromium.launch({ headless: true, args: ["--disable-gpu", "--font-render-hinting=none", "--force-color-profile=srgb"], ...(cfg.chrome ? { executablePath: cfg.chrome } : {}) });
const errors = [];
try {
  for (const j of cfg.jobs) {
    const ctx = await browser.newContext({
      viewport: { width: j.width, height: j.height },
      colorScheme: j.theme, reducedMotion: "reduce", locale: "en-US", timezoneId: "UTC",
      extraHTTPHeaders: { "x-vtodo-now": String(cfg.nowSec) },
    });
    await ctx.addCookies([{ name: "sessionid", value: j.cookie, url: j.base }]);
    const page = await ctx.newPage();
    const errs = [];
    page.on("pageerror", (e) => errs.push("pageerror: " + e.message));
    page.on("console", (m) => { if (m.type() === "error" && !m.text().startsWith("Failed to load resource:")) errs.push("console: " + m.text()); });
    await page.addInitScript(() => {
      window.addEventListener("securitypolicyviolation", (e) => console.error("CSP violation: " + e.violatedDirective + " " + e.blockedURI));
    });
    try {
      await page.goto(j.base + j.path, { waitUntil: "load", timeout: 60000 });
      await page.evaluate(() => document.fonts ? document.fonts.ready : null);
      await page.waitForTimeout(120);
      if (j.state === "workspace-new-error") {
        await page.locator("#workspace-name").fill("   ");
        const [resp] = await Promise.all([
          page.waitForResponse((r) => r.request().method() === "POST" && r.url().includes("/workspaces/new/"), { timeout: 15000 }),
          page.getByRole("button", { name: "Create workspace" }).click(),
        ]);
        if (resp.status() !== 200) errs.push("form error status " + resp.status());
        await page.waitForLoadState("load");
        await page.evaluate(() => document.fonts ? document.fonts.ready : null);
        await page.waitForTimeout(120);
      } else if (j.state === "project-menu") {
        await page.locator("details.project-menu > summary").click();
        await page.waitForTimeout(100);
      } else if (j.state === "new-project-menu") {
        if (j.width < 900) {
          await page.locator("[data-sidebar-toggle]").click();
          await page.waitForTimeout(120);
        }
        await page.locator("details.new-project > summary").first().click();
        await page.waitForTimeout(100);
      } else if (j.state === "project-delete-dialog") {
        await page.locator("details.project-menu > summary").click();
        await page.waitForTimeout(80);
        await page.locator('form[hx-post$="/delete/"] button').click();
        await page.waitForSelector("#confirm-modal[open]", { timeout: 5000 });
        await page.waitForTimeout(120);
      }
    } catch (e) {
      errs.push("action: " + e.message);
    }
    fs.mkdirSync(path.dirname(j.out), { recursive: true });
    await page.screenshot({ path: j.out, animations: "disabled", caret: "hide", fullPage: false });
    await ctx.close();
    if (errs.length) errors.push({ key: j.key, side: j.side, errors: errs.slice(0, 6) });
  }
} finally {
  await browser.close();
}
console.log(JSON.stringify(errors));
"""


def run_browser_checks(b, meta):
    """Leak test and real-browser screenshots for this package's pages against Django."""
    failed = 0

    def check(name, ok, detail=""):
        nonlocal failed
        failed += 0 if ok else 1
        log(f"UI {'PASS' if ok else 'FAIL'} {name}" + (f": {detail}" if not ok else ""))

    b.reset()
    # Leak test over this package's pages for every person, following same-site redirects.
    roles = [("owner", "owner"), ("member", "member"), ("viewer (viewer role)", "viewer"),
             ("person outside workspace", "outsider"), ("agent", "agent"), ("signed out", None)]
    paths = ["/workspaces/new/", "/projects/30/", "/projects/33/", "/workspaces/14/", "/workspaces/14/inbox/",
             # Where the seed's device, OAuth app and waitlist markers do belong.
             "/settings/", "/admin-panel/"]
    marker_allowed = {m["word"]: set(m["allowed"]) for m in meta["markers"]}
    responses = {"django": [], "worker": []}

    def fetch_follow(side, path, role_key, hx=False):
        out = []
        cur = path
        for _ in range(3):
            case = {"path": cur, "role": role_key, "method": "GET"}
            if hx:
                case.update({"hx-request": True, "hx_current_url": path, "hx_target": "#task-list-content"})
            resp = b.send(side, case)
            out.append((cur, resp))
            loc = next((v for k, v in resp["headers"] if k.lower() == "location"), "")
            if resp["status"] not in (301, 302, 307, 308) or not loc:
                break
            if loc.startswith("http://") or loc.startswith("https://"):
                if not loc.startswith("http://127.0.0.1:"):
                    break
            u = urllib.parse.urlsplit(loc)
            nxt = u.path + ("?" + u.query if u.query else "")
            if nxt == cur or nxt.startswith("/login"):
                break
            cur = nxt
        return out

    for role_label, role_key in roles:
        for p in paths:
            for hx in (False, True):
                for side in ("django", "worker"):
                    for req_path, resp in fetch_follow(side, p, role_key, hx):
                        responses[side].append((role_key, p, req_path, hx, resp))
    leak_checks = 0
    leak_bad = False
    for side in ("django", "worker"):
        for role_key, p, req_path, hx, resp in responses[side]:
            role_label = next(lbl for lbl, k in roles if k == role_key)
            hay = resp["body"] if isinstance(resp["body"], bytes) else str(resp["body"]).encode()
            hay += b"\n" + "\n".join(f"{k}: {v}" for k, v in resp["headers"]).encode("utf-8", "replace")
            for word, allowed in marker_allowed.items():
                if role_label in allowed or (role_key in allowed):
                    continue
                leak_checks += 1
                if word.encode() in hay:
                    leak_bad = True
                    check(f"leak {word} {side} {p} {req_path} {role_label}", False)
    for m in meta["markers"]:
        if not m["allowed"]:
            continue
        for side in ("django", "worker"):
            seen = any(
                m["word"].encode() in (r["body"] if isinstance(r["body"], bytes) else str(r["body"]).encode())
                for rk, _, _, _, r in responses[side] if rk in m["allowed"]
            )
            if not seen:
                leak_bad = True
                check(f"marker sanity {m['word']} {side}", False)
    check(f"leak markers in {leak_checks} page/header responses", not leak_bad)

    # Screenshots: every page/state for owner in phone/laptop/1920 and light/dark on both sides.
    pw_path = next((p for p in cp.PLAYWRIGHT_CANDIDATES if p and os.path.exists(p)), "")
    chrome = next((p for p in cp.CHROME_CANDIDATES if p and os.path.exists(p)), "")
    if not pw_path:
        check("playwright module found", False)
        b.reset()
        return failed
    out_dir = WORK / "project-shots"
    out_dir.mkdir(parents=True, exist_ok=True)
    (WORK / "project_ui.mjs").write_text(UI_JS)
    for v in b.vups.values():
        v.mode = "500"
    jobs, keys = [], []
    owner = meta["sessions"]["owner"]
    for state, path_ in UI_STATES:
        for vname, w, h in cp.VIEWPORTS:
            for theme in cp.THEMES:
                key = f"{state}-{vname}-{theme}"
                keys.append((key, state, vname, theme))
                for side, port, cookie in (("django", b.servers.django_port, owner["django"]),
                                           ("worker", b.servers.worker_port, owner["port"])):
                    jobs.append({
                        "key": key, "state": state, "side": side, "path": path_, "base": f"http://127.0.0.1:{port}",
                        "cookie": cookie, "width": w, "height": h, "theme": theme,
                        "out": str(out_dir / side / (key + ".png")),
                    })
    cfg = {"playwright": pw_path, "chrome": chrome, "jobs": jobs, "nowSec": cp.FIXED_SEC}
    cfg_path = WORK / "project_ui.json"
    cfg_path.write_text(json.dumps(cfg))
    r = cp.run(["node", str(WORK / "project_ui.mjs"), str(cfg_path)], cwd=ROOT, timeout=3000)
    for v in b.vups.values():
        v.mode = ""
    if r.returncode != 0:
        check("browser run", False, f"exit {r.returncode}: {(r.stdout or '')[-600:]} {(r.stderr or '')[-600:]}")
    else:
        try:
            errs = json.loads((r.stdout or "").strip().splitlines()[-1])
        except Exception as err:
            errs = []
            check("browser output parsed", False, str(err))
        check("browser console/CSP/page errors", not errs, str(errs[:3]))
    shots = 0
    for key, state, vname, theme in keys:
        op = out_dir / "django" / (key + ".png")
        wp = out_dir / "worker" / (key + ".png")
        if not op.exists() or not wp.exists():
            check(f"screenshot {key} exists", False)
            continue
        res = cp.compare_png(op, wp)
        shots += 1
        if res.get("error"):
            check(f"screenshot {key}", False, res["error"])
        elif res["pixels"]:
            if res["max_delta"] <= 2 and res["pixels"] <= 16:
                log(f"UI ALLOWED antialias {key}: {res['pixels']}px, max delta {res['max_delta']}")
            else:
                check(f"screenshot {key}", False, f"pixels={res['pixels']} bbox={res['bbox']} max_delta={res['max_delta']}")
    log(f"UI screenshots compared: {shots} pairs ({len(UI_STATES)} states x phone/laptop/1920 x light/dark)")
    b.reset()
    return failed


def main():
    args = sys.argv[1:]
    only = [args[i + 1] for i, a in enumerate(args) if a == "--only" and i + 1 < len(args)]
    build_cases()
    names = Counter(c["name"] for c in CASES)
    if max(names.values()) > 1:
        raise RuntimeError(f"case names used twice: {[n for n, c in names.items() if c > 1][:5]}")
    unknown = {address_of(c["path"].rstrip("/") + "/" if "?" not in c["path"] else c["path"]) for c in CASES} - set(ADDRESSES) - {"/projects/abc/"}
    if unknown:
        raise RuntimeError(f"cases for unknown addresses: {unknown}")
    if "--count" in args:
        for a, n in Counter(address_of(c["path"].split("?")[0].rstrip("/") + "/") for c in CASES).items():
            print(n, a)
        print(len(CASES), "cases")
        return 0
    # Every case starts from a fresh copy of the database; a connection pool would first wait a second for it.
    os.environ.update({"DB_POOL": "False", "CONN_MAX_AGE": "0"})
    cp.wait_memory(MIN_GB)
    WORK.mkdir(parents=True)
    ca.WORK = WORK
    pg_name = f"vtodo-projects-pg-{os.getpid()}-{os.urandom(2).hex()}"
    pg_port = cp.free_port()
    vups, servers, helper, started = {}, None, None, False
    try:
        env = {**os.environ, "PATH": os.path.expanduser("~/.blood/bin") + os.pathsep + os.environ.get("PATH", "")}
        if "--no-build" not in args:
            for cmd in (["node", "tools/static.mjs"], ["npx", "artery", "build"]):
                r = cp.run(cmd, cwd=ROOT, env=env)
                if r.returncode:
                    raise RuntimeError(f"{' '.join(cmd)} failed:\n{r.stdout}\n{r.stderr}")
        vups = {"django": FakeVUpload(), "worker": FakeVUpload()}
        (WORK / "actions_settings.py").write_text(
            ca.SETTINGS_PY + f'\nVUPLOAD_URL = "http://127.0.0.1:{vups["django"].port}"\nVUPLOAD_APP_KEY = "{VUP_KEY}"\n')
        (WORK / "freeze_asgi.py").write_text(ca.FREEZE_ASGI_PY)
        r = cp.run(["docker", "run", "-d", "--rm", "--name", pg_name, "--memory=512m", "--cpus=2", "--tmpfs", "/var/lib/postgresql/data:rw",
                    "-p", f"127.0.0.1:{pg_port}:5432", "-e", "POSTGRES_PASSWORD=pages", "-e", "POSTGRES_DB=vtodo", "postgres:17"])
        if r.returncode:
            raise RuntimeError(f"could not start Postgres:\n{r.stderr}")
        started = True
        deadline = time.time() + 90
        while cp.run(["docker", "exec", pg_name, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"]).returncode:
            if time.time() > deadline:
                raise RuntimeError("Postgres did not become ready")
            time.sleep(0.25)
        db_env = {
            **os.environ, "DJANGO_SETTINGS_MODULE": "actions_settings", "CHECK_PAGES_WORK": str(WORK), "FIXED_NOW_MS": str(cp.FIXED_MS),
            "PYTHONPATH": f"{WORK}:{APP}", "DATABASE_URL": f"postgres://postgres:pages@127.0.0.1:{pg_port}/vtodo",
            "SECRET_KEY": "check-pages-secret-key-not-production-0123456789",
            "INTEGRATIONS_ENCRYPTION_KEY": "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=", "ADMIN_EMAILS": "owner@example.test",
            "VTODO_APP": APP, "PAGES_TASKS": os.environ.get("PAGES_TASKS", "60"),
        }

        def step(*cmd):
            r = cp.run([cp.VENV_PY, *cmd], cwd=APP, env=db_env)
            if r.returncode:
                raise RuntimeError(f"{cmd} failed:\n{r.stdout[-2000:]}\n{r.stderr[-4000:]}")
            return r.stdout.strip()

        step("manage.py", "migrate", "--noinput")
        step("manage.py", "collectstatic", "--noinput", "--clear", "-v", "0")
        log(step(os.path.join(HERE, "seed_pages.py")))
        log(step(os.path.join(HERE, "seed_projects.py")))
        meta = json.loads((WORK / "meta.json").read_text())
        dump = WORK / "dump"
        step(os.path.join(ROOT, "move", "export.py"), "--out", str(dump))
        r = cp.run(["docker", "exec", pg_name, "createdb", "-U", "postgres", "-T", "vtodo", "vtodo_base"])
        if r.returncode:
            raise RuntimeError(f"createdb failed: {r.stderr}")
        os.environ["CHECK_VUPLOAD_FAKE_URL"] = f"http://127.0.0.1:{vups['worker'].port}"
        servers = ca.ActionsServers(work=WORK, pg_name=pg_name, pg_port=pg_port)
        servers.start_django()
        servers.start_worker()
        step(os.path.join(ROOT, "move", "load.py"), "--url", f"http://127.0.0.1:{servers.worker_port}", "--dump", str(dump),
             "--token", LOADER["x-loader-token"], "--run", f"projects-{os.getpid()}", "--batch", "40")
        ca.open_worker(servers.worker_port)
        stmts = ["INSERT OR REPLACE INTO django_session (session_key, session_data, expire_date) VALUES ('%s', '%s', '%s')"
                 % (s["key"], s["data"].replace("'", "''"), s["expires"]) for s in meta["worker_sessions"]]
        r = ca.fetch_raw(servers.worker_port, "POST", "/_load/test/migration",
                         {"content-type": "application/json", **LOADER, "x-vtodo-now": str(cp.FIXED_SEC)},
                         body=json.dumps({"migrations": json.dumps([{"version": 100201, "name": "projects_sessions", "statements": stmts}])}))
        if r["status"] != 200:
            raise RuntimeError(f"worker sessions failed {r['status']}: {r['body'][:400]!r}")
        helper = ca.PgHelper(db_env, f"postgres://postgres:pages@127.0.0.1:{pg_port}/postgres")
        schema = helper.call({"cmd": "meta"})
        schema["temp_cols_set"] = {tuple(x) for x in schema["temp_cols"]}
        import importlib.util
        spec = importlib.util.spec_from_file_location("vtodo_move_export", os.path.join(ROOT, "move", "export.py"))
        move_export = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(move_export)
        ca.snapshot_worker(servers.worker_port)
        bench = Bench(servers, helper, meta, schema, move_export, vups)
        base = bench.state_problems()
        if base:
            raise RuntimeError(f"the two sides differ before any request: {base[:4]}")

        failed, per = [], {a: [0, 0] for a in ADDRESSES}
        if "--extra" not in args:
            for case in CASES:
                if only and not any(o in case["name"] for o in only):
                    continue
                old, new, probs = bench.compare(copy.deepcopy(case))
                slot = per.setdefault(address_of(case["path"].split("?")[0].rstrip("/") + "/"), [0, 0])
                slot[0] += 1
                slot[1] += 0 if probs else 1
                if probs:
                    failed.append(case["name"])
                    log(f"FAIL {case['name']} -> {old['status']}/{new['status']}")
                    for p in probs[:5]:
                        log(f"    {p[:3000]}")
            for a, (n, ok) in per.items():
                log(f"{ok:5d}/{n:<5d} {a}")
            total = sum(n for n, _ in per.values())
            log(f"seconds: reset {bench.took[0]:.0f}, requests {bench.took[1]:.0f}, state {bench.took[2]:.0f} {[round(x, 1) for x in bench.split]}; Django 500s allowed: {len(DJANGO_500)}")
            log(f"project comparisons: {total} cases, {total - len(failed)} equal, {len(failed)} different")
        extra = 0
        ui_failed = 0
        if "--extra" in args or not only:
            extra = run_extra(bench)
            log(f"extra checks: {extra} failed")
            if "--ui" in args or not only:
                ui_failed = run_browser_checks(bench, meta)
                log(f"ui checks: {ui_failed} failed")
        return 1 if failed or extra or ui_failed else 0
    finally:
        if helper:
            helper.stop()
        if servers:
            servers.stop()
        for v in vups.values():
            v.stop()
        if started:
            cp.run(["docker", "rm", "-f", "-v", pg_name])
        if "--keep" not in args:
            shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
