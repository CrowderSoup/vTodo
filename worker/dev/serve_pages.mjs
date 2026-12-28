// Local Worker HTTP server for check_pages.py: temporary Miniflare state, fixed clock and
// optional static/PWA test routes. The fixture is loaded through /_load/* after start.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Miniflare } from "miniflare";
import { manifest } from "./local.mjs";

const args = process.argv.slice(2);
const opt = (name, fallback = "") => { const i = args.indexOf(name); return i >= 0 && i + 1 < args.length ? args[i + 1] : fallback; };
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const port = Number(opt("--port", "8890"));
const state = opt("--state", "") || fs.mkdtempSync(`${process.env.VTODO_TMP || "/tmp/opencode"}/vtodo-pages-state-`);
const publicUrl = opt("--public-url", `http://127.0.0.1:${port}`);
const oldOrigin = opt("--old-origin", "http://vtodo.old.localhost");
const fixedNow = opt("--fixed-now", "");
const readyPath = opt("--ready", path.join(state, "ready"));
const vuploadUrl = opt("--vupload-url", "");
const vuploadKey = opt("--vupload-key", "");
const vuploadFakeUrl = opt("--vupload-fake-url", "");
const vuploadOrigin = opt("--vupload-origin", "") || "https://crowdersoup-vupload.sfo3.digitaloceanspaces.com";
const env = {
	EXPORTS: { type: "r2", name: "vtodo-pages-exports" },
	LOADER_TOKEN: { type: "text", value: opt("--loader-token", "test-loader-secret") },
	LOADER_TESTING: { type: "text", value: "1" },
	TEST_MODE: { type: "text", value: "1" },
	TEST_TIMER_OFF: { type: "text", value: "1" },
	SECRET_KEY: { type: "text", value: opt("--secret-key", "check-pages-secret-key-not-production-0123456789") },
	VTODO_PUBLIC_URL: { type: "text", value: publicUrl },
	VTODO_OLD_ORIGIN: { type: "text", value: oldOrigin },
	VTODO_MCP_PUBLIC_URL: { type: "text", value: `${publicUrl}/mcp` },
	VTODO_OLD_MCP_ORIGIN: { type: "text", value: "http://mcp.vtodo.old.localhost" },
	VJOURNAL_URL: { type: "text", value: opt("--vjournal-url", "https://journal.crowder.cloud/") },
	TIME_ZONE: { type: "text", value: opt("--time-zone", "UTC") },
	ADMIN_EMAILS: { type: "text", value: opt("--admin-emails", "owner@example.test") },
	DEFAULT_FROM_EMAIL: { type: "text", value: opt("--default-from-email", "vtodo <noreply@example.com>") },
	RESEND_KEY: { type: "text", value: opt("--resend-key", "test-resend-key") },
	RESEND_FAKE_URL: { type: "text", value: opt("--resend-fake-url", "") },
	RESEND_TIMEOUT_MS: { type: "text", value: opt("--resend-timeout-ms", "5000") },
	ANTIGEN_ISSUER: { type: "text", value: opt("--antigen-issuer", "") },
	ANTIGEN_CLIENT_ID: { type: "text", value: opt("--antigen-client-id", "vtodo-test-client") },
	ANTIGEN_CLIENT_SECRET: { type: "text", value: opt("--antigen-client-secret", "vtodo-test-secret") },
	ANDROID_APP_LINK_FINGERPRINTS: { type: "text", value: "" },
	VUPLOAD_UPLOAD_ORIGIN: { type: "text", value: vuploadOrigin },
	SENTRY_BROWSER_DSN: { type: "text", value: "" },
	FIXED_UPSTREAM: { type: "text", value: fixedNow },
	VUPLOAD_URL: { type: "text", value: vuploadUrl },
	VUPLOAD_APP_KEY: { type: "text", value: vuploadKey },
	VUPLOAD_FAKE_URL: { type: "text", value: vuploadFakeUrl },
};
// check_projects.py runs a fake vUpload on this machine; without it attachments stay switched off.
if (process.env.CHECK_VUPLOAD_FAKE_URL) {
	env.VUPLOAD_URL = { type: "text", value: "https://vupload.internal" };
	env.VUPLOAD_APP_KEY = { type: "text", value: "dev-vupload-key" };
	env.VUPLOAD_FAKE_URL = { type: "text", value: process.env.CHECK_VUPLOAD_FAKE_URL };
}
const mf = new Miniflare({
	host: "127.0.0.1",
	port,
	resourcePersistencePath: state,
	workers: [{ config: { name: "vtodo-blood", compatibilityDate: "2026-12-22", env, exports: { Data: { type: "durable-object", storage: "sqlite" } }, manifest: manifest() } }],
});
fs.mkdirSync(path.dirname(readyPath), { recursive: true });
fs.writeFileSync(readyPath, "1");
let stopping = false;
async function stop() {
	if (stopping) return;
	stopping = true;
	try { await mf.dispose(); } catch {}
	process.exit(0);
}
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
setInterval(() => {}, 1 << 30);
