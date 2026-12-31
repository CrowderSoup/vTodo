#!/usr/bin/env bash
# Everything the build machine checks before a deploy: the units, then the built Worker on this machine.
set -euo pipefail
cd "$(dirname "$0")/.."
npm test
python3 ../scripts/vsuite_theme.py --check
for check in tests/checks/*.mjs; do
  echo "== $(basename "$check" .mjs)"; node "$check"
done
