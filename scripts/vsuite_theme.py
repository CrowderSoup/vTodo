"""Copy vSuite's shared theme into vTodo, or check the copy.

vTodo and vJournal share their colours, type and frame. They live in the
vJournal repository (packages/theme). vTodo keeps a copy of the files it
uses in static/vendor/vsuite-theme/, with SOURCE.json saying which vJournal
commit they came from and each file's sha256.

    uv run python scripts/vsuite_theme.py ../vJournal   # update from a checkout
    uv run python scripts/vsuite_theme.py --check       # the copy is untouched

Never edit the copies: change packages/theme in vJournal, then update.
tests/test_vsuite_theme.py runs the check in CI.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

FILES = ["tokens.css", "frame.css"]
VENDOR = Path(__file__).resolve().parent.parent / "static" / "vendor" / "vsuite-theme"
SOURCE = VENDOR / "SOURCE.json"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def update(checkout):
    theme = Path(checkout) / "packages" / "theme"
    if not theme.is_dir():
        sys.exit(f"No packages/theme in {checkout}: pass a vJournal checkout.")
    commit = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    dirty = subprocess.run(
        ["git", "-C", str(checkout), "status", "--porcelain", "--", "packages/theme"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if dirty:
        sys.exit("packages/theme has uncommitted changes in that checkout: commit them first.")
    VENDOR.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        shutil.copyfile(theme / name, VENDOR / name)
    SOURCE.write_text(
        json.dumps(
            {
                "from": "vJournal packages/theme",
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
        return ["static/vendor/vsuite-theme/SOURCE.json is missing"]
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
