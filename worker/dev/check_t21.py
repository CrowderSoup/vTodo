#!/usr/bin/env python3
"""T21 comparison: Settings pages and actions, six roles, CSRF/HX, sessions and tables.

Reuses the paired Django + Worker fixture and Checker from check_t22. Every action
is sent to both sides from the same synthetic state and compared.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_t22 as base  # noqa: E402
from pair_fixture import Pair, FakeResend, log  # noqa: E402

ROLES = base.ROLES
TOKEN = base.TOKEN
FAILS = base.FAILS
CHECKS = base.CHECKS


def norm_export_ics(body):
    text = body.decode("utf-8", "replace")
    out = []
    for line in text.split("\r\n"):
        if line.startswith("DUE") or line.startswith("DTSTART"):
            out.append(line.split(":", 1)[0].split(";", 1)[0] + ":<time>")
        else:
            out.append(line)
    return "\n".join(out)


class T21Checker(base.Checker):
    def pair_export(self, addr, role, path):
        o = self.get("django", role, path)
        w = self.get("worker", role, path)
        self.compare(f"{addr} [{role or 'signed out'}]", o, w, norm_body=norm_export_ics)
        return o, w

    def mask_html(self, text):
        text = super().mask_html(text)
        text = re.sub(r"\bvtd_[A-Za-z0-9_-]+\b", "<VTD>", text)
        text = re.sub(r"\b[0-9a-f]{40}\b", "<APIKEY>", text)
        # Random new field option ids are not rendered; usernames are not rendered.
        return text

    def multipart(self, side, role, path, fields, file_field, filename, content, *, csrf="valid"):
        js = self.jars_for(role, with_csrf=(csrf != "nocookie"))
        jar = js[side]
        boundary = "----vtodoT21Boundary"
        parts = []
        token = jar.get("csrftoken") or TOKEN
        if csrf == "valid":
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="csrfmiddlewaretoken"\r\n\r\n{token}\r\n')
        elif csrf == "wrong":
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="csrfmiddlewaretoken"\r\n\r\n{base.WRONG}\r\n')
        for k, v in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n')
        if file_field:
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\nContent-Type: text/calendar\r\n\r\n{content}\r\n')
        parts.append(f"--{boundary}--\r\n")
        body = "".join(parts)
        port = self.pair.servers.django_port if side == "django" else self.pair.servers.worker_port
        resp = base.fetch(port, path, cookie=jar.header(), headers={"content-type": f"multipart/form-data; boundary={boundary}"}, method="POST", body=body)
        jar.update(resp)
        return resp


def main():
    base.CHECKS = 0
    base.FAILS.clear()
    resend = FakeResend()
    try:
        with Pair(resend_url=resend.url) as pair:
            c = T21Checker(pair, resend)
            log(f"fixture: Django {pair.servers.django_port}, Worker {pair.servers.worker_port}")

            # --- GET addresses for all six roles (including slashless/redirecting ones) -----
            for addr, path in [
                ("/settings/", "/settings/"),
                ("/settings/board/", "/settings/board/"),
                ("/settings/api/", "/settings/api/"),
                ("/settings/calendar/", "/settings/calendar/"),
                ("/settings/import/", "/settings/import/"),
                ("/settings/api-token/", "/settings/api-token/"),
            ]:
                for _rl, role in ROLES:
                    c.pair_get(addr, role, path)
            for _rl, role in ROLES:
                c.pair_export("/settings/export.ics", role, "/settings/export.ics")
            # Signed-in GET of POST-only endpoints: login redirect for signed out, 405 for others.
            for addr in ["/settings/api-token/regenerate/", "/settings/fields/", "/settings/fields/preset/",
                         "/settings/agents/create/", "/settings/fields/15/move/", "/settings/fields/15/delete/",
                         "/settings/saved-views/30/delete/", "/settings/statuses/17/color/",
                         "/settings/devices/700/revoke/", "/settings/apps/710/revoke/"]:
                for _rl, role in ROLES:
                    c.pair_get(addr, role, addr)
            c.check_sessions("after GET addresses")

            # --- profile update ------------------------------------------------------------
            for _rl, role in ROLES:
                for csrf in ("missing", "wrong", "short", "nocookie"):
                    c.pair_post("/settings/", role, "/settings/", {"display_name": "Grace", "timezone": "UTC"}, csrf=csrf)
            for _rl, role in ROLES:
                c.pair_post("/settings/", role, "/settings/", {"display_name": "Grace", "timezone": "UTC"}, csrf="valid", hx=True)
                c.pair_get("/settings/", role, "/settings/")
                c.pair_get("/settings/", role, "/settings/", hx=True)
            # real profile changes: owner changes timezone + display, member clears name, etc.
            c.pair_post("/settings/", "owner", "/settings/", {"display_name": "Grace Hopper", "timezone": "Europe/Paris"}, label="/settings/ [owner] save")
            c.pair_get("/settings/", "owner", "/settings/")
            c.pair_post("/settings/", "owner", "/settings/", {"display_name": "Grace Hopper", "timezone": "Not/AZone"}, label="/settings/ [owner] bad timezone")
            c.pair_get("/settings/", "owner", "/settings/")
            c.pair_post("/settings/", "member", "/settings/", {"display_name": "  ", "timezone": ""}, label="/settings/ [member] clear name/no tz")
            c.pair_get("/settings/", "member", "/settings/")
            c.pair_post("/settings/", "viewer", "/settings/", {"display_name": "Zoë Updated", "timezone": "Asia/Tokyo"}, label="/settings/ [viewer] save")
            c.pair_get("/settings/", "viewer", "/settings/")
            c.pair_post("/settings/", "outsider", "/settings/", {"display_name": "Sam", "timezone": "Pacific/Honolulu"}, label="/settings/ [outsider] save")
            c.pair_post("/settings/", "agent", "/settings/", {"display_name": "Aaron's Helper", "timezone": "America/Denver"}, label="/settings/ [agent] save")
            c.check_sessions("after profile")
            c.compare_tables("after profile")

            # --- API token endpoints --------------------------------------------------------
            for _rl, role in ROLES:
                for csrf in ("missing", "wrong", "short", "nocookie"):
                    c.pair_post("/settings/api-token/regenerate/", role, "/settings/api-token/regenerate/", {}, csrf=csrf)
            for _rl, role in ROLES:
                c.pair_post("/settings/api-token/regenerate/", role, "/settings/api-token/regenerate/", {}, csrf="valid", hx=True)
                c.pair_get("/settings/api-token/", role, "/settings/api-token/")
            # regenerate once without HX for owner, then check page shows the latest token
            c.pair_post("/settings/api-token/regenerate/", "owner", "/settings/api-token/regenerate/", {}, label="/settings/api-token/regenerate/ [owner]")
            c.pair_get("/settings/api-token/", "owner", "/settings/api-token/")
            c.check_sessions("after api token")
            c.compare_tables("after api token")

            # --- agents --------------------------------------------------------------------
            for _rl, role in ROLES:
                for csrf in ("missing", "wrong", "short", "nocookie"):
                    c.pair_post("/settings/agents/create/", role, "/settings/agents/create/", {"name": "Coder"}, csrf=csrf)
            for _rl, role in ROLES:
                c.pair_post("/settings/agents/create/", role, "/settings/agents/create/", {"name": "Coder"}, csrf="valid", hx=True)
                c.pair_get("/settings/api/", role, "/settings/api/")
            # owner creates a real agent, sees token once; then rename, reissue, delete attempts.
            c.pair_post("/settings/agents/create/", "owner", "/settings/agents/create/", {"name": "Coder"}, label="/settings/agents/create/ [owner] valid Coder")
            c.pair_get("/settings/api/", "owner", "/settings/api/")
            c.pair_post("/settings/agents/create/", "owner", "/settings/agents/create/", {"name": "  "}, label="/settings/agents/create/ [owner] blank")
            c.pair_post("/settings/agents/create/", "owner", "/settings/agents/create/", {"name": "x" * 300}, label="/settings/agents/create/ [owner] too long")
            c.pair_post("/settings/agents/create/", "owner", "/settings/agents/create/", {"name": "Renamed Later"}, label="/settings/agents/create/ [owner] second")
            c.pair_post("/settings/agents/create/", "agent", "/settings/agents/create/", {"name": "Child"}, label="/settings/agents/create/ [agent] cannot")
            # find newest owner agent id from postgres? known max id 5 -> 6 and 7; but member create in loop made 6? Loop roles created one each for owner, member, viewer, outsider, agent? Agent cannot create; signedout no. So ids: owner=6, member=7, viewer=8, outsider=9; then owner valid creates 10, second creates 11. Use 10/11 for owner.
            for pk in (10, 6, 9999):
                c.pair_post(f"/settings/agents/{pk}/rename/", "owner", f"/settings/agents/{pk}/rename/", {"name": "Brush"}, label=f"/settings/agents/{pk}/rename/ [owner]")
                c.pair_post(f"/settings/agents/{pk}/rename/", "member", f"/settings/agents/{pk}/rename/", {"name": "Mine"}, label=f"/settings/agents/{pk}/rename/ [member]")
                c.pair_post(f"/settings/agents/{pk}/token/", "owner", f"/settings/agents/{pk}/token/", {}, label=f"/settings/agents/{pk}/token/ [owner]")
                c.pair_post(f"/settings/agents/{pk}/token/", "member", f"/settings/agents/{pk}/token/", {}, label=f"/settings/agents/{pk}/token/ [member]")
            c.pair_post("/settings/agents/10/rename/", "owner", "/settings/agents/10/rename/", {"name": "  "}, label="/settings/agents/10/rename/ [owner] blank")
            c.pair_post("/settings/agents/10/rename/", "owner", "/settings/agents/10/rename/", {"name": "x" * 300}, label="/settings/agents/10/rename/ [owner] long")
            c.pair_post("/settings/agents/10/rename/", "owner", "/settings/agents/10/rename/", {"name": "  Brush  "}, label="/settings/agents/10/rename/ [owner] trim")
            c.pair_post("/settings/agents/6/delete/", "member", "/settings/agents/6/delete/", {}, label="/settings/agents/6/delete/ [member] other's")
            c.pair_post("/settings/agents/11/delete/", "owner", "/settings/agents/11/delete/", {}, label="/settings/agents/11/delete/ [owner] own")
            c.pair_post("/settings/agents/9999/token/", "owner", "/settings/agents/9999/token/", {}, label="/settings/agents/9999/token/ [owner] nonexistent")
            c.pair_get("/settings/api/", "owner", "/settings/api/")
            c.check_sessions("after agents")
            c.compare_tables("after agents")

            # --- device tokens revoke -------------------------------------------------------
            for _rl, role in ROLES:
                for csrf in ("missing", "wrong", "short", "nocookie"):
                    c.pair_post("/settings/devices/700/revoke/", role, "/settings/devices/700/revoke/", {}, csrf=csrf)
            for _rl, role in ROLES:
                c.pair_post("/settings/devices/9999/revoke/", role, "/settings/devices/9999/revoke/", {}, label=f"/settings/devices/9999/revoke/ [{role or 'signed out'}]")
            c.pair_post("/settings/devices/700/revoke/", "member", "/settings/devices/700/revoke/", {}, label="/settings/devices/700/revoke/ [member] other's")
            c.pair_post("/settings/devices/700/revoke/", "owner", "/settings/devices/700/revoke/", {}, label="/settings/devices/700/revoke/ [owner]")
            c.pair_post("/settings/devices/702/revoke/", "member", "/settings/devices/702/revoke/", {}, hx=True, label="/settings/devices/702/revoke/ [member] hx")
            c.pair_get("/settings/", "owner", "/settings/")
            c.pair_get("/settings/", "member", "/settings/")
            c.check_sessions("after devices")
            c.compare_tables("after devices")

            # --- OAuth apps revoke ----------------------------------------------------------
            for _rl, role in ROLES:
                for csrf in ("missing", "wrong", "short", "nocookie"):
                    c.pair_post("/settings/apps/710/revoke/", role, "/settings/apps/710/revoke/", {}, csrf=csrf)
            for _rl, role in ROLES:
                c.pair_post("/settings/apps/9999/revoke/", role, "/settings/apps/9999/revoke/", {}, label=f"/settings/apps/9999/revoke/ [{role or 'signed out'}]")
            c.pair_post("/settings/apps/710/revoke/", "member", "/settings/apps/710/revoke/", {}, label="/settings/apps/710/revoke/ [member] other's")
            c.pair_post("/settings/apps/710/revoke/", "owner", "/settings/apps/710/revoke/", {}, label="/settings/apps/710/revoke/ [owner]")
            c.pair_get("/settings/", "owner", "/settings/")
            c.pair_get("/settings/", "member", "/settings/")
            c.check_sessions("after apps")
            c.compare_tables("after apps")

            # --- status colour --------------------------------------------------------------
            for _rl, role in ROLES:
                for csrf in ("missing", "wrong", "short", "nocookie"):
                    c.pair_post("/settings/statuses/17/color/", role, "/settings/statuses/17/color/", {"color": "#aabbcc"}, csrf=csrf)
            for _rl, role in ROLES:
                c.pair_post("/settings/statuses/17/color/", role, "/settings/statuses/17/color/", {"color": "#aabbcc"}, label=f"/settings/statuses/17/color/ [{role or 'signed out'}]")
            c.pair_post("/settings/statuses/17/color/", "owner", "/settings/statuses/17/color/", {"color": "#ff00ff"}, hx=True, label="/settings/statuses/17/color/ [owner] hx")
            c.pair_post("/settings/statuses/17/color/", "owner", "/settings/statuses/17/color/", {"color": ""}, label="/settings/statuses/17/color/ [owner] clear")
            c.pair_post("/settings/statuses/17/color/", "owner", "/settings/statuses/17/color/", {"color": "not-a-color"}, label="/settings/statuses/17/color/ [owner] invalid")
            c.pair_post("/settings/statuses/17/color/", "owner", "/settings/statuses/17/color/", {"color": "#12345678"}, label="/settings/statuses/17/color/ [owner] 8 hex")
            c.pair_post("/settings/statuses/1/color/", "owner", "/settings/statuses/1/color/", {"color": "#aabbcc"}, label="/settings/statuses/1/color/ [owner] another workspace")
            c.pair_post("/settings/statuses/9999/color/", "owner", "/settings/statuses/9999/color/", {"color": "#aabbcc"}, label="/settings/statuses/9999/color/ [owner] missing")
            c.pair_get("/settings/board/", "owner", "/settings/board/")
            c.pair_get("/settings/board/", "member", "/settings/board/")
            c.check_sessions("after statuses")
            c.compare_tables("after statuses")

            # --- saved views delete ---------------------------------------------------------
            for _rl, role in ROLES:
                for csrf in ("missing", "wrong", "short", "nocookie"):
                    c.pair_post("/settings/saved-views/30/delete/", role, "/settings/saved-views/30/delete/", {}, csrf=csrf)
            for _rl, role in ROLES:
                c.pair_post("/settings/saved-views/31/delete/", role, "/settings/saved-views/31/delete/", {}, label=f"/settings/saved-views/31/delete/ [{role or 'signed out'}]")
            c.pair_post("/settings/saved-views/30/delete/", "owner", "/settings/saved-views/30/delete/", {}, label="/settings/saved-views/30/delete/ [owner]")
            c.pair_post("/settings/saved-views/30/delete/", "owner", "/settings/saved-views/30/delete/", {}, label="/settings/saved-views/30/delete/ [owner] again")
            c.pair_post("/settings/saved-views/32/delete/", "owner", "/settings/saved-views/32/delete/", {}, label="/settings/saved-views/32/delete/ [owner] other board")
            c.pair_get("/settings/board/", "owner", "/settings/board/")
            c.pair_get("/settings/board/", "member", "/settings/board/")
            c.check_sessions("after saved views")
            c.compare_tables("after saved views")

            # --- fields ---------------------------------------------------------------------
            for _rl, role in ROLES:
                for csrf in ("missing", "wrong", "short", "nocookie"):
                    c.pair_post("/settings/fields/", role, "/settings/fields/", {"name": "Effort", "kind": "select", "options": "Low, High"}, csrf=csrf)
            for _rl, role in ROLES:
                c.pair_post("/settings/fields/", role, "/settings/fields/", {"name": "Effort", "kind": "select", "options": "Low, High"}, label=f"/settings/fields/ [{role or 'signed out'}]")
            c.pair_post("/settings/fields/", "owner", "/settings/fields/", {"name": "Effort", "kind": "select", "options": "Low, High", "ask_reason": "1"}, hx=True, label="/settings/fields/ [owner] create")
            c.pair_post("/settings/fields/", "owner", "/settings/fields/", {"name": "Multi & part + é", "kind": "select", "options": "Low, High", "__multipart__": "1"}, hx=True, label="/settings/fields/ [owner] create multipart")
            # duplicate, blank, long, bad kind, no option
            c.pair_post("/settings/fields/", "owner", "/settings/fields/", {"name": "effort", "kind": "text"}, label="/settings/fields/ [owner] duplicate")
            c.pair_post("/settings/fields/", "owner", "/settings/fields/", {"name": "  ", "kind": "text"}, label="/settings/fields/ [owner] blank")
            c.pair_post("/settings/fields/", "owner", "/settings/fields/", {"name": "x" * 61, "kind": "text"}, label="/settings/fields/ [owner] long")
            c.pair_post("/settings/fields/", "owner", "/settings/fields/", {"name": "BadKind", "kind": "wat"}, label="/settings/fields/ [owner] bad kind")
            c.pair_post("/settings/fields/", "owner", "/settings/fields/", {"name": "NoOpts", "kind": "select", "options": " , "}, label="/settings/fields/ [owner] no options")
            # update select field id 10 (Priority): rename, change options removing an option used on tasks, toggle ask_reason.
            for _rl, role in ROLES:
                for csrf in ("missing", "wrong", "short", "nocookie"):
                    c.pair_post("/settings/fields/10/", role, "/settings/fields/10/", {"name": "Priority", "options": "Critical, Normal, Low", "ask_reason": "1"}, csrf=csrf)
            for _rl, role in ROLES:
                c.pair_post("/settings/fields/10/", role, "/settings/fields/10/", {"name": "Priority", "options": "Critical, Normal, Low"}, label=f"/settings/fields/10/ [{role or 'signed out'}]")
            c.pair_post("/settings/fields/10/", "owner", "/settings/fields/10/", {"name": "Priority!", "options": "Critical, Normal, Urgent", "ask_reason": "1"}, label="/settings/fields/10/ [owner] update")
            c.pair_post("/settings/fields/10/", "owner", "/settings/fields/10/", {"name": "Priority!"}, label="/settings/fields/10/ [owner] no options keep")
            c.pair_post("/settings/fields/10/", "owner", "/settings/fields/10/", {"options": "Critical, Normal"}, label="/settings/fields/10/ [owner] missing name keeps")
            c.pair_post("/settings/fields/10/", "owner", "/settings/fields/10/", {"name": "Priority!", "options": ""}, label="/settings/fields/10/ [owner] empty options error")
            c.pair_post("/settings/fields/10/", "owner", "/settings/fields/10/", {"name": "Priority!", "options": "Critical, Normal, Urgent"}, label="/settings/fields/10/ [owner] restore options")
            c.pair_post("/settings/fields/11/", "owner", "/settings/fields/11/", {"name": "Size", "options": "should be ignored"}, label="/settings/fields/11/ [owner] non-select options ignored")
            c.pair_post("/settings/fields/9999/", "owner", "/settings/fields/9999/", {"name": "Nope"}, label="/settings/fields/9999/ [owner] missing")
            c.pair_post("/settings/fields/9999/", "owner", "/settings/fields/9999/", {"name": "Nope"}, label="/settings/fields/9999/ [owner] missing")
            # move
            c.pair_post("/settings/fields/11/move/", "owner", "/settings/fields/11/move/", {"direction": "up"}, hx=True, label="/settings/fields/11/move/ [owner] up")
            c.pair_post("/settings/fields/11/move/", "owner", "/settings/fields/11/move/", {"direction": "down"}, label="/settings/fields/11/move/ [owner] down")
            c.pair_post("/settings/fields/9999/move/", "owner", "/settings/fields/9999/move/", {"direction": "up"}, label="/settings/fields/9999/move/ [owner] missing")
            c.pair_post("/settings/fields/11/move/", "member", "/settings/fields/11/move/", {"direction": "up"}, label="/settings/fields/11/move/ [member] forbidden")
            # preset
            c.pair_post("/settings/fields/preset/", "owner", "/settings/fields/preset/", {"preset": "planning"}, hx=True, label="/settings/fields/preset/ [owner] planning")
            c.pair_post("/settings/fields/preset/", "owner", "/settings/fields/preset/", {"preset": "planning"}, label="/settings/fields/preset/ [owner] planning again")
            c.pair_post("/settings/fields/preset/", "owner", "/settings/fields/preset/", {"preset": "nope"}, label="/settings/fields/preset/ [owner] bad")
            c.pair_post("/settings/fields/preset/", "member", "/settings/fields/preset/", {"preset": "household"}, label="/settings/fields/preset/ [member] forbidden")
            c.pair_post("/settings/fields/preset/", "owner", "/settings/fields/preset/", {"preset": "household"}, label="/settings/fields/preset/ [owner] household")
            # delete fields: delete a created field and an existing field with task values
            c.pair_post("/settings/fields/16/delete/", "owner", "/settings/fields/16/delete/", {}, label="/settings/fields/16/delete/ [owner]")
            c.pair_post("/settings/fields/16/delete/", "owner", "/settings/fields/16/delete/", {}, label="/settings/fields/16/delete/ [owner] again")
            c.pair_post("/settings/fields/16/delete/", "member", "/settings/fields/16/delete/", {}, label="/settings/fields/16/delete/ [member] forbidden")
            c.pair_post("/settings/fields/17/delete/", "owner", "/settings/fields/17/delete/", {}, label="/settings/fields/17/delete/ [owner] created field")
            c.pair_get("/settings/board/", "owner", "/settings/board/")
            c.pair_get("/settings/board/", "viewer", "/settings/board/")
            c.check_sessions("after fields")
            c.compare_tables("after fields")

            # --- import / export ------------------------------------------------------------
            # export.ics was checked per role above; also after owner profile timezone change.
            for _rl, role in ROLES:
                c.pair_export("/settings/export.ics", role, "/settings/export.ics")
            # anonymous POST to import -> CSRF/login; signed in viewer -> 403 before parsing
            for _rl, role in ROLES:
                for csrf in ("missing", "wrong", "short", "nocookie"):
                    c.pair_post("/settings/import/", role, "/settings/import/", {"confirm": "1", "ics": "x"}, csrf=csrf)
            for _rl, role in ROLES:
                c.pair_post("/settings/import/", role, "/settings/import/", {"confirm": "1", "ics": "x"}, label=f"/settings/import/ [{role or 'signed out'}] confirm bad ics")

            ics = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VTODO\r\nUID:t21-import-1\r\nSUMMARY:From a file\r\nEND:VTODO\r\nBEGIN:VTODO\r\nUID:t21-import-2\r\nSUMMARY:Gym\r\nRRULE:FREQ=MONTHLY\r\nEND:VTODO\r\nEND:VCALENDAR\r\n"

            def do_multipart(role, fields, file_field, filename, content, csrf="valid"):
                o = c.multipart("django", role, "/settings/import/", fields, file_field, filename, content, csrf=csrf)
                w = c.multipart("worker", role, "/settings/import/", fields, file_field, filename, content, csrf=csrf)
                c.compare(f"/settings/import/ [{role or 'signed out'}] multipart {filename}", o, w)
                return o, w

            do_multipart("owner", {}, "file", "tasks.ics", ics)
            c.compare_tables("after import preview")
            do_multipart("owner", {}, "file", "notes.txt", "hello")
            c.pair_get("/settings/board/", "owner", "/settings/board/")
            do_multipart("owner", {}, "file", "", "", csrf="missing")
            do_multipart("viewer", {}, "file", "tasks.ics", ics)
            do_multipart("member", {}, "file", "tasks.ics", ics)
            # confirm the owner preview (from the same text)
            c.pair_post("/settings/import/", "owner", "/settings/import/", {"confirm": "1", "ics": ics, "filename": "tasks.ics"}, label="/settings/import/ [owner] confirm import")
            c.pair_get("/settings/board/", "owner", "/settings/board/")
            c.pair_get("/settings/board/", "owner", "/settings/board/")
            # confirm again -> updates/skips
            c.pair_post("/settings/import/", "owner", "/settings/import/", {"confirm": "1", "ics": ics, "filename": "tasks.ics"}, label="/settings/import/ [owner] confirm again")
            c.pair_get("/settings/board/", "owner", "/settings/board/")
            c.check_sessions("after import/export")
            c.compare_tables("after import/export")

            # --- protected laptop admin commands (loader token; fail closed) ----------------
            def admin_call(path, body=None, token="test-loader-secret"):
                headers = {"content-type": "application/json"}
                if token:
                    headers["x-loader-token"] = token
                raw = json.dumps(body or {})
                return base.fetch(pair.servers.worker_port, path, headers=headers, method="POST", body=raw)

            # no token / wrong token fail closed; TEST_MODE=0/LOADER_TESTING=0 behavior is in check_routes.mjs.
            for path in ["/_load/admin/mapping-review", "/_load/admin/mapping-apply", "/_load/admin/link-account",
                         "/_load/admin/runjobs", "/_load/admin/tags-to-fields", "/_load/admin/move-verify"]:
                base.CHECKS += 1
                no = admin_call(path, {}, token="")
                bad = admin_call(path, {}, token="wrong-token")
                if no["status"] != 403 or bad["status"] != 403:
                    FAILS.append(f"admin command {path} auth: no={no['status']} wrong={bad['status']}")
                    log(f"FAIL admin command auth {path}: no={no['status']} wrong={bad['status']}")

            def admin_json(path, body):
                r = admin_call(path, body)
                base.CHECKS += 1
                if r["status"] != 200:
                    FAILS.append(f"admin {path}: status {r['status']} {r['body'][:200]!r}")
                    log(f"FAIL admin {path}: status {r['status']}")
                    return {}
                try:
                    return json.loads(r["body"])
                except Exception as exc:
                    FAILS.append(f"admin {path}: bad json {exc}")
                    log(f"debug admin bad json {path} body={r['body'][:200]!r}")
                    return {}

            rev = admin_json("/_load/admin/mapping-review", {})
            if rev.get("ok") is not True or not any(u.get("needs_manual_link") for u in rev.get("users", [])):
                FAILS.append(f"admin mapping-review: {rev}")
                log("FAIL admin mapping-review")
            else:
                log("ok   admin mapping-review")

            link = admin_json("/_load/admin/link-account", {"issuer": "https://id.example.test", "sub": "manual-5", "account": 5, "now": base.FIXED.isoformat().replace("+00:00", "Z")})
            if link.get("ok") is not True or link.get("applied") != 1:
                FAILS.append(f"admin link-account: {link}")
                log("FAIL admin link-account")
            else:
                log("ok   admin link-account manual no-email account")

            map_bad = admin_json("/_load/admin/mapping-apply", {"links": [{"issuer": "https://id.example.test", "sub": "x", "account": 9999}], "now": "2026-11-01T07:45:00Z"})
            if map_bad.get("ok") is not False or map_bad.get("error") != "mapping_user_missing":
                FAILS.append(f"admin mapping-apply bad: {map_bad}")
                log("FAIL admin mapping-apply refuses missing account")
            else:
                log("ok   admin mapping-apply refuses missing account")

            map_ok = admin_json("/_load/admin/mapping-apply", {"links": [{"issuer": "https://id.example.test", "sub": "manual-5", "account": 5}], "now": "2026-11-01T07:45:00Z"})
            if map_ok.get("ok") is not True:
                FAILS.append(f"admin mapping-apply idempotent: {map_ok}")
                log("FAIL admin mapping-apply idempotent")
            else:
                log("ok   admin mapping-apply idempotent")

            # add field-like tags to task 101 in BOTH stores, then compare Django's
            # management command with the protected Worker admin command (fields, tags,
            # updated_at AND exact activity rows + ids).
            r_sql = base.run(["docker", "exec", pair.pg_name, "psql", "-U", "postgres", "-d", "vtodo", "-v", "ON_ERROR_STOP=1", "-c",
                              "UPDATE tasks_task SET tags = '[\"priority-critical\",\"size-m\"]'::jsonb WHERE id = 101"])
            if r_sql.returncode:
                raise RuntimeError(r_sql.stderr)
            ms, mv = base.worker_post(f"http://127.0.0.1:{pair.servers.worker_port}", "test-loader-secret", "/_load/test/migration", {
                "migrations": json.dumps([{"version": 990201, "name": "t21_tags", "statements": ["DELETE FROM auth_account_links", "UPDATE tasks_task SET tags='[\"priority-critical\",\"size-m\"]' WHERE id=101"]}])
            })
            if ms != 200:
                raise RuntimeError(f"worker tags seed migration failed: {ms} {mv}")
            dry = admin_json("/_load/admin/tags-to-fields", {"workspace": 14, "apply": False, "remove_tags": False, "now": "2026-11-01T07:45:00Z"})
            if dry.get("ok") is not True or dry.get("changed_tasks") != 1:
                FAILS.append(f"admin tags-to-fields dry: {dry}")
                log("FAIL admin tags-to-fields dry")
            else:
                log("ok   admin tags-to-fields dry run")
            # Django management command in a frozen-clock subprocess
            dj_script = """
