// The Worker entry: Artery's app plus what Artery cannot do (embedded static files and Range
// video, response gzip, internal header stripping and waitUntil hooks), and one Durable Object
// class exported from build/worker.js.
import app from "./build/worker.js";
import { staticFiles } from "./build/static.mjs";
import { installOutboundFetch } from "./vendor/vsuite/js/fetch.mjs";

export { Data } from "./build/worker.js";

// Shared vSuite rule: outbound fetch never follows redirects and always times out.
let envSingleton = null;
installOutboundFetch({
	timeoutMs: 10000,
	before: async (input, init, realFetch) => {
		let url;
		try { url = new URL(typeof input === "string" || input instanceof URL ? input : input.url); } catch { return undefined; }
		if (url.hostname !== "vupload.internal") return undefined;
		const req = typeof input === "string" || input instanceof URL ? new Request(`http://vupload${url.pathname}${url.search}`, init) : new Request(input, init);
		// vUpload client timeout is 5 s; the service binding (or dev bridge) answers under that limit.
		const signal = AbortSignal.timeout(5000);
		if (envSingleton?.VUPLOAD && typeof envSingleton.VUPLOAD.fetch === "function") {
			return envSingleton.VUPLOAD.fetch(new Request(req, { signal }));
		}
		if (envSingleton?.VUPLOAD_FAKE_URL) {
			const target = new URL(envSingleton.VUPLOAD_FAKE_URL);
			target.pathname = url.pathname; target.search = url.search;
			const body = req.method === "GET" || req.method === "HEAD" ? undefined : await req.arrayBuffer();
			return realFetch(target.href, { method: req.method, headers: req.headers, body, redirect: "manual", signal });
		}
		throw new TypeError("vUpload is not bound");
	},
});

