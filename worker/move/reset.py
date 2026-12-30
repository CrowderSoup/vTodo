#!/usr/bin/env python3
"""Give up a load that was started but never opened, so load.py can load a newer export
under a new --run. Refused once the app has ever been opened, also after close; there is
no force option. Empties the half-loaded tables and load state inside the object while the
app stays closed. Requires the loader token."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import obj  # noqa: E402


def main():
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--url", required=True)
    ap.add_argument("--token", default="")
    ap.add_argument("--token-file", default="")
    ap.add_argument("--run", required=True, help="the started run to give up")
    args = ap.parse_args()
    token = args.token or (Path(args.token_file).expanduser().read_text().strip() if args.token_file else "")
    if not token:
        raise SystemExit("a loader token is required (--token or --token-file)")
    status, parsed, text, _ = obj.call(args.url, token, "POST", "/_load/reset", {"run": args.run})
    if status != 200 or not parsed or parsed.get("ok") is not True or parsed.get("reset") is not True:
        raise SystemExit(f"reset refused: HTTP {status}: {text[:300]}")
    print(f"reset: run {args.run} given up; the app stays closed until a new run is loaded and opened")


if __name__ == "__main__":
    main()
