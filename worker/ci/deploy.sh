#!/usr/bin/env bash
# Puts what is checked out on Cloudflare: new database changes first, then the Worker, then a look whether it answers.
# Needs CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID. The app's own secrets stay on Cloudflare: a deploy keeps them,
# and stops when one is missing. Settings anybody may read are in production.json. PRODUCTION_EXTRA (JSON) has the private
# ones; they go along as secrets, because `cf deploy` prints every other setting and anybody can read the deploy's log.
set -euo pipefail
cd "$(dirname "$0")/.."
exec node - <<'JS'
const { execFileSync } = require("node:child_process");
const { mkdtempSync, readFileSync, rmSync, writeFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const settings = JSON.parse(readFileSync("production.json", "utf8"));
const extra = JSON.parse(process.env.PRODUCTION_EXTRA || "{}");
const hidden = ["ADMIN_EMAILS", "HEARTBEAT_URL"];
const missing = hidden.filter((k) => !extra[k]);
if (missing.length) { console.error("PRODUCTION_EXTRA lacks " + missing.join(", ")); process.exit(1); }
const rev = execFileSync("git", ["rev-parse", "--short=12", "HEAD"], { encoding: "utf8" }).trim();
const env = { ...process.env, ...settings, SENTRY_RELEASE: `vtodo@${rev}` };
const run = (cmd, ...args) => execFileSync(cmd, args, { env, stdio: "inherit" });
run("npm", "run", "-s", "build");
run("npx", "--no-install", "cf", "d1", "migrations", "apply", settings.VTODO_D1_ID);
const folder = mkdtempSync(join(tmpdir(), "vtodo-deploy-"));
try {
	const secrets = join(folder, "secrets.json");
	writeFileSync(secrets, JSON.stringify(extra, hidden), { mode: 0o600 });
	run("npx", "--no-install", "cf", "deploy", "--tag", rev, "--secrets-file", secrets);
} finally {
	rmSync(folder, { recursive: true });
}
(async () => {
	for (const url of ["https://todo.crowder.cloud/up/", "https://vtodo.crowdersoup.com/up/"]) {
		let status = 0;
		for (let i = 0; i < 6 && status !== 200; i++) {
			await new Promise((r) => setTimeout(r, 5000));
			status = await fetch(url, { signal: AbortSignal.timeout(15000) }).then((r) => r.status, () => 0);
		}
		console.log(status, url);
		if (status !== 200) process.exitCode = 1;
	}
})();
JS
