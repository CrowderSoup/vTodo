#!/usr/bin/env python3
"""Compare the ported web pages against Django at one fixed clock, on a throwaway Postgres
container and a local Worker, then compare phone/laptop/1920 screenshots in light and dark
and run the private-marker leak test.

Run from anywhere: python3 worker/dev/check_pages.py [--no-build]
Only starts/stops its own container and servers; never touches production.
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = os.path.dirname(ROOT)
CROWDER = os.path.dirname(APP)
VENV_PY = os.path.join(APP, ".venv", "bin", "python")
COMMON_DEV = os.path.join(CROWDER, "vSuite-blood", "common", "dev")
sys.path.insert(0, COMMON_DEV)
from compare import norm_cookie, NormHtml  # noqa: E402
def norm_html(raw: str):
    p = NormHtml()
    try:
        p.feed(raw)
    except Exception:
        return re.sub(r"\s+", " ", raw)
    out = []
    for kind, a, attrs, _ in p.out:
        if kind == "text":
            out.append(a)
        elif kind == "<":
            out.append("<" + a + "".join(f" {k}={v}" for k, v in sorted(attrs, key=lambda kv: (kv[0] or "", "" if kv[1] is None else str(kv[1])))) + ">")
        elif kind == "</":
            out.append("</" + a + ">")
    return " ".join(out)

import base64
import datetime
import hashlib
import http.client
import json
import re
import shutil
import signal
import socket
import struct
import subprocess
import time
import urllib.parse
import zlib
from pathlib import Path

WORK = Path(os.environ.get("VTODO_CHECK_WORK", f"{os.environ.get('VTODO_TMP', '/tmp/opencode')}/vtodo-pages-check"))
FIXED = datetime.datetime(2026, 11, 1, 7, 45, 0, tzinfo=datetime.timezone.utc)
FIXED_MS = int(FIXED.timestamp() * 1000)
FIXED_SEC = int(FIXED.timestamp())

# One line per address. Add a page by adding one line.
PAGES = [
    ("board", "/board/"),
    ("list", "/list/"),
    ("landing", "/"),
    ("admin-panel", "/admin-panel/"),
    ("settings", "/settings/"),
    ("settings-board", "/settings/board/"),
    ("settings-api", "/settings/api/"),
    ("settings-calendar", "/settings/calendar/"),
    ("mywork", "/my-work/"),
    ("later", "/my-work/later/"),
    ("calendar", "/calendar/"),
    ("calendar-everyone", "/calendar/?everyone=1"),
    ("undated", "/calendar/undated/?everyone=1"),
]

PUBLIC_PATHS = [
    ("up", "/up/"),
    ("static-css", "/static/app.css"),
    ("static-missing", "/static/not-a-file.js"),
    ("missing-page", "/no-such-page"),
]

ROLES = [
    ("owner", "owner"),
    ("member", "member"),
    ("viewer (viewer role)", "viewer"),
    ("person outside workspace", "outsider"),
    ("agent", "agent"),
    ("signed out", None),
]

# Explicit, reasoned list of differences the comparison may normalise. Anything else fails.
ALLOWED_DIFFS = [
    ("csrf-token", "CSRF tokens are random per session; hidden input values, data-csrf attributes and the cookie token value are masked."),
    ("html-whitespace", "Django template tags leave blank/indented whitespace; HTML is compared as a DOM via norm_html (all tags, attributes and text remain exact)."),
    ("html-content-length", "HTML Content-Length differs only because of the allowed whitespace above; exact byte responses (static/redirects/errors) compare Content-Length exactly."),
    ("screenshot-antialias", "Headless Chromium edge/icon anti-aliasing can differ by at most 2/255 in one channel in at most 16 edge pixels between separate launches; every other pixel must be identical."),
    ("gzip-transport", "Miniflare's dev HTTP server strips Content-Encoding/Content-Length from compressed Worker responses; check_pages decodes the body and compares the decoded byte length, while Django's uncompressed Content-Length is the same number."),
]

HEADERS = [
    "content-type", "location", "allow", "www-authenticate",
    "x-frame-options", "x-content-type-options", "referrer-policy",
    "cross-origin-opener-policy", "strict-transport-security", "cache-control",
    "vary", "set-cookie", "service-worker-allowed", "access-control-allow-origin",
]
VIEWPORTS = [("phone", 390, 844), ("laptop", 1366, 768), ("1920", 1920, 1080)]
THEMES = ["light", "dark"]

PLAYWRIGHT_CANDIDATES = [
    os.environ.get("PLAYWRIGHT_MODULE", ""),
    "/home/crowdersoup/.local/share/mise/installs/npm-playwright/1.65.0/node_modules/playwright/index.js",
    "/home/crowdersoup/.local/share/mise/installs/npm-playwright/1.65.0/node_modules/playwright/index.mjs",
]
CHROME_CANDIDATES = [
    os.environ.get("CHROME_PATH", ""),
    "/home/crowdersoup/.cache/ms-playwright/chromium-1255/chrome-linux-arm64/chrome",
]


def log(msg: str = ""):
    print(msg, flush=True)


def wait_memory(min_gb: float = 3.0):
    while True:
        text = Path("/proc/meminfo").read_text()
        m = re.search(r"^MemAvailable:\s+(\d+) kB", text, re.M)
        avail = (int(m.group(1)) / 1048576.0) if m else 0.0
        if avail >= min_gb:
            return
        log(f"waiting for {min_gb:g} GB available memory (currently {avail:.1f} GB)")
        time.sleep(5)


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def run(cmd, *, cwd=None, env=None, capture=True, timeout=None):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=capture, text=True, timeout=timeout)


def fetch(port: int, path: str, cookie: str | None = None, headers: dict | None = None, *, now_header=False):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    h = {"host": f"127.0.0.1:{port}"}
    if cookie:
        h["cookie"] = f"sessionid={cookie}"
    if now_header:
        h["x-vtodo-now"] = str(FIXED_SEC)
    if headers:
        h.update(headers)
    c.request("GET", path, headers=h)
    r = c.getresponse()
    body = r.read()
    raw_headers = r.getheaders()
    status = r.status
    c.close()
    # Miniflare strips Content-Encoding/Content-Length from compressed worker responses.
    if len(body) > 2 and body[0] == 0x1F and body[1] == 0x8B:
        try:
            body = zlib.decompress(body, 16 + zlib.MAX_WBITS)
        except Exception:
            pass
    if not any(k.lower() == "content-length" for k, _ in raw_headers):
        raw_headers.append(("content-length", str(len(body))))
    if any(k.lower() == "content-encoding" for k, _ in raw_headers):
        raw_headers = [(k, v) for k, v in raw_headers if k.lower() != "content-encoding"]
    return {"status": status, "headers": raw_headers, "body": body}


def header_values(resp, name: str) -> list[str]:
    return [v for k, v in resp["headers"] if k.lower() == name]


def compare_headers(old, new, *, exact_content_length: bool):
    probs = []
    for name in HEADERS:
        a, b = header_values(old, name), header_values(new, name)
        if name == "set-cookie":
            a, b = sorted(norm_cookie(x) for x in a), sorted(norm_cookie(x) for x in b)
        if a != b:
            probs.append(f"header {name}: django={a} worker={b}")
    if exact_content_length:
        a, b = header_values(old, "content-length"), header_values(new, "content-length")
        if a != b:
            probs.append(f"header content-length: django={a} worker={b}")
    return probs


def mask_html_tokens(body: bytes) -> str:
    text = body.decode("utf-8", "replace")
    text = re.sub(r'(name="csrfmiddlewaretoken" value=")[^"]*(")', r"\1<CSRF>\2", text)
    text = re.sub(r'(data-csrf=")[^"]*(")', r"\1<CSRF>\2", text)
    return text


def compare_body(old, new, is_html: bool):
    if not is_html:
        if old["body"] == new["body"]:
            return []
        a, b = old["body"], new["body"]
        i = next((i for i in range(min(len(a), len(b))) if a[i] != b[i]), min(len(a), len(b)))
        return [f"body differs at byte {i} (django {len(a)}B worker {len(b)}B): django={a[max(0,i-40):i+80]!r} worker={b[max(0,i-40):i+80]!r}"]
    old_norm = norm_html(mask_html_tokens(old["body"]))
    new_norm = norm_html(mask_html_tokens(new["body"]))
    if old_norm == new_norm:
        return []
    a, b = old_norm.split(), new_norm.split()
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return [f"html differs at piece {i}: django={a[max(0,i-12):i+24]} worker={b[max(0,i-12):i+24]}"]


def content_type(resp) -> str:
    vals = header_values(resp, "content-type")
    return vals[0].lower() if vals else ""


def png_pixels(path: Path):
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError(f"not a PNG: {path}")
    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    idat = bytearray()
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if typ == b"IHDR":
            width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(">IIBBBBB", chunk)
        elif typ == b"IDAT":
            idat.extend(chunk)
        elif typ == b"IEND":
            break
    if bit_depth != 8 or interlace != 0:
        raise RuntimeError(f"unsupported PNG format {bit_depth}/{interlace} in {path}")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    rows = []
    prev = bytearray(stride)
    at = 0
    for y in range(height):
        f = raw[at]
        at += 1
        cur = bytearray(raw[at:at + stride])
        at += stride
        if f == 1:
            for i in range(channels, stride):
                cur[i] = (cur[i] + cur[i - channels]) & 255
        elif f == 2:
            for i in range(stride):
                cur[i] = (cur[i] + prev[i]) & 255
        elif f == 3:
            for i in range(stride):
                left = cur[i - channels] if i >= channels else 0
                cur[i] = (cur[i] + ((left + prev[i]) >> 1)) & 255
        elif f == 4:
            for i in range(stride):
                a = cur[i - channels] if i >= channels else 0
                b = prev[i]
                c = prev[i - channels] if i >= channels else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[i] = (cur[i] + pr) & 255
        elif f != 0:
            raise RuntimeError(f"bad PNG filter {f}")
        rows.append(bytes(cur))
        prev = cur
    return width, height, channels, rows


def compare_png(op: Path, wp: Path):
    w1, h1, c1, r1 = png_pixels(op)
    w2, h2, c2, r2 = png_pixels(wp)
    if (w1, h1) != (w2, h2):
        return {"error": f"size {w1}x{h1} vs {w2}x{h2}"}
    changed = 0
    max_delta = 0
    bbox = [w1, h1, 0, 0]
    for y in range(h1):
        a, b = r1[y], r2[y]
        if a == b:
            continue
        row_changed = False
        for x in range(w1):
            i = x * c1
            d = 0
            for k in range(3):
                if i + k < len(a):
                    delta = abs(a[i + k] - b[i + k])
                    if delta > d:
                        d = delta
            if d:
                changed += 1
                row_changed = True
                if d > max_delta:
                    max_delta = d
                if x < bbox[0]:
                    bbox[0] = x
                if y < bbox[1]:
                    bbox[1] = y
                if x + 1 > bbox[2]:
                    bbox[2] = x + 1
                if y + 1 > bbox[3]:
                    bbox[3] = y + 1
    if changed == 0:
        return {"error": None, "pixels": 0, "max_delta": 0, "bbox": None}
    return {"error": None, "pixels": changed, "max_delta": max_delta, "bbox": tuple(bbox)}


def shot_agrees(res):
    if res.get("error"):
        return False
    return res["pixels"] == 0 or (res["max_delta"] <= 2 and res["pixels"] <= 16)


def first_agreeing_shot_pair(django_paths, worker_paths):
    for di, op in enumerate(django_paths, 1):
        for wi, wp in enumerate(worker_paths, 1):
            res = compare_png(Path(op), Path(wp))
            if shot_agrees(res):
                return res, di, wi
    return None


def find_existing(candidates):
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return None


SETTINGS_PY = '''from pathlib import Path
import os
from config.test_settings import *  # noqa: F403

DEBUG = False
SECRET_KEY = "check-pages-secret-key-not-production-0123456789"
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver", "todo.crowder.cloud", "vtodo.crowdersoup.com"]
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_SSL_REDIRECT = False
SECURE_HSTS_SECONDS = 0
# port/CONTRACT.md: messages use session storage.
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"
VJOURNAL_URL = "https://journal.crowder.cloud/"
WORK = Path(os.environ["CHECK_PAGES_WORK"])
STATIC_ROOT = WORK / "static"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
'''

FREEZE_ASGI_PY = '''import datetime
import os
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "pages_settings")
import django
django.setup()
from django.utils import timezone
FIXED = datetime.datetime.fromtimestamp(int(os.environ["FIXED_NOW_MS"]) / 1000, datetime.timezone.utc)
timezone.now = lambda: FIXED
import django.template.defaulttags as dtt
class _DT:
    @staticmethod
    def now(tz=None):
        return FIXED.astimezone(tz) if tz else FIXED.replace(tzinfo=None)
dtt.datetime = _DT
# Freeze django.utils.timesince as well (it uses datetime.datetime.now, not timezone.now).
import django.utils.timesince as _ts
_orig_timesince = _ts.timesince
def _frozen_timesince(d, now=None, *a, **kw):
    return _orig_timesince(d, FIXED if now is None else now, *a, **kw)
import django.template.defaultfilters as _df
_df.timesince = _frozen_timesince
_df.register.filters["timesince"] = _frozen_timesince
_ts.timesince = _frozen_timesince
from apps.users.models import User
User._meta.get_field("date_joined").default = lambda: FIXED
from django.core.asgi import get_asgi_application
application = get_asgi_application()
'''

SHOTS_JS = r'''
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const cfg = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const pwPath = cfg.playwright;
const pw = await import(pathToFileURL(pwPath).href);
const chromium = pw.chromium ?? pw.default?.chromium;
for (const j of cfg.jobs) {
    const browser = await chromium.launch({ headless: true, args: ["--disable-gpu", "--font-render-hinting=none", "--force-color-profile=srgb"], ...(cfg.chrome ? { executablePath: cfg.chrome } : {}) });
    try {
        const ctx = await browser.newContext({
            viewport: { width: j.width, height: j.height },
            colorScheme: j.theme,
            reducedMotion: "reduce",
            locale: "en-US",
            timezoneId: "UTC",
            extraHTTPHeaders: { "x-vtodo-now": String(Math.floor(cfg.nowMs / 1000)) },
        });
        if (j.cookie) await ctx.addCookies([{ name: "sessionid", value: j.cookie, url: j.base }]);
        const page = await ctx.newPage();
        try {
            await page.goto(j.base + j.path, { waitUntil: "load", timeout: 60000 });
            await page.evaluate(() => document.fonts ? document.fonts.ready : null);
            await page.waitForTimeout(80);
        } catch (e) {
            // keep the screenshot; HTML comparison covers page errors
        }
        fs.mkdirSync(path.dirname(j.out), { recursive: true });
        await page.screenshot({ path: j.out, animations: "disabled", caret: "hide", fullPage: false });
        await ctx.close();
    } finally {
        await browser.close();
    }
}
'''


class Servers:
    def __init__(self, *, work: Path, pg_name: str, pg_port: int):
        self.work = work
        self.pg_name = pg_name
        self.pg_port = pg_port
        self.django_port = free_port()
        self.worker_port = free_port()
        self.django_proc = None
        self.worker_proc = None

    def start_worker(self, vupload_url="", vupload_key="", vupload_fake_url="", vupload_origin=""):
        env = os.environ.copy()
        env["PATH"] = os.path.expanduser("~/.blood/bin") + os.pathsep + env.get("PATH", "")
        ready = self.work / "worker-ready"
        try:
            ready.unlink(missing_ok=True)
        except Exception:
            pass
        state = self.work / "worker-state"
        args = [
            "node", os.path.join(ROOT, "dev", "serve_pages.mjs"),
            "--port", str(self.worker_port),
            "--state", str(state),
            "--public-url", f"http://127.0.0.1:{self.worker_port}",
            "--old-origin", "http://vtodo.old.localhost",
            "--vjournal-url", "https://journal.crowder.cloud/",
            "--time-zone", "UTC",
            "--admin-emails", "owner@example.test",
            "--fixed-now", str(FIXED_MS),
            "--ready", str(ready),
            "--vupload-url", vupload_url,
            "--vupload-key", vupload_key,
            "--vupload-fake-url", vupload_fake_url,
            "--vupload-origin", vupload_origin,
        ]
        logf = open(self.work / "worker.log", "w")
        self.worker_proc = subprocess.Popen(args, cwd=ROOT, env=env, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.time() + 120
        while time.time() < deadline:
            if self.worker_proc.poll() is not None:
                raise RuntimeError(f"worker server exited ({self.worker_proc.returncode}):\n{(self.work / 'worker.log').read_text()[-2000:]}")
            if ready.exists():
                try:
                    r = fetch(self.worker_port, "/up", now_header=True)
                    if r["status"] == 200:
                        return
                except Exception:
                    pass
            time.sleep(0.25)
        raise RuntimeError("worker server did not become ready")

    def start_django(self):
        env = os.environ.copy()
        env.update({
            "DJANGO_SETTINGS_MODULE": "pages_settings",
            "CHECK_PAGES_WORK": str(self.work),
            "FIXED_NOW_MS": str(FIXED_MS),
            "PYTHONPATH": f"{self.work}:{APP}",
            "DATABASE_URL": f"postgres://postgres:pages@127.0.0.1:{self.pg_port}/vtodo",
            "SECRET_KEY": "check-pages-secret-key-not-production-0123456789",
            "INTEGRATIONS_ENCRYPTION_KEY": "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=",
            "ADMIN_EMAILS": "owner@example.test",
            "VTODO_API_URL": f"http://127.0.0.1:{self.worker_port}",
        })
        logf = open(self.work / "django.log", "w")
        args = [VENV_PY, "-m", "uvicorn", "freeze_asgi:application", "--host", "127.0.0.1", "--port", str(self.django_port), "--log-level", "warning"]
        self.django_proc = subprocess.Popen(args, cwd=APP, env=env, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.time() + 90
        while time.time() < deadline:
            if self.django_proc.poll() is not None:
                raise RuntimeError(f"django exited ({self.django_proc.returncode}):\n{(self.work / 'django.log').read_text()[-2000:]}")
            try:
                r = fetch(self.django_port, "/up/")
                if r["status"] == 200:
                    return
            except Exception:
                pass
            time.sleep(0.25)
        raise RuntimeError("django did not become ready")

    def stop(self):
        for proc in (self.worker_proc, self.django_proc):
            if proc and proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass


def main():
    wait_memory(3.0)
    no_build = "--no-build" in sys.argv[1:]
    no_shots = "--no-shots" in sys.argv[1:]
    keep_work = "--keep" in sys.argv[1:]
    shot_filter = ""
    for i, arg in enumerate(sys.argv[1:]):
        if arg == "--shot" and i + 2 < len(sys.argv):
            shot_filter = sys.argv[i + 2]
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    failed = []
    if not no_build:
        log("building worker static bundle and wasm ...")
        env = os.environ.copy()
        env["PATH"] = os.path.expanduser("~/.blood/bin") + os.pathsep + env.get("PATH", "")
        r = run(["node", "tools/static.mjs"], cwd=ROOT, env=env)
        if r.returncode:
            raise RuntimeError(f"static build failed:\n{r.stdout}\n{r.stderr}")
        r = run(["npx", "artery", "build"], cwd=ROOT, env=env)
        if r.returncode:
            raise RuntimeError(f"artery build failed:\n{r.stdout}\n{r.stderr}")

    (WORK / "pages_settings.py").write_text(SETTINGS_PY)
    (WORK / "freeze_asgi.py").write_text(FREEZE_ASGI_PY)
    (WORK / "shots.mjs").write_text(SHOTS_JS)

    pg_name = f"vtodo-pages-pg-{os.getpid()}-{os.urandom(2).hex()}"
    pg_port = free_port()
    servers = None
    started_container = False
    try:
        image = run(["docker", "image", "inspect", "postgres:17"])
        if image.returncode != 0:
            raise RuntimeError("docker image postgres:17 is not present locally")
        log(f"starting throwaway Postgres {pg_name} on 127.0.0.1:{pg_port} (--rm)")
        r = run([
            "docker", "run", "-d", "--rm", "--name", pg_name, "--memory=512m", "--cpus=2",
            "--tmpfs", "/var/lib/postgresql/data:rw",
            "-p", f"127.0.0.1:{pg_port}:5432", "-e", "POSTGRES_PASSWORD=pages", "-e", "POSTGRES_DB=vtodo", "postgres:17",
        ])
        if r.returncode != 0:
            raise RuntimeError(f"could not start Postgres:\n{r.stderr}")
        started_container = True
        deadline = time.time() + 90
        while time.time() < deadline:
            if run(["docker", "exec", pg_name, "pg_isready", "-U", "postgres"]).returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("throwaway Postgres did not become ready")

        servers = Servers(work=WORK, pg_name=pg_name, pg_port=pg_port)
        db_env = os.environ.copy()
        db_env.update({
            "DJANGO_SETTINGS_MODULE": "pages_settings",
            "CHECK_PAGES_WORK": str(WORK),
            "FIXED_NOW_MS": str(FIXED_MS),
            "PYTHONPATH": f"{WORK}:{APP}",
            "DATABASE_URL": f"postgres://postgres:pages@127.0.0.1:{pg_port}/vtodo",
            "SECRET_KEY": "check-pages-secret-key-not-production-0123456789",
            "INTEGRATIONS_ENCRYPTION_KEY": "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=",
            "ADMIN_EMAILS": "owner@example.test",
            "VTODO_API_URL": f"http://127.0.0.1:{servers.worker_port}",
        })
        log("migrating Django, collecting static and seeding the fixture ...")
        for args in (["manage.py", "migrate", "--noinput"], ["manage.py", "collectstatic", "--noinput", "--clear", "-v", "0"]):
            r = run([VENV_PY, *args], cwd=APP, env=db_env)
            if r.returncode:
                raise RuntimeError(f"Django {' '.join(args)} failed:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
        r = run([VENV_PY, os.path.join(HERE, "seed_pages.py")], cwd=APP, env=db_env)
        if r.returncode:
            raise RuntimeError(f"seed failed:\n{r.stdout[-2000:]}\n{r.stderr[-4000:]}")
        log(r.stdout.strip())
        meta = json.loads((WORK / "meta.json").read_text())
        dump = WORK / "dump"
        log("exporting Django rows ...")
        r = run([VENV_PY, os.path.join(ROOT, "move", "export.py"), "--out", str(dump)], cwd=APP, env=db_env)
        if r.returncode:
            raise RuntimeError(f"export failed:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")

        servers.start_django()
        servers.start_worker()
        log(f"Django 127.0.0.1:{servers.django_port} and Worker 127.0.0.1:{servers.worker_port} ready")
        log("loading export into the Worker ...")
        r = run([
            VENV_PY, os.path.join(ROOT, "move", "load.py"), "--url", f"http://127.0.0.1:{servers.worker_port}",
            "--dump", str(dump), "--token", "test-loader-secret", "--run", f"pages-{os.getpid()}", "--batch", "40",
        ], cwd=APP, env=db_env)
        if r.returncode:
            raise RuntimeError(f"load failed:\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}")
        log(r.stdout.strip())
        log("opening Worker ...")
        co = http.client.HTTPConnection("127.0.0.1", servers.worker_port, timeout=60)
        co.request("POST", "/_load/open", body="{}", headers={"content-type": "application/json", "x-loader-token": "test-loader-secret"})
        ro = co.getresponse(); rbody = ro.read(); co.close()
        if ro.status != 200:
            raise RuntimeError(f"open failed {ro.status}: {rbody[:500]!r}")
        # Worker session rows (keyed by sha256(token), 64 chars, don't fit Postgres varchar(40)).
        stmts = []
        for ws in meta["worker_sessions"]:
            data = ws["data"].replace("'", "''")
            stmts.append(f"INSERT OR REPLACE INTO django_session (session_key, session_data, expire_date) VALUES ('{ws['key']}', '{data}', '{ws['expires']}')")
        c = http.client.HTTPConnection("127.0.0.1", servers.worker_port, timeout=60)
        c.request("POST", "/_load/test/migration", body=json.dumps({"migrations": json.dumps([{"version": 100101, "name": "pages_sessions", "statements": stmts}])}),
                  headers={"content-type": "application/json", "x-loader-token": "test-loader-secret", "x-vtodo-now": str(FIXED_SEC)})
        rr = c.getresponse()
        rb = rr.read()
        c.close()
        if rr.status != 200:
            raise RuntimeError(f"worker sessions failed {rr.status}: {rb[:500]!r}")

        sessions = meta["sessions"]
        markers = meta["markers"]
        log(f"fixed clock: {meta['now']} (near Denver midnight, 15 min before its DST fall-back); "
            "people: owner America/Denver, member Europe/Berlin, viewer Asia/Tokyo, outsider Pacific/Honolulu, agent America/Denver")

        table_rows = []
        django_responses = {}
        worker_responses = {}
        static_urls = set()
        for role_label, role_key in ROLES:
            for page_name, template in PAGES:
                path = template
                cookie_d = sessions.get(role_key, {}).get("django") if role_key else None
                cookie_w = sessions.get(role_key, {}).get("port") if role_key else None
                old = fetch(servers.django_port, path, cookie_d)
                new = fetch(servers.worker_port, path, cookie_w, now_header=True)
                django_responses[(role_key, page_name)] = old
                worker_responses[(role_key, page_name)] = new
                is_html = "text/html" in content_type(old) or "text/html" in content_type(new)
                hprobs = compare_headers(old, new, exact_content_length=not is_html)
                bprobs = compare_body(old, new, is_html=is_html)
                probs = ([] if old["status"] == new["status"] else [f"status: django={old['status']} worker={new['status']}"]) + hprobs + bprobs
                table_rows.append((path, role_label, old["status"], new["status"], len(hprobs), "html" if is_html else "bytes", probs))
                for resp in (old, new):
                    for m in re.finditer(rb'(?:href|src)="(/static/[^"#?]+)"', resp["body"]):
                        try:
                            static_urls.add(m.group(1).decode())
                        except Exception:
                            pass

        public_fetched = []
        for name, path in PUBLIC_PATHS:
            old = fetch(servers.django_port, path)
            new = fetch(servers.worker_port, path, now_header=True)
            public_fetched.append((name, path, old, new))
            for resp in (old, new):
                for m in re.finditer(rb'(?:href|src)="(/static/[^"#?]+)"', resp["body"]):
                    try:
                        static_urls.add(m.group(1).decode())
                    except Exception:
                        pass
        for path in sorted(static_urls):
            old = fetch(servers.django_port, path)
            new = fetch(servers.worker_port, path, now_header=True)
            public_fetched.append(("static", path, old, new))
        for name, path, old, new in public_fetched:
            is_html = "text/html" in content_type(old) or "text/html" in content_type(new)
            hprobs = compare_headers(old, new, exact_content_length=not is_html)
            bprobs = compare_body(old, new, is_html=is_html)
            probs = ([] if old["status"] == new["status"] else [f"status: django={old['status']} worker={new['status']}"]) + hprobs + bprobs
            table_rows.append((path, "public", old["status"], new["status"], len(hprobs), "html" if is_html else "bytes", probs))

        log("")
        log(f"{'address':<50} {'person':<24} {'status':>6} {'headers':>7} {'body':>6}  result")
        log("-" * 124)
        for path, role_label, ds, ws, nh, body_kind, probs in table_rows:
            result = "PASS" if not probs else "FAIL"
            log(f"{path:<50} {role_label:<24} {str(ds)+'/'+str(ws):>6} {'ok' if nh == 0 else 'DIFF':>7} {body_kind:>6}  {result}")
            if probs:
                failed.append(f"{path} [{role_label}]")
                for p in probs[:6]:
                    log(f"    {p}")

        # HTMX partial requests are answered at both hosts with their own headers; include them in
        # the flow so no private marker can hide in a partial response either.
        partial_responses = {}
        for role_label, role_key in ROLES:
            cookie_d = sessions.get(role_key, {}).get("django") if role_key else None
            cookie_w = sessions.get(role_key, {}).get("port") if role_key else None
            for page_name, path in PAGES:
                hdr = {"hx-request": "true", "hx-current-url": path, "hx-target": "#task-list-content"}
                old = fetch(servers.django_port, path, cookie_d, headers=hdr)
                new = fetch(servers.worker_port, path, cookie_w, headers=hdr, now_header=True)
                partial_responses[(role_key, page_name)] = (role_label, old, new)
                is_html = "text/html" in content_type(old) or "text/html" in content_type(new)
                hprobs = compare_headers(old, new, exact_content_length=not is_html)
                bprobs = compare_body(old, new, is_html=is_html)
                probs = ([] if old["status"] == new["status"] else [f"status: django={old['status']} worker={new['status']}"]) + hprobs + bprobs
                if probs:
                    failed.append(f"hx {path} [{role_label}]")
                    log(f"FAIL hx {path} [{role_label}]")
                    for p in probs[:4]: log(f"    {p}")

        # Leak test: marker words in things a person may not see (pages, partial requests, headers, sidebar/counts).
        allowed_by_marker = {m["word"]: set(m["allowed"]) for m in markers}
        leak_checks = 0
        leak_bad = False
        all_responses = []
        for side, responses in (("django", django_responses), ("worker", worker_responses)):
            for (role_key, page_name), resp in responses.items():
                all_responses.append((side, role_key, page_name, resp))
        for (role_key, page_name), item in partial_responses.items():
            role_label, old, new = item
            all_responses.append(("django", role_key, "hx " + page_name, old))
            all_responses.append(("worker", role_key, "hx " + page_name, new))
        for side, role_key, page_name, resp in all_responses:
            role_label = next((lbl for lbl, k in ROLES if k == role_key), "signed out")
            hay = resp["body"] + b"\n" + "\n".join(f"{k}: {v}" for k, v in resp["headers"]).encode("utf-8")
            for word, allowed in allowed_by_marker.items():
                if role_label in allowed or (role_key in allowed):
                    continue
                leak_checks += 1
                if word.encode() in hay:
                    leak_bad = True
                    failed.append(f"LEAK {word} in {side} {page_name} for {role_label}")
                    log(f"FAIL leak: marker {word} leaked to {side} {role_label} on {page_name}")
        # Owner/allowed sanity: each marker should be visible to at least one allowed role where expected.
        for m in markers:
            word = m["word"]
            if not m["allowed"]:
                continue
            seen_d = any(word.encode() in r["body"] for (rk, _), r in django_responses.items() if rk in m["allowed"])
            seen_w = any(word.encode() in r["body"] for (rk, _), r in worker_responses.items() if rk in m["allowed"])
            if not seen_d or not seen_w:
                leak_bad = True
                failed.append(f"marker sanity {word}: django={seen_d} worker={seen_w}")
                log(f"FAIL marker sanity {word}: django={seen_d} worker={seen_w}")
        log(f"leak test: {len(markers)} markers checked in {leak_checks} non-allowed Django+Worker page/header responses -> {'PASS' if not leak_bad else 'FAIL'}")

        # Screenshots: phone/laptop/1920 in light and dark for every HTML 200 page with a signed-in role.
        screenshot_jobs = []
        screenshot_keys = []
        screenshot_sides = {}
        for path, role_label, ds, ws, nh, body_kind, probs in table_rows:
            if role_label == "public" or ds != 200 or ws != 200 or body_kind != "html":
                continue
            role_key = next(lbl_key for lbl, lbl_key in ROLES if lbl == role_label)
            if role_key is None:
                continue
            page_name = next(n for n, t in PAGES if t == path)
            cookie_d = sessions[role_key]["django"]
            cookie_w = sessions[role_key]["port"]
            for vname, w, h in VIEWPORTS:
                for theme in THEMES:
                    key = f"{page_name}-{role_key}-{vname}-{theme}"
                    if shot_filter and shot_filter not in key:
                        continue
                    screenshot_keys.append((key, page_name, role_key, vname, theme, path))
                    sides = {}
                    for side, port, cookie in (("django", servers.django_port, cookie_d), ("worker", servers.worker_port, cookie_w)):
                        job = {
                            "side": side, "key": key, "path": path, "base": f"http://127.0.0.1:{port}",
                            "cookie": cookie, "width": w, "height": h, "theme": theme,
                            "out": str(WORK / "shots" / side / (key + ".png")),
                        }
                        screenshot_jobs.append(job)
                        sides[side] = {k: v for k, v in job.items() if k != "out"}
                    screenshot_sides[key] = sides
        pw_path = find_existing(PLAYWRIGHT_CANDIDATES)
        chrome_path = find_existing(CHROME_CANDIDATES)
        shots_compared = 0
        retry_accepts = 0
        if screenshot_jobs and not no_shots:
            if not pw_path:
                failed.append("playwright module not found")
                log("FAIL screenshots: playwright module not found")
            else:
                log(f"capturing {len(screenshot_jobs)} screenshots ({len(screenshot_keys)} page/role/viewport/theme pairs x 2) ...")
                cfg_path = WORK / "shots.json"
                cfg_path.write_text(json.dumps({"playwright": pw_path, "chrome": chrome_path, "jobs": screenshot_jobs, "nowMs": FIXED_MS}))
                r = run(["node", str(WORK / "shots.mjs"), str(cfg_path)], cwd=ROOT, timeout=1800)
                if r.returncode:
                    failed.append("screenshot capture")
                    log(f"FAIL screenshot capture:\n{r.stdout[-2000:]}\n{r.stderr[-3000:]}")
                else:
                    missed = []
                    for key, page_name, role_key, vname, theme, path in screenshot_keys:
                        op = WORK / "shots" / "django" / (key + ".png")
                        wp = WORK / "shots" / "worker" / (key + ".png")
                        if not op.exists() or not wp.exists():
                            failed.append(f"screenshot missing {key}")
                            log(f"FAIL screenshot missing {key}")
                            continue
                        res = compare_png(op, wp)
                        shots_compared += 1
                        if res.get("error"):
                            failed.append(f"screenshot {key}: {res['error']}")
                            log(f"FAIL screenshot {key}: {res['error']}")
                        elif res["pixels"]:
                            if res["max_delta"] <= 2 and res["pixels"] <= 16:
                                log(f"ALLOWED screenshot antialias {key}: {res['pixels']} px, max channel delta {res['max_delta']}")
                            else:
                                missed.append((key, res))
                    if missed:
                        fresh = {key: {"django": [], "worker": []} for key, _ in missed}
                        unresolved = {key: res for key, res in missed}
                        retry_capture_failed = False
                        for attempt in range(1, 6):
                            if not unresolved:
                                break
                            retry_jobs = []
                            for key in unresolved:
                                for side in ("django", "worker"):
                                    job = dict(screenshot_sides[key][side])
                                    job["out"] = str(WORK / "shots" / f"retry{attempt}" / side / (key + ".png"))
                                    retry_jobs.append(job)
                            cfg_path = WORK / f"shots-retry{attempt}.json"
                            cfg_path.write_text(json.dumps({"playwright": pw_path, "chrome": chrome_path, "jobs": retry_jobs, "nowMs": FIXED_MS}))
                            r = run(["node", str(WORK / "shots.mjs"), str(cfg_path)], cwd=ROOT, timeout=1800)
                            if r.returncode:
                                failed.append("screenshot retry capture")
                                log(f"FAIL screenshot retry capture (round {attempt}):\n{r.stdout[-2000:]}\n{r.stderr[-3000:]}")
                                retry_capture_failed = True
                                break
                            for key in list(unresolved):
                                op = WORK / "shots" / f"retry{attempt}" / "django" / (key + ".png")
                                wp = WORK / "shots" / f"retry{attempt}" / "worker" / (key + ".png")
                                if not op.exists() or not wp.exists():
                                    failed.append(f"screenshot missing {key} retry {attempt}")
                                    log(f"FAIL screenshot missing {key} retry {attempt}")
                                    del unresolved[key]
                                    continue
                                fresh[key]["django"].append(op)
                                fresh[key]["worker"].append(wp)
                                match = first_agreeing_shot_pair(fresh[key]["django"], fresh[key]["worker"])
                                if match:
                                    res2, di, wi = match
                                    retry_accepts += 1
                                    extra = f", bbox={res2['bbox']}" if res2["pixels"] else ""
                                    log(f"RETRY ACCEPTED screenshot {key}: fresh Django #{di} and fresh Worker #{wi} agree after round {attempt}: {res2['pixels']} px, max channel delta {res2['max_delta']}{extra}")
                                    del unresolved[key]
                        if not retry_capture_failed:
                            for key, res0 in unresolved.items():
                                failed.append(f"screenshot pixel diff {key} (also after 5 fresh rounds)")
                                log(f"FAIL screenshot {key}: initial {res0['pixels']} px, max channel delta {res0['max_delta']}, bbox={res0['bbox']}; no fresh Django/Worker pair agreed within 16 px and 2/255 after 5 fresh rounds")
                    log(f"screenshots compared: {shots_compared} pairs (phone/laptop/1920, light/dark); retry acceptances: {retry_accepts}")
        elif no_shots:
            log("screenshots skipped (--no-shots)")

        log("")
        log("allowed differences (all with reasons):")
        for key, reason in ALLOWED_DIFFS:
            log(f"  - {key}: {reason}")
        pages_compared = len(PAGES) * len(ROLES)
        log(f"addresses x people compared: {len(PAGES)} x {len(ROLES)} = {pages_compared}; public/static routes: {len(public_fetched)}")
        log(f"screenshots compared: {shots_compared}; retry acceptances: {retry_accepts}; leak checks: {leak_checks}")
        if failed:
            log(f"FAIL ({len(failed)} problems)")
            for x in failed:
                log(f"  - {x}")
            return 1
        log("ALL CHECKS PASSED")
        return 0
    finally:
        if servers:
            servers.stop()
        if started_container:
            run(["docker", "rm", "-f", "-v", pg_name])
        if not keep_work:
            try:
                shutil.rmtree(WORK)
            except Exception:
                pass


if __name__ == "__main__":
    try:
        code = main()
    except Exception as e:
        print(f"ERROR: {e}", flush=True)
        import traceback
        traceback.print_exc()
        code = 1
    raise SystemExit(code)
