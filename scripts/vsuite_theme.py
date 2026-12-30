"""Copy vSuite's shared theme and editor into vTodo, or check the copy.

vTodo and vJournal share their colours, type, frame and Markdown editor.
They live in the vJournal repository: packages/theme, and the editor built
from packages/editor (server/static/web/vsuite-editor.js). vTodo keeps a
copy of the files it uses in worker/static/vendor/vsuite-theme/, with SOURCE.json
saying which vJournal commit they came from and each file's sha256.

    python3 scripts/vsuite_theme.py ../vJournal   # update from a checkout
    python3 scripts/vsuite_theme.py --check       # the copy is untouched

Never edit the copies: change them in vJournal (and rebuild its web
assets, for the editor), then update.
worker/ci/test.sh runs the check in CI.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

# Each copied file, and where it is in vJournal.
SOURCES = {
    "tokens.css": "packages/theme/tokens.css",
    "frame.css": "packages/theme/frame.css",
    "editor.css": "packages/theme/editor.css",
    "vsuite-editor.js": "server/static/web/vsuite-editor.js",
}
FILES = list(SOURCES)
VENDOR = Path(__file__).resolve().parent.parent / "worker" / "static" / "vendor" / "vsuite-theme"
SOURCE = VENDOR / "SOURCE.json"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def update(checkout):
    root = Path(checkout)
    missing = [path for path in SOURCES.values() if not (root / path).is_file()]
    if missing:
        sys.exit(f"No {', '.join(missing)} in {checkout}: pass a vJournal checkout.")
    commit = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    dirty = subprocess.run(
        ["git", "-C", str(checkout), "status", "--porcelain", "--", *SOURCES.values()],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if dirty:
        sys.exit("Those files have uncommitted changes in that checkout: commit them first.")
    VENDOR.mkdir(parents=True, exist_ok=True)
    for name, path in SOURCES.items():
        shutil.copyfile(root / path, VENDOR / name)
    SOURCE.write_text(
        json.dumps(
            {
                "from": "vJournal",
                "sources": SOURCES,
                "commit": commit,
                "files": {name: sha256(VENDOR / name) for name in FILES},
            },
            indent=2,
        )
        + "\n"
    )
    print(f"Copied {', '.join(FILES)} from vJournal {commit[:10]}.")


def problems():
    """What's wrong with the copy, or [] when it's as SOURCE.json says."""
    if not SOURCE.exists():
        return ["worker/static/vendor/vsuite-theme/SOURCE.json is missing"]
    source = json.loads(SOURCE.read_text())
    found = []
    if sorted(source.get("files", {})) != sorted(FILES):
        found.append(f"SOURCE.json lists {sorted(source.get('files', {}))}, expected {FILES}")
    for name, expected in source.get("files", {}).items():
        path = VENDOR / name
        if not path.exists():
            found.append(f"{name} is missing")
        elif sha256(path) != expected:
            found.append(f"{name} was edited by hand: update it from vJournal instead")
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("checkout", nargs="?", help="a vJournal checkout to copy from")
    parser.add_argument("--check", action="store_true", help="check the copy instead")
    args = parser.parse_args()
    if args.check:
        found = problems()
        for problem in found:
            print(problem)
        sys.exit(1 if found else 0)
    if not args.checkout:
        parser.error("pass a vJournal checkout, or --check")
    update(args.checkout)


if __name__ == "__main__":
    main()
