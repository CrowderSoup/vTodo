// vTodo is written in Blood, and blood-web's Worker runs it. This only connects the two to Cloudflare, which serves
// /static/ itself (wrangler.config.ts).
import { DurableObject } from "cloudflare:workers";
import module from "./build/worker.wasm";
import { createWorker } from "./host/blood-worker.js";

/** Asks vUpload, which only our own Workers can reach (app/attachments/deleting.blood). */
async function vupload(payload, { env }) {
	const { method, path, body } = JSON.parse(new TextDecoder().decode(payload));
	const headers = { authorization: `Bearer ${env.VUPLOAD_APP_KEY}`, accept: "application/json", ...(body ? { "content-type": "application/json" } : {}) };
	const answer = await env.VUPLOAD.fetch(`https://vupload.internal${path}`, { method, headers, body: body || undefined, redirect: "manual", signal: AbortSignal.timeout(10000) });
	return answer.status + (await answer.text());
}

const app = createWorker(module, {
	envKeys: [
		"ADMIN_EMAILS",
		"ANDROID_APP_LINK_FINGERPRINTS",
		"ANTIGEN_CLIENT_ID",
		"ANTIGEN_CLIENT_SECRET",
		"ANTIGEN_ISSUER",
		"ANTIGEN_PHONE_CLIENT_ID",
		"DEFAULT_FROM_EMAIL",
		"GOOGLE_AUTH_URL",
		"GOOGLE_CALENDAR_API_BASE",
		"GOOGLE_CLIENT_ID",
		"GOOGLE_CLIENT_SECRET",
		"GOOGLE_REVOKE_URL",
		"GOOGLE_TOKEN_URL",
		"HEARTBEAT_URL",
		"INTEGRATIONS_ENCRYPTION_KEY",
		"RESEND_KEY",
		"SECRET_KEY",
		"SENTRY_BROWSER_DSN",
		"SENTRY_RELEASE",
		"TIME_ZONE",
		"VJOURNAL_URL",
		"VTODO_DEVICE_FLOW_CLIENT_IDS",
		"VTODO_OLD_MCP_ORIGIN",
		"VTODO_OLD_ORIGIN",
		"VTODO_PUBLIC_URL",
		"VUPLOAD_APP_KEY",
		"VUPLOAD_UPLOAD_ORIGIN",
		"VUPLOAD_URL",
	],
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

/** Has everything from before the move to D1, for the way back (move/README.md). Nothing uses it. */
export class Data extends DurableObject {
	alarm() {}
}

export default {
	...app,
	fetch: (request, env, ctx) => (new URL(request.url).pathname.startsWith("/video/") ? video(request, env) : app.fetch(request, env, ctx)),
};
