// vTodo is written in Blood, and blood-web's Worker runs it. This only connects the two to Cloudflare, which serves
// /static/ itself (wrangler.config.ts).
import module from "./build/steps.wasm";
import { createWorker } from "./host/blood-worker.js";

/** Asks vUpload, which only our own Workers can reach (app/attachments/deleting.blood). */
async function vupload(payload, { env }) {
	const { method, path, body } = JSON.parse(new TextDecoder().decode(payload));
	const headers = { authorization: `Bearer ${env.VUPLOAD_APP_KEY}`, accept: "application/json", ...(body ? { "content-type": "application/json" } : {}) };
	const answer = await env.VUPLOAD.fetch(`https://vupload.internal${path}`, { method, headers, body: body || undefined, redirect: "manual", signal: AbortSignal.timeout(10000) });
	return answer.status + (await answer.text());
}

const app = createWorker(module, {
	envKeys: ["ANTIGEN_ISSUER", "ANTIGEN_CLIENT_ID", "ANTIGEN_CLIENT_SECRET", "VTODO_DEVICE_FLOW_CLIENT_IDS", "DEVICE_AUTH_RATE_LIMIT", "DEVICE_AUTH_RATE_WINDOW", "DEVICE_VERIFY_USER_RATE_LIMIT", "DEVICE_VERIFY_IP_RATE_LIMIT", "DEVICE_VERIFY_RATE_WINDOW", "VTODO_PUBLIC_URL", "VTODO_OLD_ORIGIN", "VTODO_OLD_MCP_ORIGIN", "VUPLOAD_UPLOAD_ORIGIN", "SENTRY_BROWSER_DSN", "VJOURNAL_URL", "TIME_ZONE", "ADMIN_EMAILS", "VUPLOAD_URL", "VUPLOAD_APP_KEY",
		"GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_AUTH_URL", "GOOGLE_TOKEN_URL", "GOOGLE_REVOKE_URL", "GOOGLE_CALENDAR_API_BASE", "INTEGRATIONS_ENCRYPTION_KEY", "HEARTBEAT_URL",
		"SECRET_KEY", "RESEND_KEY", "DEFAULT_FROM_EMAIL", "ANDROID_APP_LINK_FINGERPRINTS"],
	// The nightly export takes two steps for each of its files.
	maxScheduledSteps: 1000,
	actions: { vupload },

});

/**
 * /video/... is /static/... in parts. Safari only plays a video that it can ask for in parts, and Cloudflare always sends
 * the whole file: https://developers.cloudflare.com/workers/static-assets/billing-and-limitations/
 */
async function video(request, env) {
	const file = await env.ASSETS.fetch(new Request(request.url.replace("/video/", "/static/")));
	const headers = new Headers(file.headers);
	headers.set("accept-ranges", "bytes");
	const [, from, to] = /^bytes=(\d*)-(\d*)$/.exec(request.headers.get("range") ?? "") ?? [];
	if (!file.ok || !(from || to)) return new Response(file.body, { status: file.status, headers });
	const bytes = await file.arrayBuffer(), size = bytes.byteLength;
	const start = from ? Number(from) : Math.max(0, size - Number(to));
	const end = from && to ? Math.min(Number(to), size - 1) : size - 1;
	const fits = start <= end;
	headers.set("content-range", fits ? `bytes ${start}-${end}/${size}` : `bytes */${size}`);
	return new Response(fits ? bytes.slice(start, end + 1) : null, { status: fits ? 206 : 416, headers });
}

export default {
	...app,
	fetch: (request, env, ctx) => (new URL(request.url).pathname.startsWith("/video/") ? video(request, env) : app.fetch(request, env, ctx)),
};
