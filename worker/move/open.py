#!/usr/bin/env python3
"""Verify against the OLD Django database (full check), then open the loaded app.
There is no force option; open refuses once ever opened, and load refuses afterwards."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import obj  # noqa: E402
import verify  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--token", default="")
    ap.add_argument("--token-file", default="")
    args = ap.parse_args()
    token = args.token or (Path(args.token_file).expanduser().read_text().strip() if args.token_file else "")
    if not token:
        raise SystemExit("a loader token is required (--token or --token-file)")
    st = obj.state(args.url, token)
    if st.get("load_finalized") or st.get("ever_opened"):
        raise SystemExit("open refused: the new app is already open (no force option)")
    if not st.get("loaded"):
        raise SystemExit("open refused: load is not finished")
    mark = obj.timing_mark()
    res = verify.run_verify(args.url, token, quiet=True)
    if not res["ok"]:
        for p in res["problems"]:
            print("verify: " + p, file=sys.stderr)
        raise SystemExit(f"open refused: verification failed with {res['problem_count']} problem(s)")
    out = obj.open_app(args.url, token)
    timing = obj.timing_since(mark)
    print(json.dumps({"step": "open", "ok": True, "opened_at": out.get("opened_at"), "verified_rows": res["rows"], "verified_tables": res["tables"], "verified_sequences": res["sequences"],
                      "calls": timing["calls"], "max_call_ms": timing["max_call_ms"], "p95_call_ms": timing["p95_call_ms"], "over_50ms": timing["over_50ms"]}, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
