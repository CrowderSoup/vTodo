#!/usr/bin/env python3
"""The nightly export, now: for right after opening. Asks the app for it, says what it is
waiting for, waits until it is published and checks it with
vSuite-blood/common/backup/check_export.py.

    export R2_ENDPOINT=... R2_ACCESS_KEY_ID=... R2_SECRET_ACCESS_KEY=...     # may read the bucket
    python3 worker/move/export_now.py --url https://ADDRESS --token-file FILE --bucket vtodo-files
"""
import argparse
import http.client
import json
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "../../../vSuite-blood/common/backup"))
from backup import BackupError, fetch_verified_export
from s3 import ReadOnlyS3, S3Error

PATH = "/_load/export_now"


class Stop(Exception):
    pass


def run(app):
    p = argparse.ArgumentParser(description=f"{app}'s nightly export, now", allow_abbrev=False)
    p.add_argument("--url", required=True)
    p.add_argument("--bucket", required=True)
    p.add_argument("--token-file", help="the key of the move; or LOADER_TOKEN in the environment")
    p.add_argument("--wait", type=float, default=20, help="minutes")
    try:
        print(ask(app, p.parse_args()), flush=True)
    except (Stop, BackupError, S3Error, OSError, http.client.HTTPException) as e:
        sys.exit(f"export_now: {e}")


def ask(app, a):
    if a.token_file:
        with open(os.path.expanduser(a.token_file)) as f:
            key = f.read().strip()
    else:
        key = os.environ.get("LOADER_TOKEN", "").strip()
    if not key:
        raise Stop("--token-file or LOADER_TOKEN is needed")
    missing = [n for n in ("R2_ENDPOINT", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY") if not os.environ.get(n)]
    if missing:
        raise Stop("missing in the environment: " + ", ".join(missing))
    u = urllib.parse.urlsplit(a.url)
    if not u.hostname or (u.scheme != "https" and u.hostname not in ("127.0.0.1", "localhost")):
        raise Stop("--url has to begin with https://")
    s3 = ReadOnlyS3(*(os.environ[n] for n in ("R2_ENDPOINT", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY")), os.environ.get("R2_REGION", "auto"))
    until = time.time() + a.wait * 60

    def call(action):
        conn = (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(u.hostname, u.port, timeout=30)
        try:
            # Cloudflare refuses Python's own name (error 1010).
            conn.request("POST", PATH, json.dumps({"action": action}), {"content-type": "application/json", "x-loader-token": key, "user-agent": "vsuite-backup/1"})
            r = conn.getresponse()
            text = r.read(2000).decode("utf-8", "replace").strip()
        finally:
            conn.close()
        try:
            said = json.loads(text)
        except ValueError:
            said = None
        return r.status, said if isinstance(said, dict) else {}, text[:300]

    def refused(status, text):
        return Stop(f"{app} refuses: HTTP {status} {text}" + (" (the wrong key, no key set in the app, or the wrong address)" if status in (404, 405) else ""))

    def published():
        got = s3.get(a.bucket, "exports/latest.json")
        return json.loads(got["bytes"]).get("run") if got else None

    before = published()  # so that a key that can't read the bucket shows before anything is asked
    while True:
        status, said, text = call("ask")
        if status == 202:
            break
        if status != 409 or "running" not in text:
            raise refused(status, text)
        if time.time() > until:
            raise Stop("another export keeps running")
        waiting = said.get("waiting") or "the running export to finish"
        print(f"an export is running already; waiting for {waiting}; asking again after it", flush=True)
        time.sleep(5)
    print("asked; it starts within a minute", flush=True)
    last_wait = ""
    while True:
        time.sleep(2)
        try:
            status, said, text = call("state")
        except (OSError, http.client.HTTPException) as e:
            status, said, text = 0, {}, str(e)  # one lost answer is no reason to stop
        if status == 200 and said.get("state") == "failed":
            raise Stop(f"the export failed: {said.get('error')}. The one before, {before}, is still the newest")
        if status == 200 and said.get("state") == "done":
            break
        if status == 200 and said.get("state") in ("asked", "running"):
            what = said.get("waiting") or ("the minute timer to start the export" if said.get("state") == "asked" else "the export to finish")
            msg = f"{said.get('state')}: waiting for {what}"
            if msg != last_wait:
                print(msg, flush=True)
                last_wait = msg
        if status in (403, 404, 405):
            raise refused(status, text)
        if time.time() > until:
            raise Stop(f"not finished after {a.wait:g} minutes: HTTP {status} {text}")
    got = fetch_verified_export(s3, {"name": app, "bucket": a.bucket}, "exports/")
    if got["run"] == before:
        raise Stop(f"the app says it is done, but the newest export in {a.bucket} is still {before}")
    return f"export ok: {app} run={got['run']} rows={got['rows']} files={len(got['files'])}"


if __name__ == "__main__":
    run("vtodo")
