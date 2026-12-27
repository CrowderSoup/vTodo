"""Small HTTP client for the Worker's protected `/_load/*` move routes."""
from __future__ import annotations

import gzip
import json
import urllib.error
import urllib.request


def call(base: str, token: str, method: str, path: str, body=None, timeout: int = 120):
    data = None if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(base.rstrip("/") + "/" + path.lstrip("/"), data=data, method=method)
    req.add_header("x-loader-token", token)
    if data is not None:
        req.add_header("content-type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            raw = res.read()
            status = res.status
            headers = res.headers
    except urllib.error.HTTPError as e:
        raw = e.read()
        status = e.code
        headers = e.headers
    for _ in range(3):
        if raw[:2] != b"\x1f\x8b":
            break
        raw = gzip.decompress(raw)
    text = raw.decode("utf-8", "replace")
    try:
        parsed = json.loads(text)
    except Exception:
        parsed = None
    return status, parsed, text, headers


def require_ok(base: str, token: str, method: str, path: str, body=None):
    status, parsed, text, _ = call(base, token, method, path, body)
    if status != 200 or parsed is None:
        raise RuntimeError(f"{method} {path}: HTTP {status} {text[:400]}")
    return parsed


def state(base: str, token: str):
    return require_ok(base, token, "GET", "/_load/state")


def dump_table(base: str, token: str, table: str, limit: int = 200):
    cols = None
    rows = []
    after = ""
    while True:
        page = require_ok(base, token, "POST", "/_load/dump", {"table": table, "after": after, "limit": limit})
        if page.get("ok") is not True:
            raise RuntimeError(f"dump {table}: {page}")
        if cols is None:
            cols = page.get("columns", [])
        elif cols != page.get("columns", []):
            raise RuntimeError(f"dump {table}: columns changed between pages")
        rows.extend(page.get("rows", []))
        if page.get("done"):
            break
        nxt = str(page.get("next_after", ""))
        if not nxt or nxt == after:
            raise RuntimeError(f"dump {table}: cursor stuck at {after!r}")
        after = nxt
    return cols or [], rows


def sequences(base: str, token: str):
    data = require_ok(base, token, "GET", "/_load/sequences")
    return {s["name"]: int(s["seq"]) for s in data.get("sequences", [])}


def open_app(base: str, token: str):
    status, parsed, text, _ = call(base, token, "POST", "/_load/open", {})
    if status != 200 or not parsed or parsed.get("ok") is not True:
        raise RuntimeError(f"open refused: HTTP {status} {text[:400]}")
    return parsed


def close_app(base: str, token: str):
    status, parsed, text, _ = call(base, token, "POST", "/_load/close", {})
    if status != 200 or not parsed or parsed.get("ok") is not True:
        raise RuntimeError(f"close refused: HTTP {status} {text[:400]}")
    return parsed


def reopen_app(base: str, token: str):
    status, parsed, text, _ = call(base, token, "POST", "/_load/reopen", {})
    if status != 200 or not parsed or parsed.get("ok") is not True:
        raise RuntimeError(f"reopen refused: HTTP {status} {text[:400]}")
    return parsed
