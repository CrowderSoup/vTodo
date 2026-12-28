#!/usr/bin/env python3
"""Every address leads somewhere, compared with Django on the same made-up rows.

1. Every pattern of Django's own URL resolver (read from the resolver, not from a list) is asked
   on both sides with ids that exist: GET, and POST without a form token. The answers' status is
   the same, and at least one of them proves there is a route. What went on purpose is in GONE.
2. All pages are walked as every person and signed out: every href, form, hx-*, src and data-*
   address on every page and HTMX partial has a route. Whatever answers 404 is asked of Django.
3. The addresses the browser scripts name.

Run: python3 worker/dev/check_links.py [--no-build] [--show]
"""
from __future__ import annotations

import html.parser
import json
import os
import re
import subprocess
import sys
import urllib.parse
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_projects as cpr  # noqa: E402  (the fake vUpload)
from pair_fixture import Pair, ROOT, APP, VENV_PY, FIXED_SEC, fetch, log, run  # noqa: E402

PER_SHAPE = 3  # how many addresses of one shape are asked per person
# Taken away on purpose: 404 on the Worker (port/PAGES.md, RULES.md).
GONE = [
    (r"^/accounts/", "Google and Pocket ID sign-in pages go, everyone signs in with Antigen"),
    (r"^/o/applications/", "decided 2026-12-26: vTodo's /o/applications/* goes"),
    (r"^/__debug__/", "Django's debug toolbar"),
]
# Another status on purpose. Reported, and an error when it isn't needed any more.
OTHER = {
    ("POST", "/api/v1/auth/google/"): (500, 503, "no Google client in this test: Django breaks, the Worker says it isn't there"),
}
# Django has these routes and answers 404 itself, as does the Worker: no OpenID Connect, and the
# device pages of the OAuth package need a grant of their own.
NEVER = r"jwks\.json|openid-configuration|/o/logout/|/o/userinfo/|device-confirm|device-grant-status"
OPENER = re.compile(r"^/(workspaces|projects)/\d+/")
ROLES = ["owner", "member", "viewer", "outsider", "agent", None]

RESOLVER = r'''
import json
import django
django.setup()
from django.urls import get_resolver
from django.urls.resolvers import URLResolver
def walk(ps, pre=""):
    for p in ps:
        s = pre + str(p.pattern)
        if isinstance(p, URLResolver): yield from walk(p.url_patterns, s)
        else: yield "/" + s
print(json.dumps(sorted(set(walk(get_resolver().url_patterns)))))
'''

fails = []
checks = 0


def check(ok, msg):
    global checks
    checks += 1
    if not ok:
        fails.append(msg)
        log(f"FAIL {msg}")


class Page(html.parser.HTMLParser):
    """(method, address) of everything on a page that leads somewhere."""

    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base, self.out = base, []

    def add(self, method, raw):
        if raw is None or raw.startswith(("#", "data:", "mailto:", "javascript:", "blob:")):
            return
        u = urllib.parse.urlsplit(urllib.parse.urljoin("http://site" + self.base, raw))
        if u.netloc == "site":
            self.out.append((method, u.path + ("?" + u.query if u.query else "")))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and (a.get("action") or a.get("method")):
            self.add((a.get("method") or "get").upper(), a.get("action") or self.base)
        elif tag != "form" and "href" in a:
            self.add("GET", a["href"])
        self.add("GET", a.get("src"))
        self.add("POST", a.get("formaction"))
        for k, v in a.items():
            m = re.match(r"^(?:data-)?hx-(get|post|put|patch|delete)$", k)
            if m:
                self.add(m[1].upper(), v or self.base)
            elif re.match(r"^data-.*(url|href|src|action)$", k) and v and v.startswith("/"):
                self.add("POST" if re.search(r"start|finish", k) else "GET", v)

    handle_startendtag = handle_starttag


def shape(url):
    p = urllib.parse.urlsplit(url)
    keys = "&".join(sorted({k for k, _ in urllib.parse.parse_qsl(p.query, keep_blank_values=True)}))
    return re.sub(r"/[0-9a-f-]{36}(?=/|$)", "/<uuid>", re.sub(r"/\d+(?=/|$)", "/<n>", p.path)) + ("?" + keys if keys else "")


