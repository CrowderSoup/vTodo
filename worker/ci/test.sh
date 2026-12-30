#!/usr/bin/env bash
# Everything the build machine checks before a deploy: the units, then the whole Worker on this machine.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p /tmp/opencode
npm test
python3 ../scripts/vsuite_theme.py --check
for check in domain sign_in t03 t23 gate closed routes fixes attach_race bulk_done dump limits outbox_down import t5; do
  echo "== $check"; node "dev/check_$check.mjs"
done