import os, datetime, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'pages_settings')
django.setup()
from django.utils import timezone
FIXED = datetime.datetime.fromtimestamp(int(os.environ['FIXED_NOW_MS']) / 1000, datetime.timezone.utc)
timezone.now = lambda: FIXED
from django.core.management import call_command
call_command('tags_to_fields', workspace=14, apply=True, remove_tags=True, verbosity=0)
"""
            r_cmd = base.run([base.VENV_PY, "-c", dj_script], cwd=base.APP, env=pair.db_env)
            if r_cmd.returncode:
                FAILS.append(f"django tags_to_fields command failed: {r_cmd.stderr[-500:]}")
                log("FAIL django tags_to_fields command")
            applied = admin_json("/_load/admin/tags-to-fields", {"workspace": 14, "apply": True, "remove_tags": True, "now": "2026-11-01T07:45:00Z"})
            if applied.get("ok") is not True or applied.get("changed_tasks") != 1:
                FAILS.append(f"admin tags-to-fields apply: {applied}")
                log("FAIL admin tags-to-fields apply")
            else:
                log("ok   admin tags-to-fields apply + remove tags")
            c.compare_tables("after tags_to_fields (activity rows + ids)")

            jobs = admin_json("/_load/admin/runjobs", {"action": "purge", "nowMs": base.FIXED_MS})
            if jobs.get("ok") is not True or "jobs" not in jobs:
                FAILS.append(f"admin runjobs: {jobs}")
                log("FAIL admin runjobs")
            else:
                log("ok   admin runjobs")
            verify = admin_json("/_load/admin/move-verify", {})
            if verify.get("ok") is not True or verify.get("tables") != 45:
                FAILS.append(f"admin move-verify: {verify}")
                log("FAIL admin move-verify")
            else:
                log("ok   admin move-verify integrity/counts")

            # BUGS #6 (documented allowed fix): over-255 display name must not 500 on PostgreSQL.
            wx = c.post("worker", "owner", "/settings/", {"display_name": "x" * 300, "timezone": "Europe/Paris"})
            base.CHECKS += 1
            if wx["status"] != 302:
                FAILS.append(f"BUGS#6 long display name: worker status {wx['status']}")
                log(f"FAIL BUGS#6 long display name status={wx['status']}")
            else:
                log("ALLOWED BUGS#6 difference: Django reference 500s on >255 display name; Worker 302 with error message")

            log("")
            log(f"T21 responses compared: {base.CHECKS - c.session_checks - sum(1 for _ in range(0))}; sessions checks: {c.session_checks}; table checkpoints: {c.table_reports}")
            if FAILS:
                log(f"FAIL ({len(FAILS)} problems)")
                for f in FAILS[:120]:
                    log("  - " + f)
                return 1
            log("ALL T21 CHECKS PASSED")
            return 0
    finally:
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