class Sides:
    def __init__(self, pair):
        self.pair = pair

    def ask(self, side, role, method, url, headers=None, body=None, token=False):
        port = self.pair.servers.django_port if side == "django" else self.pair.servers.worker_port
        jar = self.pair.cookiejar(role, side)
        h = dict(headers or {})
        if method != "GET":
            body = body if body is not None else ""
            h.setdefault("content-type", "application/x-www-form-urlencoded")
            h.setdefault("origin", f"http://127.0.0.1:{port}")
        cookie = jar.header() or ""
        if token:
            secret = "k" * 32
            cookie = "; ".join([c for c in cookie.split("; ") if c and not c.startswith("csrftoken=")] + [f"csrftoken={secret}"])
            h["x-csrftoken"] = secret
        r = fetch(port, urllib.parse.quote(url, safe="/?&=%:+,~@!$'()*;-._"), cookie or None, h, method, body)
        hs = {k.lower(): v for k, v in r["headers"]}
        return r["status"], hs, r["body"]


def one(pair, sql):
    r = run(["docker", "exec", pair.pg_name, "psql", "-U", "postgres", "-d", "vtodo", "-t", "-A", "-c", sql])
    if r.returncode:
        raise RuntimeError(r.stderr)
    value = r.stdout.strip().split("\n")[0]
    if not value:
        raise RuntimeError(f"the made-up data has no row for: {sql}")
    return value


def resolver_addresses(pair):
    r = subprocess.run([VENV_PY, "-c", RESOLVER], cwd=APP, env=pair.db_env, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr[-2000:])
    return json.loads(r.stdout.strip().split("\n")[-1])


def fill(pattern, ids):
    p = re.sub(r"\\Z|\$|\^", "", pattern).replace("\\.", ".")
    p = p.replace("<drf_format_suffix:format>", ".json").replace(".(?P<format>[a-z0-9]+)/?", ".json").replace("/?", "/" if not p.endswith("configuration/?") else "")
    for prefix, key in ids["by_path"]:
        if p.startswith(prefix):
            for name, value in key.items():
                p = re.sub(r"\(\?P<%s>(?:\[[^\]]*\]|\\d|[^()])+\)" % name, value, p)
                p = re.sub(r"<(?:\w+:)?%s>" % name, value, p)
    return p


def main():
    show = "--show" in sys.argv
    if "--no-build" not in sys.argv:
        env = {**os.environ, "PATH": os.path.expanduser("~/.blood/bin") + os.pathsep + os.environ["PATH"]}
        r = run(["npm", "run", "build"], cwd=ROOT, env=env)
        if r.returncode:
            raise RuntimeError(r.stdout[-3000:] + r.stderr[-3000:])
    vups = {side: cpr.FakeVUpload() for side in ("django", "worker")}
    os.environ["VUPLOAD_URL"] = f"http://127.0.0.1:{vups['django'].port}"
    os.environ["VUPLOAD_APP_KEY"] = cpr.VUP_KEY
    os.environ["CHECK_VUPLOAD_FAKE_URL"] = f"http://127.0.0.1:{vups['worker'].port}"
    try:
        with Pair() as pair:
            walk(pair, Sides(pair), show)
    finally:
        for v in vups.values():
            v.stop()
    log(f"links: {checks} checks, {len(fails)} failed")
    return 1 if fails else 0


