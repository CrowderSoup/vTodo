"""Shared paired Django + Worker fixture for action comparison scripts.

Starts one throwaway Postgres container (synthetic seed only), Django ASGI and the
Worker through Miniflare, loads the same rows into both, and exposes both HTTP ports.
Never touches production and sends no mail off the laptop.
"""
from __future__ import annotations

import datetime
import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = os.path.dirname(ROOT)
CROWDER = os.path.dirname(APP)
VENV_PY = os.path.join(APP, ".venv", "bin", "python")
COMMON_DEV = os.path.join(CROWDER, "vSuite-blood", "common", "dev")
WORK = Path(f"{os.environ.get('VTODO_TMP', '/tmp/opencode')}/vtodo-pair-action")
FIXED = datetime.datetime(2026, 11, 1, 7, 45, 0, tzinfo=datetime.timezone.utc)
FIXED_MS = int(FIXED.timestamp() * 1000)
FIXED_SEC = int(FIXED.timestamp())


def log(msg=""):
    print(msg, flush=True)


def wait_memory(min_gb=3.0):
    while True:
        text = Path("/proc/meminfo").read_text()
        m = re.search(r"^MemAvailable:\s+(\d+) kB", text, re.M)
        avail = (int(m.group(1)) / 1048576.0) if m else 0.0
        if avail >= min_gb:
            return
        log(f"waiting for {min_gb:g} GB available memory (currently {avail:.1f} GB)")
        time.sleep(5)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def run(cmd, *, cwd=None, env=None, capture=True, timeout=None):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=capture, text=True, timeout=timeout)


def fetch(port, path, cookie=None, headers=None, method="GET", body=None, now_header=True, host=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    h = {"host": host or f"127.0.0.1:{port}"}
    if cookie:
        h["cookie"] = cookie
    if now_header:
        h["x-vtodo-now"] = str(FIXED_SEC)
    if headers:
        h.update(headers)
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    raw = r.read()
    raw_headers = r.getheaders()
    status = r.status
    c.close()
    for _ in range(4):
        if not (len(raw) > 2 and raw[0] == 0x1F and raw[1] == 0x8B):
            break
        import gzip
        try:
            raw = gzip.decompress(raw)
        except Exception:
            break
    if not any(k.lower() == "content-length" for k, _ in raw_headers):
        raw_headers.append(("content-length", str(len(raw))))
    if any(k.lower() == "content-encoding" for k, _ in raw_headers):
        raw_headers = [(k, v) for k, v in raw_headers if k.lower() != "content-encoding"]
    return {"status": status, "headers": raw_headers, "body": raw}


class FakeResend:
    """Loopback Resend stand-in. Records payloads and can fail/hang on demand."""
    def __init__(self):
        self.requests = []
        self.fail = False
        self.delay = 0.0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("content-length", "0"))
                raw = self.rfile.read(length)
                try:
                    outer.requests.append(json.loads(raw.decode("utf-8")))
                except Exception:
                    outer.requests.append({"raw": raw.decode("utf-8", "replace")})
                if outer.delay:
                    time.sleep(outer.delay)
                try:
                    if outer.fail:
                        self.send_response(500)
                        self.end_headers()
                        self.wfile.write(b'{"error":"test failure"}')
                    else:
                        self.send_response(200)
                        self.send_header("content-type", "application/json")
                        self.end_headers()
                        self.wfile.write(b'{"id":"fake-email-id"}')
                except Exception:
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/emails"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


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
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"
VJOURNAL_URL = "https://journal.crowder.cloud/"
WORK = Path(os.environ["CHECK_PAGES_WORK"])
STATIC_ROOT = WORK / "static"
EMAIL_BACKEND = "fake_mail.FakeResendBackend"
DEFAULT_FROM_EMAIL = "vtodo <noreply@example.com>"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
'''

FAKE_MAIL_PY = '''import json
import os
import urllib.request
from django.core.mail.backends.base import BaseEmailBackend

class FakeResendBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        sent = 0
        for m in email_messages:
            payload = {"from": m.from_email, "to": list(m.to), "subject": m.subject, "text": m.body}
            req = urllib.request.Request(
                os.environ["RESEND_FAKE_URL"],
                data=json.dumps(payload).encode("utf-8"),
                headers={"content-type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=float(os.environ.get("RESEND_TIMEOUT_SEC", "5"))) as r:
                    if r.status < 200 or r.status >= 300:
                        raise RuntimeError(f"Resend answered {r.status}")
            except Exception:
                if not self.fail_silently:
                    raise
            sent += 1
        return sent
'''

FREEZE_ASGI_PY = '''import datetime
import os
import time as _time
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "pages_settings")
import django
django.setup()
from django.utils import timezone
FIXED = datetime.datetime.fromtimestamp(int(os.environ["FIXED_NOW_MS"]) / 1000, datetime.timezone.utc)
timezone.now = lambda: FIXED
_real_time = _time.time
_time.time = lambda: FIXED.timestamp()
import django.template.defaulttags as dtt
class _DT:
    @staticmethod
    def now(tz=None):
        return FIXED.astimezone(tz) if tz else FIXED.replace(tzinfo=None)
dtt.datetime = _DT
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


class Servers:
    def __init__(self, *, work: Path, pg_name: str, pg_port: int, resend_url: str = "", resend_timeout_ms: int = 5000,
                 antigen_issuer: str = "", antigen_client_id: str = "vtodo-test-client", antigen_client_secret: str = "vtodo-test-secret"):
        self.work = work
        self.pg_name = pg_name
        self.pg_port = pg_port
        self.resend_url = resend_url
        self.resend_timeout_ms = resend_timeout_ms
        self.antigen_issuer = antigen_issuer
        self.antigen_client_id = antigen_client_id
        self.antigen_client_secret = antigen_client_secret
        self.django_port = free_port()
        self.worker_port = free_port()
        self.django_proc = None
        self.worker_proc = None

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
            "RESEND_FAKE_URL": self.resend_url,
            "RESEND_TIMEOUT_SEC": str(self.resend_timeout_ms / 1000.0),
        })
        logf = open(self.work / "django.log", "w")
        args = [VENV_PY, "-m", "uvicorn", "freeze_asgi:application", "--host", "127.0.0.1", "--port", str(self.django_port), "--log-level", "warning"]
        self.django_proc = subprocess.Popen(args, cwd=APP, env=env, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.time() + 90
        while time.time() < deadline:
            if self.django_proc.poll() is not None:
                raise RuntimeError(f"django exited ({self.django_proc.returncode}):\n{(self.work / 'django.log').read_text()[-2000:]}")
            try:
                if fetch(self.django_port, "/up/", now_header=False)["status"] == 200:
                    return
            except Exception:
                pass
            time.sleep(0.25)
        raise RuntimeError("django did not become ready")

    def start_worker(self):
        env = os.environ.copy()
        env["PATH"] = os.path.expanduser("~/.blood/bin") + os.pathsep + env.get("PATH", "")
        ready = self.work / "worker-ready"
        state = self.work / "worker-state"
        args = [
            "node", os.path.join(ROOT, "dev", "serve_pages.mjs"),
            "--port", str(self.worker_port), "--state", str(state),
            "--public-url", f"http://127.0.0.1:{self.worker_port}",
            "--old-origin", "http://vtodo.old.localhost",
            "--vjournal-url", "https://journal.crowder.cloud/",
            "--time-zone", "UTC", "--admin-emails", "owner@example.test",
            "--fixed-now", str(FIXED_MS), "--ready", str(ready),
            "--resend-fake-url", self.resend_url,
            "--resend-timeout-ms", str(self.resend_timeout_ms),
            "--antigen-issuer", self.antigen_issuer,
            "--antigen-client-id", self.antigen_client_id,
            "--antigen-client-secret", self.antigen_client_secret,
        ]
        logf = open(self.work / "worker.log", "w")
        self.worker_proc = subprocess.Popen(args, cwd=ROOT, env=env, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.time() + 120
        while time.time() < deadline:
            if self.worker_proc.poll() is not None:
                raise RuntimeError(f"worker exited ({self.worker_proc.returncode}):\n{(self.work / 'worker.log').read_text()[-2000:]}")
            if ready.exists():
                try:
                    if fetch(self.worker_port, "/up")["status"] == 200:
                        return
                except Exception:
                    pass
            time.sleep(0.25)
        raise RuntimeError("worker server did not become ready")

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


class Pair:
    def __init__(self, *, seed_extra_env=None, resend_url="", resend_timeout_ms=5000, antigen_issuer=""):
        self.seed_extra_env = seed_extra_env or {}
        self.resend_url = resend_url
        self.resend_timeout_ms = resend_timeout_ms
        self.antigen_issuer = antigen_issuer
        self.work = WORK
        self.pg_name = None
        self.pg_port = None
        self.servers = None
        self.sessions = None
        self.meta = None

    def __enter__(self):
        wait_memory(3.0)
        if self.work.exists():
            shutil.rmtree(self.work)
        self.work.mkdir(parents=True)
        (self.work / "pages_settings.py").write_text(SETTINGS_PY)
        (self.work / "fake_mail.py").write_text(FAKE_MAIL_PY)
        (self.work / "freeze_asgi.py").write_text(FREEZE_ASGI_PY)
        pg_name = f"vtodo-action-pg-{os.getpid()}-{os.urandom(2).hex()}"
        self.pg_name = pg_name
        pg_port = free_port()
        self.pg_port = pg_port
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
        deadline = time.time() + 90
        while time.time() < deadline:
            if run(["docker", "exec", pg_name, "pg_isready", "-U", "postgres"]).returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("throwaway Postgres did not become ready")
        servers = Servers(work=self.work, pg_name=pg_name, pg_port=pg_port, resend_url=self.resend_url, resend_timeout_ms=self.resend_timeout_ms, antigen_issuer=self.antigen_issuer)
        self.servers = servers
        db_env = os.environ.copy()
        db_env.update({
            "DJANGO_SETTINGS_MODULE": "pages_settings",
            "CHECK_PAGES_WORK": str(self.work),
            "FIXED_NOW_MS": str(FIXED_MS),
            "PYTHONPATH": f"{self.work}:{APP}",
            "DATABASE_URL": f"postgres://postgres:pages@127.0.0.1:{pg_port}/vtodo",
            "SECRET_KEY": "check-pages-secret-key-not-production-0123456789",
            "INTEGRATIONS_ENCRYPTION_KEY": "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=",
            "ADMIN_EMAILS": "owner@example.test",
            "VTODO_API_URL": f"http://127.0.0.1:{servers.worker_port}",
            "RESEND_FAKE_URL": self.resend_url,
            "RESEND_TIMEOUT_SEC": str(self.resend_timeout_ms / 1000.0),
            "DB_POOL": "False",
            **self.seed_extra_env,
        })
        self.db_env = db_env
        for args in (["manage.py", "migrate", "--noinput"], ["manage.py", "collectstatic", "--noinput", "--clear", "-v", "0"]):
            r = run([VENV_PY, *args], cwd=APP, env=db_env)
            if r.returncode:
                raise RuntimeError(f"Django {' '.join(args)} failed:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
        r = run([VENV_PY, os.path.join(HERE, "seed_pages.py")], cwd=APP, env=db_env)
        if r.returncode:
            raise RuntimeError(f"seed failed:\n{r.stdout[-2000:]}\n{r.stderr[-4000:]}")
        log(r.stdout.strip())
        self.meta = json.loads((self.work / "meta.json").read_text())
        self.sessions = self.meta["sessions"]
        dump = self.work / "dump"
        r = run([VENV_PY, os.path.join(ROOT, "move", "export.py"), "--out", str(dump)], cwd=APP, env=db_env)
        if r.returncode:
            raise RuntimeError(f"export failed:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
        servers.start_django()
        servers.start_worker()
        r = run([
            VENV_PY, os.path.join(ROOT, "move", "load.py"), "--url", f"http://127.0.0.1:{servers.worker_port}",
            "--dump", str(dump), "--token", "test-loader-secret", "--run", f"actions-{os.getpid()}", "--batch", "40",
        ], cwd=APP, env=db_env)
        if r.returncode:
            raise RuntimeError(f"load failed:\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}")
        co = http.client.HTTPConnection("127.0.0.1", servers.worker_port, timeout=60)
        co.request("POST", "/_load/open", body="{}", headers={"content-type": "application/json", "x-loader-token": "test-loader-secret"})
        ro = co.getresponse(); rb = ro.read(); co.close()
        if ro.status != 200:
            raise RuntimeError(f"open failed {ro.status}: {rb[:500]!r}")
        stmts = []
        for ws in self.meta["worker_sessions"]:
            data = ws["data"].replace("'", "''")
            stmts.append(f"INSERT OR REPLACE INTO django_session (session_key, session_data, expire_date) VALUES ('{ws['key']}', '{data}', '{ws['expires']}')")
        c = http.client.HTTPConnection("127.0.0.1", servers.worker_port, timeout=60)
        c.request("POST", "/_load/test/migration", body=json.dumps({"migrations": json.dumps([{"version": 100101, "name": "pages_sessions", "statements": stmts}])}),
                  headers={"content-type": "application/json", "x-loader-token": "test-loader-secret", "x-vtodo-now": str(FIXED_SEC)})
        rr = c.getresponse(); rb = rr.read(); c.close()
        if rr.status != 200:
            raise RuntimeError(f"worker sessions failed {rr.status}: {rb[:500]!r}")
        return self

    def __exit__(self, *exc):
        if self.servers:
            self.servers.stop()
        if self.pg_name:
            run(["docker", "rm", "-f", "-v", self.pg_name])
        if self.work.exists():
            shutil.rmtree(self.work, ignore_errors=True)
        return False

    def cookiejar(self, role_key, side):
        tok = self.sessions[role_key]["django" if side == "django" else "port"] if role_key else None
        return CookieJar(tok)

    def export_django(self):
        out = self.work / "final-django"
        if out.exists():
            shutil.rmtree(out)
        r = run([VENV_PY, os.path.join(ROOT, "move", "export.py"), "--out", str(out)], cwd=APP, env=self.db_env)
        if r.returncode:
            raise RuntimeError(f"final export failed: {r.stdout[-1000:]} {r.stderr[-1000:]}")
        return out


class CookieJar:
    def __init__(self, session=None):
        self.cookies = {}
        if session:
            self.cookies["sessionid"] = session

    def header(self):
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items())

    def update(self, resp):
        for k, v in resp.get("headers", []):
            if k.lower() != "set-cookie":
                continue
            first = v.split(";", 1)[0]
            if "=" not in first:
                continue
            name, val = first.split("=", 1)
            if val == "" or "Max-Age=0" in v:
                self.cookies.pop(name, None)
            else:
                self.cookies[name] = val

    def set(self, name, val):
        self.cookies[name] = val

    def get(self, name):
        return self.cookies.get(name)
