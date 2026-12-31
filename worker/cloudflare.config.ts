import { bindings, defineConfig, exports } from "cf/config";

// One SQLite-backed Durable Object holds every vTodo table. No D1 for vTodo.
// The addresses: names that are this Worker's own, and old names (pattern as in "old.example/*") that only reach it once their DNS goes through Cloudflare.
const list = (s?: string) => (s || "").split(/[\s,]+/).filter(Boolean);
const domains = list(process.env.VTODO_DOMAINS), routes = list(process.env.VTODO_ROUTES);

export default defineConfig({
	worker: {
		name: process.env.VTODO_WORKER || "vtodo-blood",
		compatibilityDate: "2026-12-22",
		entrypoint: "./worker.js",
		workersDev: false,
		previewUrls: false,
		// Every error the Worker or the object logs or throws, grouped under Issues in Cloudflare's dashboard.
		// Without query strings: sign-in codes and signed links are in them.
		observability: { logs: { enabled: true }, issues: { enabled: true }, redactQueryString: true },
		exports: {
			Data: exports.durableObject({ storage: "sqlite" }),
		},
		...(domains.length ? { domains } : {}),
		triggers: [
			...routes.map((pattern) => ({ type: "fetch" as const, pattern })),
			{ type: "scheduled", schedule: "* * * * *" },
		],
		env: {
			VTODO_PUBLIC_URL: bindings.text(process.env.VTODO_PUBLIC_URL || "https://todo.crowder.cloud"),
			VTODO_OLD_ORIGIN: bindings.text(process.env.VTODO_OLD_ORIGIN || "https://vtodo.crowdersoup.com"),
			VTODO_MCP_PUBLIC_URL: bindings.text(process.env.VTODO_MCP_PUBLIC_URL || "https://todo.crowder.cloud/mcp"),
			VTODO_OLD_MCP_ORIGIN: bindings.text(process.env.VTODO_OLD_MCP_ORIGIN || "https://mcp.vtodo.crowdersoup.com"),
			VUPLOAD: bindings.worker({ worker: process.env.VTODO_VUPLOAD_WORKER || "vupload" }),
			VUPLOAD_URL: bindings.text(process.env.VUPLOAD_URL || "https://vupload.internal"),
			VUPLOAD_APP_KEY: bindings.secret(),
			VUPLOAD_UPLOAD_ORIGIN: bindings.text(process.env.VUPLOAD_UPLOAD_ORIGIN || "https://crowdersoup-vupload.sfo3.digitaloceanspaces.com"),
			SENTRY_BROWSER_DSN: bindings.text(process.env.SENTRY_BROWSER_DSN || ""),
			ANDROID_APP_LINK_FINGERPRINTS: bindings.text(process.env.ANDROID_APP_LINK_FINGERPRINTS || ""),
			SECRET_KEY: bindings.secret(),
			ANTIGEN_ISSUER: bindings.text(process.env.ANTIGEN_ISSUER || "https://id.crowder.cloud"),
			ANTIGEN_CLIENT_ID: bindings.text(process.env.ANTIGEN_CLIENT_ID || ""),
			ANTIGEN_CLIENT_SECRET: bindings.secret(),
			ANTIGEN_PHONE_CLIENT_ID: bindings.text(process.env.ANTIGEN_PHONE_CLIENT_ID || ""),
			GOOGLE_CLIENT_ID: bindings.text(process.env.GOOGLE_CLIENT_ID || ""),
			GOOGLE_CLIENT_SECRET: bindings.secret(),
			GOOGLE_AUTH_URL: bindings.text(process.env.GOOGLE_AUTH_URL || ""),
			GOOGLE_TOKEN_URL: bindings.text(process.env.GOOGLE_TOKEN_URL || ""),
			GOOGLE_REVOKE_URL: bindings.text(process.env.GOOGLE_REVOKE_URL || ""),
			GOOGLE_CALENDAR_API_BASE: bindings.text(process.env.GOOGLE_CALENDAR_API_BASE || ""),
			INTEGRATIONS_ENCRYPTION_KEY: bindings.secret(),
			HEARTBEAT_URL: bindings.text(process.env.HEARTBEAT_URL || ""),
			CRON_KEY: bindings.secret(),
			LOADER_TOKEN: bindings.secret(),
			LOADER_TESTING: bindings.text(process.env.LOADER_TESTING || ""),
			TEST_MODE: bindings.text(process.env.TEST_MODE || "0"),
			EXPORTS: bindings.r2({ name: process.env.VTODO_FILES_BUCKET || "vtodo-files" }),
			VJOURNAL_URL: bindings.text(process.env.VJOURNAL_URL || "https://journal.crowder.cloud/"),
			TIME_ZONE: bindings.text(process.env.TIME_ZONE || "UTC"),
			ADMIN_EMAILS: bindings.text(process.env.ADMIN_EMAILS || ""),
			RESEND_KEY: bindings.secret(),
			DEFAULT_FROM_EMAIL: bindings.text(process.env.DEFAULT_FROM_EMAIL || "vtodo <noreply@example.com>"),
		},
	},
});
