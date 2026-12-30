#!/usr/bin/env python3
"""Compare My work and Calendar (and the task panel's actions made on them) against Django.

Uses check_actions.py's harness (same throwaway Postgres, servers, header/HTML/session/table
comparison) with seed_t20.py's extra rows and the cases below.

  python3 worker/dev/check_t20.py [--no-build] [--only TEXT]...

A case with "django_reference" is for a documented Django bug: Django must answer the case
itself with a 500, and the Worker must then answer exactly what Django answers for the
reference request. Nothing is left uncompared.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_actions as ca  # noqa: E402

CASES = []
ROLES = ("owner", "member", "viewer", "outsider", "agent", None)
CAL = "http://127.0.0.1/calendar/"
MW = "http://127.0.0.1/my-work/"


def case(name, method, path, role="owner", **kw):
    d = {"name": name, "method": method, "path": path, "role": role}
    d.update(kw)
    CASES.append(d)


def get(name, path, role="owner", **kw):
    case(name, "GET", path, role, **kw)


def post(name, path, role="owner", form=(), **kw):
    case(name, "POST", path, role, form=list(form), **kw)


# ---------------------------------------------------------------- pages, everyone
for role in ROLES:
    get(f"mywork-{role}", "/my-work/", role)
    get(f"later-{role}", "/my-work/later/", role)
    get(f"calendar-{role}", "/calendar/", role)
    get(f"calendar-everyone-{role}", "/calendar/?everyone=1", role)
    get(f"undated-{role}", "/calendar/undated/", role)
    get(f"undated-everyone-{role}", "/calendar/undated/?everyone=1", role)
for role in ("owner", "member", None):
    case(f"mywork-head-{role}", "HEAD", "/my-work/", role)
    case(f"calendar-head-{role}", "HEAD", "/calendar/", role)
    post(f"mywork-post-405-{role}", "/my-work/", role)
    post(f"calendar-post-405-{role}", "/calendar/", role)
    post(f"later-post-405-{role}", "/my-work/later/", role)
    post(f"undated-post-405-{role}", "/calendar/undated/", role)
    post(f"mywork-post-nocsrf-{role}", "/my-work/", role, csrf="no_cookie")
    get(f"complete-get-405-{role}", "/my-work/tasks/100/complete/", role)
    get(f"reschedule-get-405-{role}", "/calendar/tasks/100/reschedule/", role)
get("mywork-no-csrf-cookie", "/my-work/", csrf="no_cookie")
get("calendar-no-csrf-cookie", "/calendar/", csrf="no_cookie")
get("mywork-query-ignored", "/my-work/?q=x&page=2")
get("mywork-boosted", "/my-work/", **{"hx-request": True, "hx_current_url": CAL})

# ---------------------------------------------------------------- Later
for role in ("owner", "member", "outsider", "agent"):
    for page in ("1", "2", "3"):
        get(f"later-p{page}-{role}", f"/my-work/later/?page={page}", role)
for label, page in [("word", "abc"), ("zero", "0"), ("neg", "-1"), ("float", "1.5"), ("blank", ""), ("padded", "007"),
                    ("arabic", "%D9%A2"), ("two", "1&page=2"), ("big", "100000000")]:
    get(f"later-page-{label}", f"/my-work/later/?page={page}")
get("later-hx", "/my-work/later/", **{"hx-request": True, "hx_current_url": MW})
get("later-page-superscript", "/my-work/later/?page=%C2%B2", django_reference="/my-work/later/")
get("later-page-huge", "/my-work/later/?page=99999999999999999999", django_reference="/my-work/later/?page=100000000")

# ---------------------------------------------------------------- Calendar states
QUERIES = {
    "march": "year=2026&month=3",
    "march-everyone": "year=2026&month=3&everyone=1",
    "november-everyone": "year=2026&month=11&everyone=1",
    "october": "year=2026&month=10",
    "february": "year=2026&month=2",
    "leap": "year=2028&month=2",
    "december": "year=2026&month=12",
    "january": "year=2027&month=1&everyone=1",
    "ws10": "scope=ws%3A10",
    "ws10-p40": "scope=ws%3A10%3Ap%3A40",
    "ws14": "scope=ws:14",
    "ws14-inbox": "scope=ws:14:inbox&everyone=1",
    "ws14-p30": "scope=ws:14:p:30&everyone=1",
    "ws14-pmissing": "scope=ws:14:p:9999",
    "ws14-pother": "scope=ws:14:p:50&everyone=1",
    "ws14-pbad": "scope=ws:14:p:abc",
    "ws14-junk": "scope=ws:14:zzz:1:2&everyone=1",
    "ws15": "scope=ws:15&everyone=1",
    "ws999": "scope=ws:999&everyone=1",
    "ws13": "scope=ws:13&everyone=1",
    "nonsense": "scope=%3Cscript%3E&everyone=1",
    "everyone0": "everyone=0",
    "everyone-twice": "everyone=1&everyone=0",
    "scope-twice": "scope=ws:10&scope=ws:14",
    "month-only": "month=3",
    "year-only": "year=2025",
    "garbage": "year=nope&month=13",
    "month0": "year=2026&month=0",
    "spaced": "year=%202026%20&month=%2B3",
    "underscore": "year=2_026&month=1_1",
    "arabic": "year=%D9%A2%D9%A0%D9%A2%D9%A6&month=%D9%A3",
    "old": "year=1999&month=7",
    "year999": "year=999&month=5",
    "year2": "year=2&month=1",
    "far": "year=9999&month=11",
    "blank": "year=&month=&scope=&everyone=",
    "extra": "foo=bar&year=2026&month=3",
}
for label, q in QUERIES.items():
    for role in ("owner", "member"):
        get(f"cal-{label}-{role}", f"/calendar/?{q}", role)
for role in ("viewer", "outsider", "agent"):
    for label in ("march-everyone", "ws14-p30", "ws10", "ws15"):
        get(f"cal-{label}-{role}", f"/calendar/?{QUERIES[label]}", role)
for label, q in [("huge-year", "year=99999&month=1"), ("year0", "year=0&month=1"), ("neg-year", "year=-5&month=1"),
                 ("end", "year=9999&month=12"), ("start", "year=1&month=1")]:
    get(f"cal-{label}", f"/calendar/?{q}", django_reference="/calendar/")
get("cal-boost-keeps-current", "/calendar/", **{"hx-request": True, "hx_current_url": CAL + "?year=2026&month=3&everyone=1"})
get("cal-boost-ignores-own-query", "/calendar/?year=2026&month=3", **{"hx-request": True, "hx_current_url": MW})
get("cal-boost-first-value", "/calendar/", **{"hx-request": True, "hx_current_url": CAL + "?month=3&month=5&year=2026&scope="})
get("cal-boost-blank-current", "/calendar/?year=2026&month=3", headers={"hx-current-url": ""})

# ---------------------------------------------------------------- No due date
for role in ("owner", "member", "outsider", "agent", "viewer"):
    for page in ("1", "2"):
        get(f"undated-p{page}-{role}", f"/calendar/undated/?page={page}&everyone=1", role)
for label, q in [("ws10", "scope=ws%3A10"), ("ws10-p40", "scope=ws%3A10%3Ap%3A40"), ("ws14-inbox", "scope=ws:14:inbox&everyone=1"),
                 ("ws15", "scope=ws:15&everyone=1"), ("ws999", "scope=ws:999"), ("junk", "scope=%3Cb%3E&everyone=1&page=2"),
                 ("everyone0", "everyone=0&page=abc"), ("page9", "page=9"), ("scope-twice", "scope=ws:10&scope=ws:15&everyone=1")]:
    get(f"undated-{label}", f"/calendar/undated/?{q}")
get("undated-ignores-current-url", "/calendar/undated/?everyone=1", **{"hx-request": True, "hx_current_url": CAL + "?scope=ws:10"})

# ---------------------------------------------------------------- tick off on My work
HXMW = {"hx-request": True, "hx_current_url": MW, "hx_target": "task-row"}
for role in ROLES:
    post(f"complete-team-{role}", "/my-work/tasks/100/complete/", role, **HXMW)
    post(f"complete-personal-{role}", "/my-work/tasks/400/complete/", role, **HXMW)
    post(f"complete-garden-{role}", "/my-work/tasks/414/complete/", role, **HXMW)
    post(f"complete-missing-{role}", "/my-work/tasks/99999/complete/", role, **HXMW)
for label, pk in [("recurring-completion", 412), ("recurring-duedate", 413), ("recurring-weekly", 106), ("archived", 105),
                  ("done", 101), ("done-column", 409), ("claimed", 102), ("custom-done", 417), ("blocked", 420),
                  ("last-of-group", 405)]:
    post(f"complete-{label}", f"/my-work/tasks/{pk}/complete/", **HXMW)
post("complete-recurring-member", "/my-work/tasks/106/complete/", "member", **HXMW)
post("complete-recurring-agent", "/my-work/tasks/412/complete/", "agent", **HXMW)
post("complete-nohx", "/my-work/tasks/400/complete/")
post("complete-other-workspace-header", "/my-work/tasks/400/complete/", workspace_header=14, **HXMW)
post("complete-bad-workspace-header", "/my-work/tasks/400/complete/", workspace_header=999, allow_bug=["#18"], **HXMW)
for mode in ("no_cookie", "wrong", "no_token", "form"):
    post(f"complete-csrf-{mode}", "/my-work/tasks/400/complete/", csrf=mode, **HXMW)
post("complete-signedout-csrf", "/my-work/tasks/400/complete/", None, csrf="no_cookie")


# ---------------------------------------------------------------- drag on the Calendar
def hxcal(q=""):
    return {"hx-request": True, "hx_current_url": CAL + q, "hx_target": "task-list-content"}


for role in ROLES:
    post(f"drag-team-{role}", "/calendar/tasks/100/reschedule/", role, [("due_date", "2026-11-20")], **hxcal())
    post(f"drag-personal-{role}", "/calendar/tasks/400/reschedule/", role, [("due_date", "2026-11-20")], **hxcal("?everyone=1"))
    post(f"drag-garden-{role}", "/calendar/tasks/414/reschedule/", role, [("due_date", "2026-11-20")], **hxcal())
    post(f"drag-missing-{role}", "/calendar/tasks/99999/reschedule/", role, [("due_date", "2026-11-20")], **hxcal())
    post(f"drag-nodate-{role}", "/calendar/tasks/100/reschedule/", role, [("due_date", "")], **hxcal("?year=2026&month=11"))
for label, value in [("same", "2026-11-02"), ("dst-us", "2026-03-08"), ("dst-eu", "2026-03-29"), ("fall-back", "2026-11-01"),
                     ("leap", "2028-02-29"), ("spaces", "  2026-11-20 \t"), ("basic", "20261120"), ("week", "2026-W47-5"),
                     ("week-basic", "2026W475"), ("week-noday", "2026-W47"), ("year1", "0001-01-01"), ("year9999", "9999-12-31")]:
    post(f"drag-{label}", "/calendar/tasks/100/reschedule/", form=[("due_date", value)], **hxcal("?year=2026&month=11"))
for label, value in [("feb30", "2026-02-30"), ("word", "tomorrow"), ("slash", "11/20/2026"), ("short", "2026-1-2"),
                     ("time", "2026-11-20T10:00"), ("year0", "0000-01-01"), ("arabic", "\u0662\u0660\u0662\u0666-11-20"),
                     ("trail", "2026-11-20x"), ("week60", "2026-W60-1"), ("plus", "+2026-11-20")]:
    post(f"drag-bad-{label}", "/calendar/tasks/100/reschedule/", form=[("due_date", value)], **hxcal())
post("drag-no-field", "/calendar/tasks/100/reschedule/", **hxcal())
post("drag-two-values", "/calendar/tasks/100/reschedule/", form=[("due_date", "2026-11-20"), ("due_date", "2026-11-21")], **hxcal())
post("drag-bad-viewer", "/calendar/tasks/100/reschedule/", "viewer", [("due_date", "junk")], **hxcal())
post("drag-archived", "/calendar/tasks/105/reschedule/", form=[("due_date", "2026-11-20")], **hxcal())
post("drag-done", "/calendar/tasks/101/reschedule/", form=[("due_date", "2026-11-20")], **hxcal())
post("drag-undated-to-day", "/calendar/tasks/500/reschedule/", form=[("due_date", "2026-11-20")], **hxcal("?year=2026&month=11&scope=ws%3A10"))
post("drag-undated-to-nodate", "/calendar/tasks/501/reschedule/", form=[("due_date", "")], **hxcal())
post("drag-scope-state", "/calendar/tasks/400/reschedule/", form=[("due_date", "2027-01-05")], **hxcal("?year=2027&month=1&scope=ws%3A10&everyone=1"))
post("drag-nohx", "/calendar/tasks/100/reschedule/?year=2027&month=1&everyone=1", form=[("due_date", "2027-01-20")])
post("drag-garden-owner-member", "/calendar/tasks/415/reschedule/", "member", [("due_date", "2026-11-25")], **hxcal("?scope=ws:15"))
post("drag-bad-workspace-header", "/calendar/tasks/100/reschedule/", form=[("due_date", "2026-11-20")], workspace_header=999, allow_bug=["#18"], **hxcal("?year=2026&month=11"))
for mode in ("no_cookie", "wrong", "no_token", "form"):
    post(f"drag-csrf-{mode}", "/calendar/tasks/100/reschedule/", form=[("due_date", "2026-11-20")], csrf=mode, **hxcal())
case("drag-multipart", "POST", "/calendar/tasks/100/reschedule/", body=(
    "--xx\r\nContent-Disposition: form-data; name=\"due_date\"\r\n\r\n2026-11-20\r\n--xx--\r\n"),
    content_type="multipart/form-data; boundary=xx", **hxcal())


# ---------------------------------------------------------------- the panel on these pages
def on(page, target="task-panel-content"):
    return {"hx-request": True, "hx_current_url": page, "hx_target": target}


PAGES = {"mw": MW, "cal": CAL + "?year=2026&month=11"}
FORM = [("title", "Renamed <here>"), ("notes", "n"), ("due_date", "2026-11-12"), ("tags", "a, b"),
        ("recurrence_days", ""), ("recurrence_from", "completion")]
for pn, page in PAGES.items():
    for role in ("owner", "member", "viewer", "agent", None):
        get(f"{pn}-panel-create-{role}", "/board/tasks/panel/create/?due_date=2026-11-12", role, **on(page))
        post(f"{pn}-create-{role}", "/board/tasks/panel/create/", role, [("title", "New here"), ("due_date", "2026-11-12")], **on(page))
    get(f"{pn}-panel-create-nodate", "/board/tasks/panel/create/", **on(page))
    post(f"{pn}-create-notitle", "/board/tasks/panel/create/", form=[("title", "  ")], **on(page))
    post(f"{pn}-create-badproject", "/board/tasks/panel/create/", form=[("title", "x"), ("project", "99999")], **on(page))
    post(f"{pn}-create-inbox", "/board/tasks/panel/create/", form=[("title", "Inbox new"), ("project", "")], **on(page))
    get(f"{pn}-panel-own", "/board/tasks/400/panel/", workspace_header=10, **on(page))
    get(f"{pn}-panel-garden-viewer", "/board/tasks/414/panel/", workspace_header=15, **on(page))
    get(f"{pn}-panel-stranger", "/board/tasks/400/panel/", "member", workspace_header=10, **on(page))
    post(f"{pn}-update", "/board/tasks/400/panel/update/", form=FORM, workspace_header=10, **on(page))
    post(f"{pn}-update-active", "/board/tasks/100/panel/update/", "member", FORM, **on(page))
    post(f"{pn}-update-viewer", "/board/tasks/414/panel/update/", form=FORM, workspace_header=15, **on(page))
    post(f"{pn}-move-panel", "/board/tasks/400/move/", form=[("new_status", "in_progress")], workspace_header=10, **on(page))
    post(f"{pn}-move-done", "/board/tasks/412/move/", form=[("new_status", "done")], workspace_header=10, **on(page))
    post(f"{pn}-move-nopanel", "/board/tasks/100/move/", form=[("new_status", "done")], **on(page, "body"))
    post(f"{pn}-move-bad", "/board/tasks/400/move/", form=[("new_status", "nope")], workspace_header=10, **on(page))
    post(f"{pn}-delete", "/board/tasks/400/delete/", workspace_header=10, **on(page))
    post(f"{pn}-delete-active", "/board/tasks/100/delete/", "member", **on(page))
    post(f"{pn}-dep-add", "/board/tasks/400/dependencies/", form=[("op", "add"), ("direction", "blocked_by"), ("task", "#402")], workspace_header=10, **on(page))
    post(f"{pn}-dep-remove", "/board/tasks/700/dependencies/", form=[("op", "remove"), ("direction", "blocked_by"), ("task", "400")], workspace_header=10, **on(page))
    post(f"{pn}-dep-error", "/board/tasks/400/dependencies/", form=[("task", "nothing like this")], workspace_header=10, **on(page))
    post(f"{pn}-comment", "/board/tasks/400/comments/", form=[("body", "noted **here**")], workspace_header=10, **on(page, "task-comments"))


def main():
    ca.CASES = CASES
    ca.EXTRA_SEEDS = [os.path.join(HERE, "seed_t20.py")]
    ca.WORK = Path(os.environ.get("VTODO_CHECK_WORK", f"{os.environ.get('VTODO_TMP', '/tmp/opencode')}/vtodo-t20-check"))
    ca.PG_PREFIX = "vtodo-t20-pg"
    return ca.main()


if __name__ == "__main__":
    raise SystemExit(main())
