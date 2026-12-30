#!/usr/bin/env python3
"""Close the open app (503 With Retry-After everywhere), ending live connections."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import obj  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--token", default="")
    ap.add_argument("--token-file", default="")
    args = ap.parse_args()
    token = args.token or (Path(args.token_file).expanduser().read_text().strip() if args.token_file else "")
    if not token:
        raise SystemExit("a loader token is required (--token or --token-file)")
    out = obj.close_app(args.url, token)
    st = obj.state(args.url, token)
    print(json.dumps({"step": "close", "ok": True, "closed": st.get("closed"), "closed_at": st.get("closed_at"), "sockets": st.get("sockets"), "already": out.get("already")}, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
