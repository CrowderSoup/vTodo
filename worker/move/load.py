#!/usr/bin/env python3
"""Loads a vTodo Django export into the Worker's single SQLite Durable Object through the
protected `/_load/*` route, in repeatable steps. Safe to rerun: the object skips a step it has
already applied (same table, cursor and row checksum) and refuses a changed step.

Run from a laptop against a local/deployed Worker whose LOADER_TOKEN is set. No production
credentials live here. Example:
  python3 move/load.py --url http://127.0.0.1:8787 --dump ./dump --run move-2026-12-26 \
      --token-file ~/.vtodo-loader-token --batch 4 --verify
"""
import argparse
import gzip
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
import obj


TIMING = []
# Cloudflare refuses Python's own user agent (403, error 1010).
USER_AGENT = "vtodo-move/1"


def call(base, token, method, path, body=None):
    started = time.perf_counter()
    try:
        return _call(base, token, method, path, body)
    finally:
        detail = ""
        if isinstance(body, dict):
            detail = f"{body.get('table', '')}@{body.get('cursor', '')}" if "cursor" in body else str(body.get("run", ""))
        TIMING.append((time.perf_counter() - started, path, detail))


def _call(base, token, method, path, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(base.rstrip("/") + "/" + path.lstrip("/"), data=data, method=method)
    req.add_header("user-agent", USER_AGENT)
    req.add_header("x-loader-token", token)
    if data is not None:
        req.add_header("content-type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=120) as res:
            payload = res.read()
            for _ in range(3):
                if payload[:2] != b"\x1f\x8b":
                    break
                payload = gzip.decompress(payload)
            raw = payload.decode("utf-8")
    except urllib.error.HTTPError as e:
        payload = e.read()
        for _ in range(3):
            if payload[:2] != b"\x1f\x8b":
                break
            payload = gzip.decompress(payload)
        raise SystemExit(f"{path}: HTTP {e.code} {payload.decode('utf-8', 'replace')[:300]}")
    try:
        return json.loads(raw)
    except ValueError:
        raise SystemExit(f"{path}: non-JSON answer {raw[:300]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--dump", required=True)
    ap.add_argument("--token", default="")
    ap.add_argument("--token-file", default="")
    ap.add_argument("--run", required=True)
    ap.add_argument("--batch", type=int, default=2000, help="rows per step (1,000 to 3,000; default 2,000)")
    ap.add_argument("--max-bytes", type=int, default=5 * 1024 * 1024, help="row JSON bytes per step (at most 5 MB)")
    ap.add_argument("--stop-after", type=int, default=0, help="stop after this many step calls (0 = all)")
    ap.add_argument("--no-finish", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--timing-report", action="store_true")
    args = ap.parse_args()
    token = args.token or (Path(args.token_file).expanduser().read_text().strip() if args.token_file else "")
    if not token:
        raise SystemExit("a loader token is required (--token or --token-file)")
    dump = Path(args.dump).resolve()
    manifest = json.loads((dump / "manifest.json").read_text(encoding="utf-8"))
    by_name = {t["name"]: t for t in manifest["tables"]}
    order = [t for group in manifest["order"] for t in group]

    begin = call(args.url, token, "POST", "_load/begin", {"run": args.run, "manifest_hash": manifest["sha256"]})
    if not begin.get("ok"):
        raise SystemExit(f"begin refused: {begin}")

    calls = 0
    steps = 0
    batch_rows = max(1, min(args.batch, 3000))
    batch_bytes = max(1, min(args.max_bytes, 5 * 1024 * 1024))
    for tname in order:
        t = by_name.get(tname)
        if not t or t["count"] == 0:
            continue
        lines = (dump / "tables" / f"{tname}.jsonl").read_text(encoding="utf-8").splitlines()
        if len(lines) != t["count"]:
            raise SystemExit(f"{tname}: dump has {len(lines)} rows, manifest says {t['count']}")
        i = 0
        while i < len(lines):
            if args.stop_after and calls >= args.stop_after:
                print(f"stopped halfway after {calls} step calls ({steps} applied); rerun the same command to resume")
                return 0
            chunk = []
            chunk_bytes = 2
            while i < len(lines) and len(chunk) < batch_rows:
                one = len(lines[i].encode("utf-8")) + (1 if chunk else 0)
                if chunk and chunk_bytes + one > batch_bytes:
                    break
                chunk.append(lines[i])
                chunk_bytes += one
                i += 1
            rows_json = "[" + ",".join(chunk) + "]"
            out = call(args.url, token, "POST", "_load/step", {
                "run": args.run, "table": tname, "cursor": i - len(chunk), "rows": rows_json,
            })
            calls += 1
            if not out.get("ok"):
                raise SystemExit(f"step refused for {tname}@{i - len(chunk)}: {out}")
            if not out.get("replayed"):
                steps += 1
    if args.no_finish:
        print(f"loaded {steps} new steps ({calls} calls); finish skipped")
        return 0
    expected = {t["name"]: t["count"] for t in manifest["tables"]}
    sequences = {t["name"]: t["sequence"] for t in manifest["tables"] if t.get("sequence")}
    chunks, baseline_sha = obj.baseline_parts(manifest)
    begin_base = call(args.url, token, "POST", "_load/back_baseline", {"action": "begin", "slot": "complete"})
    if not begin_base.get("ok"):
        raise SystemExit(f"baseline begin refused: {begin_base}")
    for idx, chunk in enumerate(chunks):
        part = call(args.url, token, "POST", "_load/back_baseline", {"action": "chunk", "slot": "complete", "index": idx, "chunk": chunk})
        if not part.get("ok"):
            raise SystemExit(f"baseline chunk {idx} refused: {part}")
    commit = call(args.url, token, "POST", "_load/back_baseline", {"action": "commit", "slot": "complete", "count": len(chunks), "sha": baseline_sha})
    if not commit.get("ok"):
        raise SystemExit(f"baseline commit refused: {commit}")
    fin = call(args.url, token, "POST", "_load/finish", {"run": args.run, "expected": json.dumps(expected, separators=(",", ":")), "sequences": json.dumps(sequences, separators=(",", ":"))})
    if not fin.get("ok"):
        raise SystemExit(f"finish refused: {fin}")
    print(f"finished: {fin['tables']} tables, {fin['rows']} rows, {fin['sequences']} sequences seeded ({steps} new steps, {calls} calls)")
    if args.verify:
        failed = 0
        for t in manifest["tables"]:
            exp = {str(k): str(h) for k, h in t["rows"]}
            seen = set()
            changed, extra = [], []
            after = ""
            pages = 0
            total = 0
            while True:
                page = call(args.url, token, "POST", "_load/verify", {
                    "table": t["name"], "pk": t["pk"], "after": after, "max_bytes": 5 * 1024 * 1024,
                })
                if not page.get("ok"):
                    raise SystemExit(f"verify refused {t['name']}: {page}")
                pages += 1
                for pk, h in zip(page["pks"], page["hashes"]):
                    pk = str(pk)
                    total += 1
                    if pk in exp:
                        seen.add(pk)
                        if exp[pk] != str(h):
                            changed.append(pk)
                    else:
                        extra.append(pk)
                if page.get("done"):
                    break
                nxt = page.get("next_after", "")
                if not nxt or nxt == after:
                    raise SystemExit(f"verify page cursor stuck on {t['name']}")
                after = nxt
            missing = [k for k in exp if k not in seen]
            if missing or changed or extra:
                failed += 1
                print(f"verify FAILED {t['name']}: missing={missing[:5]} changed={changed[:5]} extra={extra[:5]}")
        if failed:
            raise SystemExit(f"verify: {failed} table(s) differed")
        print(f"verified row by row in bounded pages: {len(manifest['tables'])} tables")
    if args.timing_report:
        vals = sorted(x[0] for x in TIMING)
        p95 = vals[min(len(vals) - 1, int((len(vals) - 1) * 0.95))] if vals else 0
        slowest = sorted(TIMING, key=lambda x: x[0], reverse=True)[:5]
        print("LOAD_TIMING " + json.dumps({
            "calls": len(vals),
            "max_call_ms": round((max(vals) if vals else 0) * 1000, 1),
            "p95_call_ms": round(p95 * 1000, 1),
            "over_50ms": sum(1 for x in vals if x > 0.05),
            "slowest": [{"ms": round(x[0] * 1000, 1), "path": x[1], "at": x[2]} for x in slowest],
        }, separators=(",", ":")))


if __name__ == "__main__":
    main()
