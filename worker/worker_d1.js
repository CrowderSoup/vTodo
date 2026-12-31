// vTodo is written in Blood, and blood-web's Worker runs it. This only connects the two to Cloudflare, which serves
// /static/ itself (wrangler.config.ts).
import module from "./build/steps.wasm";
import { createWorker } from "./host/blood-worker.js";

const app = createWorker(module, {
	envKeys: ["VTODO_PUBLIC_URL", "VTODO_OLD_ORIGIN", "VUPLOAD_UPLOAD_ORIGIN", "SENTRY_BROWSER_DSN", "VJOURNAL_URL", "TIME_ZONE", "ADMIN_EMAILS"],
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
