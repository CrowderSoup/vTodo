#!/usr/bin/env bash
# The browser tests (tests/browser/) on what `npm run build` made. Pictures depend on the machine's fonts and browser, so they
# run in Playwright's own container: here through Docker, and on the build machine as the job's container.
# Anything after the command goes to Playwright: npm run browser -- --update-snapshots
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -d /ms-playwright ]; then exec npx --no-install playwright test -c tests/browser "$@"; fi
version=$(node -p 'require("@playwright/test/package.json").version')
exec docker run --rm --init --ipc=host --user "$(id -u):$(id -g)" -e HOME=/tmp -e BROWSER_WORKERS -v "$PWD:$PWD" -w "$PWD" \
  "mcr.microsoft.com/playwright:v$version-noble" npx --no-install playwright test -c tests/browser "$@"
