"""Small HTTP client for the Worker's protected `/_load/*` move routes."""
from __future__ import annotations

import gzip
import hashlib
import json
import time
import urllib.error
import urllib.request

CALL_TIMES = []
# Cloudflare refuses Python's own user agent (403, error 1010).
USER_AGENT = "vtodo-move/1"


def timing_mark():
    return len(CALL_TIMES)


def timing_since(mark):
    rows = CALL_TIMES[mark:]
    if not rows:
        return {"calls": 0, "max_call_ms": 0.0, "p95_call_ms": 0.0, "over_50ms": 0}
    vals = sorted(rows)
    p95 = vals[min(len(vals) - 1, int((len(vals) - 1) * 0.95))]
    return {
        "calls": len(rows),
        "max_call_ms": round(max(rows) * 1000, 1),
        "p95_call_ms": round(p95 * 1000, 1),
        "over_50ms": sum(1 for x in rows if x > 0.05),
    }


def call(base: str, token: str, method: str, path: str, body=None, timeout: int = 120):
    started = time.perf_counter()
    data = None if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(base.rstrip("/") + "/" + path.lstrip("/"), data=data, method=method)
    req.add_header("user-agent", USER_AGENT)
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
    finally:
        CALL_TIMES.append(time.perf_counter() - started)
    # Cloudflare/Workers may gzip one layer; more than one is a bug and must not be hidden.
    if raw[:2] == b"\x1f\x8b":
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


def dump_table(base: str, token: str, table: str, limit: int = 2000):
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


BASELINE_CHUNK = 1_000_000


def baseline_text(manifest):
    data = {"tables": {t["name"]: t["rows"] for t in manifest["tables"]}}
    return json.dumps(data, ensure_ascii=True, separators=(",", ":"))


def baseline_chunks(manifest):
    text = baseline_text(manifest)
    return json.dumps([text[i:i + BASELINE_CHUNK] for i in range(0, len(text), BASELINE_CHUNK)], ensure_ascii=True, separators=(",", ":"))


def baseline_payload(manifest):
    text = baseline_text(manifest)
    chunks = [text[i:i + BASELINE_CHUNK] for i in range(0, len(text), BASELINE_CHUNK)]
    return json.dumps(chunks, ensure_ascii=True, separators=(",", ":")), hashlib.sha256(text.encode("utf-8")).hexdigest()


def baseline_parts(manifest):
    text = baseline_text(manifest)
    chunks = [text[i:i + BASELINE_CHUNK] for i in range(0, len(text), BASELINE_CHUNK)]
    return chunks, hashlib.sha256(text.encode("utf-8")).hexdigest()


def _baseline_slot(data, name):
    slot = data.get(name) or {}
    if not isinstance(slot, dict):
        raise RuntimeError(f"back baseline {name} has an unexpected shape")
    if not slot.get("present"):
        return None
    chunks = slot.get("chunks")
    if not isinstance(chunks, list):
        raise RuntimeError(f"back baseline {name} has no chunks")
    text = "".join(str(c) for c in chunks)
    sha = str(slot.get("sha") or "")
    if not sha or hashlib.sha256(text.encode("utf-8")).hexdigest() != sha:
        raise RuntimeError(f"back baseline {name} checksum is wrong")
    try:
        return json.loads(text)
    except Exception as e:
        raise RuntimeError(f"back baseline {name} is not JSON: {e}")


def back_baseline(base: str, token: str):
    data = require_ok(base, token, "GET", "/_load/back_baseline")
    if data.get("ok") is not True:
        raise RuntimeError(f"back baseline: {data}")
    return {"complete": _baseline_slot(data, "complete"), "pending": _baseline_slot(data, "pending")}


def put_back_baseline(base: str, token: str, baseline, slot="pending"):
    text = json.dumps(baseline, ensure_ascii=True, separators=(",", ":"))
    chunks = [text[i:i + BASELINE_CHUNK] for i in range(0, len(text), BASELINE_CHUNK)]
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    data = require_ok(base, token, "POST", "/_load/back_baseline", {"chunks": json.dumps(chunks, ensure_ascii=True, separators=(",", ":")), "slot": slot, "sha": sha})
    if data.get("ok") is not True:
        raise RuntimeError(f"put back baseline: {data}")


def promote_back_baseline(base: str, token: str):
    data = require_ok(base, token, "POST", "/_load/back_baseline", {"action": "promote"})
    if data.get("ok") is not True or data.get("promoted") is not True:
        raise RuntimeError(f"promote back baseline: {data}")
