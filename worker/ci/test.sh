#!/usr/bin/env bash
# Everything the build machine checks before a deploy: the units, then the whole Worker on this machine.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p /tmp/opencode
npm test
python3 ../scripts/vsuite_theme.py --check
for check in rules signin_d1 oauth_d1 addresses jobs gate closed internal_routes access comments tags attachment_race bulk_done dump limits outbox_down calendar calendar_import speed; do
  echo "== $check"; node "tests/checks/$check.mjs"
done