def walk(pair, sides, show):
    task = one(pair, "SELECT task_id FROM attachments_attachment WHERE workspace_id = 14 AND comment_id IS NULL ORDER BY id LIMIT 1")
    att = one(pair, f"SELECT id FROM attachments_attachment WHERE task_id = {task} ORDER BY id LIMIT 1")
    comment = one(pair, "SELECT c.id FROM tasks_taskcomment c JOIN tasks_task t ON t.id = c.task_id WHERE t.workspace_id = 14 ORDER BY c.id LIMIT 1")
    ctask = one(pair, f"SELECT task_id FROM tasks_taskcomment WHERE id = {comment}")
    project = one(pair, "SELECT id FROM tasks_project WHERE workspace_id = 14 AND NOT is_archived ORDER BY id LIMIT 1")
    saved = one(pair, "SELECT s.id FROM boards_savedfilter s JOIN boards_board b ON b.id = s.board_id WHERE b.workspace_id = 14 ORDER BY s.id LIMIT 1")
    member = one(pair, "SELECT id FROM workspaces_membership WHERE workspace_id = 14 AND role = 'viewer' LIMIT 1")
    agent = one(pair, "SELECT id FROM users_user WHERE kind = 'agent' AND parent_id = 1 ORDER BY id LIMIT 1")
    device = one(pair, "SELECT id FROM api_devicetoken WHERE user_id = 1 ORDER BY id LIMIT 1")
    status = one(pair, "SELECT id FROM tasks_taskstatus WHERE workspace_id = 14 ORDER BY id LIMIT 1")
    field = one(pair, "SELECT id FROM tasks_taskfield WHERE workspace_id = 14 ORDER BY id LIMIT 1")
    ids = {"by_path": [
        (f"/board/tasks/<int:pk>/comments/<int:comment_pk>", {"pk": ctask, "comment_pk": comment}),
        ("/board/tasks/", {"pk": task}), ("/board/filters/", {"pk": saved}), ("/board/lanes/", {"lane_key": "todo"}),
        ("/tasks/", {"pk": task, "attachment_pk": att}), ("/projects/", {"pk": project}), ("/my-work/", {"pk": task}), ("/calendar/", {"pk": task}),
        ("/workspaces/members/", {"pk": member}), ("/workspaces/", {"pk": "14"}),
        ("/settings/statuses/", {"pk": status}), ("/settings/fields/", {"pk": field}), ("/settings/saved-views/", {"pk": saved}),
        ("/settings/devices/", {"pk": device}), ("/settings/apps/", {"pk": "1"}), ("/settings/agents/", {"pk": agent}),
        ("/api/v1/tasks/", {"pk": task, "other_pk": "1"}), ("/api/v1/statuses/", {"slug": "todo"}), ("/api/v1/comments/", {"pk": comment}),
        ("/api/v1/projects/", {"pk": project}), ("/api/v1/attachments/", {"pk": att}),
        ("/", {"token": "none", "issuer_path": "x", "resource_path": "mcp", "client_id": "none", "user_code": "none", "pk": "1", "key": "a:b", "uidb36": "a", "path": "x"}),
    ]}

    # 1. Django's own list.
    patterns = resolver_addresses(pair)
    check(len(patterns) > 200, f"Django's resolver gave {len(patterns)} addresses")
    gone_used, other_used, start = set(), set(), []
    for pattern in patterns:
        url = fill(pattern, ids)
        if re.search(r"[<>()\[\]\\?]", url):
            check(False, f"{pattern}: can't be asked as {url}")
            continue
        gone = next((i for i, (rx, _) in enumerate(GONE) if re.search(rx, url)), None)
        if gone is not None:
            gone_used.add(gone)
            for method in ("GET", "POST"):
                st = sides.ask("worker", "owner", method, url)[0]
                check(st == 404, f"{method} {url} should be gone: {st}")
            continue
        proven = False
        for method in ("GET", "POST"):
            old, new = (sides.ask(s, "owner", method, url)[0] for s in ("django", "worker"))
            want = OTHER.get((method, pattern))
            if want:
                other_used.add((method, pattern))
                check((old, new) == want[:2], f"{method} {url}: Django {old}, Worker {new}, expected {want}")
            else:
                note = ""
                if old == 403 and new != 403 and method == "POST":
                    # Django looks at the form token before the method, the Worker after it. Only the
                    # refusal of a request no page makes differs; with a token both have to agree.
                    old, new = (sides.ask(s, "owner", method, url, token=True)[0] for s in ("django", "worker"))
                    note = " (with a form token)"
                check(old == new, f"{method} {url}{note}: Django {old}, Worker {new}")
            proven = proven or new != 404
            if show:
                log(f"  {method} {url} {old}/{new}")
        if not proven:
            log(f"  both sides answer 404: {pattern}")
            check(re.search(NEVER, pattern) is not None, f"{pattern}: nothing shows there is a route")
        start.append(url)
    for i, (rx, why) in enumerate(GONE):
        if i not in gone_used and "debug" not in rx:
            check(False, f"GONE {rx} ({why}) matches nothing any more")
    for k in OTHER:
        check(k in other_used, f"OTHER {k} matches nothing any more")
    # An address that isn't one must not look like a route.
    for url in ("/no-such-page/", "/board/tasks/1/nope/", "/my-work/nope/", "/projects/1/nope/", "/settings/nope/"):
        for method in ("GET", "POST"):
            old, new = (sides.ask(s, "owner", method, url)[0] for s in ("django", "worker"))
            check(old == new == 404, f"{method} {url}: Django {old}, Worker {new}, both must be 404")

    # 2. Every page, for everyone.
    start.append("/list/?view=board")
    # MCP isn't in Django's list: config/asgi.py sends it to a server of its own.
    st = sides.ask("worker", "owner", "GET", "/mcp")[0]
    check(st == 401, f"GET /mcp without a token: {st}")
    for role in ROLES:
        queue = deque((u, "Django's list") for u in start if not re.search(r"^/(api|o)/|sign-out|logout", u))
        asked, pages, per = set(), set(), {}
        static = total = 0
        # Opening a workspace or project changes what every page shows. So those wait until the
        # rest is done, and after each one the pages are walked again.
        openers, opened = deque(), set()
        limit = PER_SHAPE
        while queue or openers:
            if not queue:
                item = openers.popleft()
                asked.clear()
                per.clear()
                limit = 1
                queue.extend((u, item[0]) for u in ("/board/", "/list/", "/my-work/", "/calendar/", "/settings/", "/settings/board/"))
            else:
                item = queue.popleft()
                if OPENER.search(item[0]):
                    if item[0] not in opened and sum(shape(item[0]) == shape(u) for u in opened) < PER_SHAPE:
                        opened.add(item[0])
                        openers.append(item)
                    continue
            url, source = item[0], item[1]
            method = item[2] if len(item) > 2 else "GET"
            hx = len(item) > 3 and item[3]
            key = (method, url, hx)
            sh = (method, shape(url), hx)
            if key in asked or per.get(sh, 0) >= limit:
                continue
            asked.add(key)
            total += 1
            per[sh] = per.get(sh, 0) + 1
            who = role or "signed out"
            headers = {"hx-request": "true", "hx-current-url": "http://site/board/"} if hx else {}
            st, hs, body = sides.ask("worker", role, method, url, headers)
            check(st < 500 or st == 503 and "/attachments/" in url, f"{method} {url} for {who}, from {source}: {st}")
            # Always both, so that both sessions stay the same.
            if not url.startswith("/static/") or st == 404:
                old = sides.ask("django", role, method, url, headers)[0]
                if not (method == "POST" and old == 403 and st == 405):
                    check(old == st, f"{method} {url} for {who}, from {source}{' (HTMX)' if hx else ''}: Django {old}, Worker {st}")
                if source != "Django's list":
                    check(st != 404, f"{method} {url} for {who}, from {source}: leads nowhere on either side")
            if method != "GET":
                continue
            loc = hs.get("location") or hs.get("hx-redirect")
            if loc:
                u = urllib.parse.urlsplit(urllib.parse.urljoin("http://site" + url, loc))
                if u.netloc in ("site", f"127.0.0.1:{pair.servers.worker_port}"):
                    queue.append((u.path + ("?" + u.query if u.query else ""), url))
            if url.startswith("/static/"):
                static += 1
                continue
            if hs.get("content-type", "").startswith("text/html") and body:
                pages.add(shape(url))
                page = Page(url.split("?")[0])
                page.feed(body.decode("utf-8", "replace"))
                for m, u in page.out:
                    # A link and hx-get of the same address are asked both ways.
                    queue.append((u, shape(url), m, False))
                    if m == "GET" and "hx-get" in body.decode("utf-8", "replace") and not u.startswith("/static/"):
                        queue.append((u, shape(url), m, True))
        log(f"  {role or 'signed out'}: {total} addresses on {len(pages)} kinds of pages, {static} static files")
        if show:
            for p in sorted(pages):
                log(f"    {p}")
        check(len(pages) >= (25 if role in ("owner", "member") else 5), f"{role}: only {len(pages)} kinds of pages")

    # 3. What the scripts name.
    named = set()
    for f in sorted(os.listdir(os.path.join(ROOT, "static"))):
        if f.endswith(".js") and f != "telemetry.js":
            text = open(os.path.join(ROOT, "static", f), encoding="utf-8").read()
            named |= {(f, m) for m in re.findall(r"[\"'`](/[a-z][a-z0-9/_.-]*)[\"'`]", text)}
    routes = [re.sub(r"\(\?P<\w+>[^)]*\)|<[^>]*>", "*", p).replace("^", "").replace("$", "") for p in patterns]
    for f, url in sorted(named):
        # A script also names the pieces it puts around a task's number.
        if any(r.startswith(url + "*") or f"*{url}" in r for r in routes):
            check(True, url)
            continue
        old, new = (sides.ask(s, "owner", "GET", url)[0] for s in ("django", "worker"))
        check(old == new and new != 404, f"{url} in {f}: Django {old}, Worker {new}")
    log(f"  scripts name {len(named)} addresses")

    # 4. A person's own OAuth tokens: the pages say the same, and revoking takes the refresh token.
    def text(role, url):
        out = []
        for side in ("django", "worker"):
            st, hs, body = sides.ask(side, role, "GET", url)
            t = re.sub(r'value="[A-Za-z0-9]{64}"', 'value="token"', body.decode("utf-8", "replace"))
            out.append((st, hs.get("location"), re.sub(r"\s+", " ", re.sub(r"\.[0-9a-f]{12}\.css", ".css", t))))
        return out
    pages = [(r, u) for r in ("owner", "member", "outsider", None) for u in ("/o/authorized_tokens/", "/o/authorized_tokens/761/delete/")]
    for role, url in pages:
        old, new = text(role, url)
        check(old == new, f"{url} for {role or 'signed out'} differs:\n    {old}\n    {new}")
    check("761/delete/" in text("owner", "/o/authorized_tokens/")[1][2], "the owner's token is on the page")
    for role, want in (("member", 404), ("owner", 302)):
        got = [sides.ask(s, role, "POST", "/o/authorized_tokens/761/delete/", token=True) for s in ("django", "worker")]
        check(got[0][0] == got[1][0] == want and got[0][1].get("location") == got[1][1].get("location"), f"revoke as {role}: {[(g[0], g[1].get('location')) for g in got]}")
    old, new = text("owner", "/o/authorized_tokens/")
    check(old == new and "761/delete/" not in new[2], "the list after revoking")
    left = one(pair, "SELECT count(*) || '/' || (SELECT count(*) FROM oauth2_provider_refreshtoken WHERE revoked IS NOT NULL) || '/' || (SELECT count(*) FROM oauth2_provider_refreshtoken WHERE access_token_id IS NULL) FROM oauth2_provider_accesstoken")
    cols = [c.split("|")[0] for c in one(pair, "SELECT string_agg(column_name, ',' ORDER BY ordinal_position) FROM information_schema.columns WHERE table_name = 'oauth2_provider_refreshtoken'").split(",")]
    dump = cpr.ca.dump_worker(pair.servers.worker_port)["tables"]
    refresh = [r if isinstance(r, dict) else dict(zip(cols, r)) for r in dump["oauth2_provider_refreshtoken"]]
    mine = f"{len(dump['oauth2_provider_accesstoken'])}/{sum(r['revoked'] is not None for r in refresh)}/{sum(r['access_token_id'] is None for r in refresh)}"
    check(left == mine, f"tokens/revoked/without token after revoking: Django {left}, Worker {mine}")


if __name__ == "__main__":
    raise SystemExit(main())