const OWN = "x-vtodo-";
const CSP = (env) => {
	const upload = env.VUPLOAD_UPLOAD_ORIGIN || "https://crowdersoup-vupload.sfo3.digitaloceanspaces.com";
	const connect = ["'self'", upload, ...(env.SENTRY_BROWSER_DSN ? ["https://errors.crowder.cloud"] : [])].join(" ");
	return `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:; connect-src ${connect}; font-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'`;
};
const decode = (b64) => {
	const bin = atob(b64);
	const out = new Uint8Array(bin.length);
	for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
	return out;
};
const cache = new Map();
function bytesOf(name, entry) {
	if (entry.b.length > 1_000_000) {
		if (!cache.has(name)) cache.set(name, decode(entry.b));
		return cache.get(name);
	}
	return decode(entry.b);
}
function secHeaders(headers, url, env, frame = true) {
	headers.set("x-content-type-options", "nosniff");
	headers.set("referrer-policy", "same-origin");
	headers.set("cross-origin-opener-policy", "same-origin");
	if (frame) headers.set("x-frame-options", "DENY");
	headers.set("content-security-policy", CSP(env));
	if (url.protocol === "https:") headers.set("strict-transport-security", "max-age=31536000; includeSubDomains");
}
function staticAllowed(url, env) {
	const main = (env.VTODO_PUBLIC_URL || "https://todo.crowder.cloud").replace(/\/$/, "");
	const old = (env.VTODO_OLD_ORIGIN || "https://vtodo.crowdersoup.com").replace(/\/$/, "");
	if (url.origin === main || url.origin === old) return true;
	return url.hostname === "localhost" || url.hostname === "127.0.0.1";
}
function rangeOf(value, size) {
	if (!value) return null;
	const m = /^bytes=(\d*)-(\d*)$/.exec(value.trim());
	if (!m) return false;
	let start, end;
	if (m[1] === "" && m[2] === "") return false;
	if (m[1] === "") {
		const n = Number(m[2]);
		if (!Number.isSafeInteger(n) || n <= 0) return false;
		start = Math.max(0, size - n);
		end = size - 1;
	} else {
		start = Number(m[1]);
		end = m[2] === "" ? size - 1 : Number(m[2]);
		if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 0 || start >= size || end < start) return false;
		if (end >= size) end = size - 1;
	}
	return { start, end };
}
function serveStatic(request, url, env) {
	if (!staticAllowed(url, env)) return null;
	const name = decodeURIComponent(url.pathname.slice("/static/".length));
	if (!Object.hasOwn(staticFiles, name)) return null;
	if (request.method !== "GET" && request.method !== "HEAD") {
		const headers = new Headers({ allow: "GET, HEAD" });
		secHeaders(headers, url, env, false);
		return new Response(null, { status: 405, headers });
	}
	const entry = staticFiles[name];
	const all = bytesOf(name, entry);
	const headers = new Headers({
		"content-type": entry.t,
		"cache-control": entry.i ? "max-age=315360000, public, immutable" : "max-age=60, public",
		"access-control-allow-origin": "*",
		"accept-ranges": "bytes",
		etag: `"${entry.h}"`,
	});
	if (entry.c) headers.set("vary", "Accept-Encoding");
	secHeaders(headers, url, env, false);
	const inm = request.headers.get("if-none-match");
	if (inm && inm.split(",").some((x) => x.trim() === `"${entry.h}"`)) {
		return new Response(null, { status: 304, headers });
	}
	const range = rangeOf(request.headers.get("range"), all.length);
	if (range === false) {
		headers.set("content-range", `bytes */${all.length}`);
		return new Response(null, { status: 416, headers });
	}
	if (range) {
		const part = all.subarray(range.start, range.end + 1);
		headers.set("content-range", `bytes ${range.start}-${range.end}/${all.length}`);
		headers.set("content-length", String(part.length));
		return new Response(request.method === "HEAD" ? null : part, { status: 206, headers });
	}
	headers.set("content-length", String(all.length));
	return new Response(request.method === "HEAD" ? null : all, { status: 200, headers });
}
function wantsGzip(request, response) {
	if (request.method === "HEAD") return false;
	const type = (response.headers.get("content-type") ?? "").toLowerCase();
	const compressible = /^(text\/|application\/(json|javascript|xml|manifest)|image\/svg)/.test(type) && !type.startsWith("text/event-stream");
	if (!compressible || response.headers.has("content-encoding") || !(request.headers.get("accept-encoding") ?? "").includes("gzip")) return false;
	if (response.status !== 200 || typeof CompressionStream === "undefined") return false;
	return true;
}
async function gzipBody(body) {
	const stream = new Blob([body]).stream().pipeThrough(new CompressionStream("gzip"));
	return new Uint8Array(await new Response(stream).arrayBuffer());
}
function addVary(headers, value) {
	const cur = headers.get("vary") ?? "";
	const items = cur.split(",").map((x) => x.trim().toLowerCase()).filter(Boolean);
	if (!items.includes(value.toLowerCase())) headers.set("vary", cur ? `${cur}, ${value}` : value);
}
function miniflareSkipGzip(request, response) {
	// Miniflare's dev HTTP server re-compresses any response that carries Content-Encoding,
	// so pages and assets requested by a browser in check_pages skip the Worker's gzip (the
	// Miniflare/Cloudflare front then compresses them for clients that accept gzip).
	const type = (response.headers.get("content-type") ?? "").toLowerCase();
	return request.url.includes("/static/") || type.startsWith("text/html");
}
async function finishResponse(request, response, headers, testing) {
	const skip = testing && miniflareSkipGzip(request, response);
	if (!skip && wantsGzip(request, response)) {
		const body = await response.arrayBuffer();
		if (body.byteLength >= 500) {
			const out = await gzipBody(body);
			headers.set("content-encoding", "gzip");
			headers.set("content-length", String(out.length));
			addVary(headers, "Accept-Encoding");
			return new Response(out, { status: response.status, statusText: response.statusText, headers });
		}
		return new Response(body, { status: response.status, statusText: response.statusText, headers });
	}
	const noBody = request.method === "HEAD" || [204, 304].includes(response.status);
	return new Response(noBody ? null : response.body, { status: response.status, statusText: response.statusText, headers });
}
function cleanHeaders(response) {
	const out = new Headers(response.headers);
	const tasks = [];
	for (const [name, value] of out) {
		if (name.startsWith(OWN)) {
			if (name === "x-vtodo-waituntil") tasks.push(value);
			out.delete(name);
		}
	}
	return { out, tasks };
}
async function closedGate(url, env, ctx) {
	const gu = new URL(url.href);
	gu.pathname = "/__vtodo_gate";
	gu.search = "";
	try {
		return await app.fetch(new Request(gu.href, { method: "GET" }), env, ctx);
	} catch {
		return null;
	}
}
const LOADER_CONTROL = /^\/_load\/(begin|step|finish|verify|status|schema|open|close|reopen|state|dump|sequences)$/;
export default {
	async fetch(request, env, ctx) {
		envSingleton = env;
		const url = new URL(request.url);
		const isTestPath = url.pathname.startsWith("/_test/") || url.pathname.startsWith("/_load/test/") || url.pathname.startsWith("/t02/");
		if (isTestPath && env.TEST_MODE !== "1") {
			const h = new Headers({ "content-type": "text/plain; charset=utf-8", "x-content-type-options": "nosniff", "referrer-policy": "same-origin", "cache-control": "no-store" });
			return new Response("not found\n", { status: 404, headers: h });
		}
		const handlerGated = url.pathname.startsWith("/_load/test/") || url.pathname === "/_test/outbox" || url.pathname === "/_test/domain";
		const gated = !(url.pathname === "/up" || url.pathname === "/up/") && !LOADER_CONTROL.test(url.pathname) && !handlerGated;
		if (gated) {
			const gr = await closedGate(url, env, ctx);
			if (gr && gr.status === 503) {
				const { out } = cleanHeaders(gr);
				return finishResponse(request, gr, out, env.LOADER_TESTING === "1");
			}
		}
		if (url.pathname.startsWith("/static/")) {
			const found = serveStatic(request, url, env);
			if (found) return finishResponse(request, found, new Headers(found.headers), env.LOADER_TESTING === "1");
		}
		// Internal headers from outside are never believed (except the test clock).
		const headers = new Headers(request.headers);
		const testNow = env.LOADER_TESTING === "1" ? (request.headers.get("x-vtodo-now") ?? "") : "";
		for (const name of [...headers.keys()]) {
			if (!name.startsWith(OWN)) continue;
			// Public API headers documented in CONTRACT: act-as and the source label.
			if (name === "x-vtodo-act-as" || name === "x-vtodo-client") continue;
			headers.delete(name);
		}
		const nowSec = /^\d{1,12}$/.test(testNow) ? Number(testNow) : Math.floor(Date.now() / 1000);
		headers.set("x-vtodo-now", String(nowSec));
		headers.set("x-vtodo-now-iso", new Date(nowSec * 1000).toISOString().replace(".000Z", "Z"));
		let appMethod = request.method;
		if (request.method === "OPTIONS") {
			appMethod = "POST";
			headers.set("x-vtodo-real-method", "OPTIONS");
		}
		const internal = new Request(request.url, { method: appMethod, headers, body: ["GET", "HEAD"].includes(appMethod) ? undefined : request.body, redirect: "manual" });
		const response = await app.fetch(internal, env, ctx);
		const { out, tasks } = cleanHeaders(response);
		for (const task of tasks) {
			if (task === "mail") ctx.waitUntil(Promise.resolve().catch(() => {}));
		}
		if (!out.has("x-content-type-options")) out.set("x-content-type-options", "nosniff");
		if (!out.has("referrer-policy")) out.set("referrer-policy", "same-origin");
		return finishResponse(request, response, out, env.LOADER_TESTING === "1");
	},
};
