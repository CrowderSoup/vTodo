// The Worker entry: Artery's app plus what Artery cannot do (embedded static files and Range
// video, response gzip, internal header stripping and waitUntil hooks), and one Durable Object
// class exported from build/worker.js.
import app from "./build/worker.js";
import { Data as BaseData } from "./build/worker.js";
import { staticFiles, staticData } from "./build/static.mjs";
import { installOutboundFetch } from "./vendor/vsuite/js/fetch.mjs";
import { openSse } from "./vendor/vsuite/js/sse.mjs";
import { GATE_EXEMPT, GATE_INTERNAL, GATE_WAIT, GATE_RECEIPT } from "./gate_exempt.mjs";

// Shared vSuite rule: outbound fetch never follows redirects and always times out.
let envSingleton = null;
// Test-only barrier: holds one guarded object call in the Worker before it reaches the
// object, so the closed gate can be raced against a request already past the route check.
const gateHold = { op: "", reached: false, release: null, reject: null, objectCalls: 0 };
const dropAfterCommit = { op: "", count: 0 };
// Test-only: how long each object call of the request with x-bench ran inside the object.
let benchOps = null;
const gateHoldEnabled = (env) => env?.TEST_MODE === "1" && env?.LOADER_TESTING === "1";
function takeGateHold(env, op) {
	if (!gateHoldEnabled(env) || !gateHold.op || gateHold.op !== op) return null;
	gateHold.op = "";
	gateHold.reached = true;
	return new Promise((resolve, reject) => { gateHold.release = resolve; gateHold.reject = reject; });
}
installOutboundFetch({
	timeoutMs: 10000,
	before: async (input, init, realFetch) => {
		let url;
		try { url = new URL(typeof input === "string" || input instanceof URL ? input : input.url); } catch { return undefined; }
		if (url.hostname === "api.resend.com" && url.pathname === "/emails" && envSingleton?.RESEND_FAKE_URL) {
			// Local tests point Resend at a loopback stand-in; never mail off the laptop.
			const target = new URL(envSingleton.RESEND_FAKE_URL);
			const raw = [];
			let total = 0;
			if (init?.body !== undefined && init.body !== null) {
				if (typeof init.body === "string") raw.push(new TextEncoder().encode(init.body));
				else if (init.body instanceof Uint8Array) raw.push(init.body);
				else if (init.body instanceof ArrayBuffer) raw.push(new Uint8Array(init.body));
				else {
					const buf = new Uint8Array(await new Request("http://x", { method: "POST", body: init.body }).arrayBuffer());
					raw.push(buf);
				}
			}
			for (const part of raw) total += part.byteLength;
			const body = new Uint8Array(total);
			let at = 0;
			for (const part of raw) { body.set(part, at); at += part.byteLength; }
			const ms = Math.max(50, Number(envSingleton.RESEND_TIMEOUT_MS || 5000));
			const signal = AbortSignal.timeout(ms);
			return realFetch(target.href, { method: "POST", headers: init?.headers, body, redirect: "manual", signal });
		}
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
function bytesOf(entry) {
	const b64 = staticData[entry.k];
	if (b64.length > 1_000_000) {
		if (!cache.has(entry.k)) cache.set(entry.k, decode(b64));
		return cache.get(entry.k);
	}
	return decode(b64);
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
	const all = bytesOf(entry);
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
			// "manual": the body is gzip already. Without it Cloudflare compresses it once more because of the header.
			return new Response(out, { status: response.status, statusText: response.statusText, headers, encodeBody: "manual" });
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
function dataStub(env, ctx) {
	const ns = env?.DATA ?? ctx?.exports?.Data ?? ctx?.exports?.DATA;
	if (!ns) return null;
	try {
		if (typeof ns.getByName === "function") return ns.getByName("vTodo");
		if (typeof ns.idFromName === "function") return ns.get(ns.idFromName("vTodo"));
	} catch {}
	return null;
}
// A call can fail after the object kept its work (a deploy, a restart). So every operation that
// writes goes with an id, the object stores its answer under it in the same atomic call, and the
// Worker asks again with the same id, on a new stub: the first answer comes back, nothing is done twice.
function withReceipt(args, nowIso) {
	const cut = args.indexOf("\n");
	const line = cut < 0 ? args : args.slice(0, cut);
	let text;
	try { text = JSON.parse(line); } catch { return null; }
	if (typeof text !== "string") return null;
	text = text.trim();
	if (!text.startsWith("{")) return null;
	let doc;
	try { doc = JSON.parse(text); } catch { return null; }
	if (typeof doc._request_id === "string" && doc._request_id.length > 0) return args;
	// Put in as text: numbers beyond 2^53 stay as they are.
	const rest = text.slice(1).trim();
	const id = `{"_request_id":"${crypto.randomUUID()}"${nowIso ? `,"_receipt_now":${JSON.stringify(nowIso)}` : ""}${rest === "}" ? "" : ","}${rest}`;
	return JSON.stringify(id) + (cut < 0 ? "" : args.slice(cut));
}
async function callObject(stub, op, args, name, nowIso) {
	const lost = (answer) => {
		if (!answer[0] || dropAfterCommit.count <= 0 || dropAfterCommit.op !== op) return;
		dropAfterCommit.count--;
		throw new Error("test: response lost after commit");
	};
	const sent = GATE_RECEIPT.has(op) ? withReceipt(args, nowIso) : null;
	if (sent === null) {
		// A read, a page, or an operation whose caller asks again with the id it made itself.
		const answer = await stub().artery(op, args, name);
		lost(answer);
		return answer;
	}
	for (let attempt = 0; ; attempt++) {
		let answer, error;
		try { answer = await stub().artery(op, sent, name); lost(answer); } catch (e) { error = e; }
		if (!error && (answer[0] || String(answer[1]).startsWith("vtodo-closed"))) return answer;
		if (attempt === 3 || error?.overloaded) { if (error) throw error; return answer; }
		await new Promise((r) => setTimeout(r, 40 * (attempt + 1)));
	}
}
function appFetch(request, env, ctx) {
	const ns = env?.DATA ?? ctx?.exports?.Data ?? ctx?.exports?.DATA;
	if (!ns || typeof ns.idFromName !== "function") return app.fetch(request, env, ctx);
	const nowIso = request.headers.get("x-vtodo-now-iso") ?? "";
	const DATA = {
		idFromName: (n) => ns.idFromName(n),
		idFromString: (s) => ns.idFromString(s),
		get: (id) => ({ artery: (op, args, name) => callObject(() => ns.get(id), op, args, name, nowIso) }),
	};
	return app.fetch(request, { ...env, DATA }, ctx);
}
async function callScheduledInternal(env, ctx, payload) {
	const req = new Request("http://localhost/__vtodo/scheduled", {
		method: "POST",
		headers: { "content-type": "application/json", "x-vtodo-internal-cron": "1" },
		body: JSON.stringify(payload),
	});
	return await appFetch(req, env, ctx);
}
export class Data extends BaseData {
	_syncClosedReason() {
		try {
			const kv = this.ctx?.storage?.kv;
			if (!kv || typeof kv.get !== "function") return null;
			const ever = kv.get("move:ever_opened") ?? "";
			const open = kv.get("move:open") ?? "";
			if (ever === "1") return open === "1" ? null : "closed";
			return "loading; try again";
		} catch { return null; }
	}
	async _guardedArtery(op, args, name) {
		if (GATE_EXEMPT.has(op) || GATE_INTERNAL.has(op)) return await super.artery(op, args, name);
		const held = takeGateHold(this.env, op);
		if (held) await held;
		const wrapperOp = GATE_WAIT.has(op) ? "t01_obj_call_wait" : "t01_obj_call";
		const wrappedArgs = JSON.stringify(op) + "\n" + JSON.stringify(args);
		const began = benchOps ? performance.now() : 0;
		const [ok, out] = await super.artery(wrapperOp, wrappedArgs, name);
		if (benchOps) benchOps.push(`${op}=${(performance.now() - began).toFixed(1)}`);
		if (!ok && this.env.TEST_MODE === "1") console.error(`${op} failed:`, String(out).slice(0, 300));
		if (!ok) return [ok, out];
		let inner;
		try { inner = JSON.parse(out); } catch { return [false, "vtodo-bad-wrapper"]; }
		if (typeof inner === "string" && inner.startsWith("__VTODO_CLOSED__:")) {
			return [false, "vtodo-closed:" + inner.slice("__VTODO_CLOSED__:".length)];
		}
		return [true, inner];
	}
	async artery(op, args, name) {
		gateHold.objectCalls++;
		return await this._guardedArtery(op, args, name);
	}
	async fetch(request) {
		if ((request.headers.get("upgrade") || "").toLowerCase() === "websocket") {
			gateHold.objectCalls++;
			const held = takeGateHold(this.env, "websocket");
			if (held) await held;
			const reason = this._syncClosedReason();
			if (reason) {
				const h = new Headers({ "content-type": "application/json; charset=utf-8", "retry-after": "30", "cache-control": "private, no-store" });
				return new Response(JSON.stringify({ error: reason }), { status: 503, headers: h });
			}
		}
		return await super.fetch(request);
	}
	async socketEvent(name, op, args) {
		if (!args) return;
		const argsLine = args.map((x) => JSON.stringify(x)).join("\n");
		try { await this._guardedArtery(op, argsLine, name); } catch {}
	}
	async alarm() {
		if (this._syncClosedReason()) return;
		// Comparisons with Django run without the timer on both sides: a test that takes longer than
		// ten minutes would see its jobs on one side only.
		if (this.env.TEST_MODE === "1" && this.env.TEST_TIMER_OFF === "1") return;
		try {
			const res = await callScheduledInternal(this.env, this.ctx, { nowMs: Date.now(), action: "scheduled" });
			if (res.status >= 500 && res.status !== 503) console.error("vtodo alarm scheduled jobs failed", res.status);
		} catch (e) {
			console.error("vtodo alarm failed", e);
			try { await this.ctx.storage.setAlarm(Date.now() + 60000); } catch {}
		}
	}
}
async function dropAfterCommitControl(request, env) {
	const h = new Headers({ "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
	if (!gateHoldEnabled(env)) return new Response(JSON.stringify({ error: "not found" }), { status: 404, headers: h });
	const want = env.LOADER_TOKEN ?? "";
	if (!want) return new Response(JSON.stringify({ error: "not found" }), { status: 404, headers: h });
	if ((request.headers.get("x-loader-token") ?? "") !== want) return new Response(JSON.stringify({ error: "forbidden" }), { status: 403, headers: h });
	if (request.method === "GET") return new Response(JSON.stringify(dropAfterCommit), { status: 200, headers: h });
	if (request.method !== "POST") return new Response(JSON.stringify({ error: "method" }), { status: 405, headers: h });
	let body = {};
	try { body = await request.json(); } catch { return new Response(JSON.stringify({ error: "bad_json" }), { status: 400, headers: h }); }
	if (body.action === "arm") {
		dropAfterCommit.op = String(body.op ?? "");
		dropAfterCommit.count = Math.max(1, Number(body.count ?? 1) || 1);
		return new Response(JSON.stringify({ ok: true, ...dropAfterCommit }), { status: 200, headers: h });
	}
	if (body.action === "clear") {
		dropAfterCommit.op = "";
		dropAfterCommit.count = 0;
		return new Response(JSON.stringify({ ok: true }), { status: 200, headers: h });
	}
	return new Response(JSON.stringify({ error: "action" }), { status: 400, headers: h });
}
async function closedGate(url, env, ctx) {
	const gu = new URL(url.href);
	gu.pathname = "/__vtodo_gate";
	gu.search = "";
	try {
		return await appFetch(new Request(gu.href, { method: "GET" }), env, ctx);
	} catch {
		return null;
	}
}
async function gateHoldControl(request, env) {
	const h = new Headers({ "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
	if (!gateHoldEnabled(env)) return new Response(JSON.stringify({ error: "not found" }), { status: 404, headers: h });
	const want = env.LOADER_TOKEN ?? "";
	if (!want) return new Response(JSON.stringify({ error: "not found" }), { status: 404, headers: h });
	if ((request.headers.get("x-loader-token") ?? "") !== want) return new Response(JSON.stringify({ error: "forbidden" }), { status: 403, headers: h });
	if (request.method === "GET") {
		return new Response(JSON.stringify({ armed: gateHold.op, reached: gateHold.reached, waiting: !!gateHold.release, object_calls: gateHold.objectCalls }), { status: 200, headers: h });
	}
	if (request.method !== "POST") return new Response(JSON.stringify({ error: "method" }), { status: 405, headers: h });
	let body = {};
	try { body = await request.json(); } catch { return new Response(JSON.stringify({ error: "bad_json" }), { status: 400, headers: h }); }
	const action = String(body?.action ?? "");
	if (action === "arm") {
		const op = String(body?.op ?? "");
		if (!op || gateHold.op || gateHold.release) return new Response(JSON.stringify({ error: "busy" }), { status: 409, headers: h });
		gateHold.op = op; gateHold.reached = false; gateHold.release = null; gateHold.reject = null;
		return new Response(JSON.stringify({ ok: true, armed: op }), { status: 200, headers: h });
	}
	if (action === "release") {
		const had = !!gateHold.release;
		const release = gateHold.release;
		gateHold.release = null; gateHold.reject = null;
		if (release) release();
		return new Response(JSON.stringify({ ok: true, released: had }), { status: 200, headers: h });
	}
	if (action === "abort") {
		const had = !!gateHold.reject;
		const reject = gateHold.reject;
		gateHold.release = null; gateHold.reject = null; gateHold.op = ""; gateHold.reached = false;
		if (reject) reject(new Error("held request ended"));
		return new Response(JSON.stringify({ ok: true, aborted: had }), { status: 200, headers: h });
	}
	if (action === "reset") {
		const release = gateHold.release;
		gateHold.release = null; gateHold.reject = null; gateHold.op = ""; gateHold.reached = false; gateHold.objectCalls = 0;
		if (release) release();
		return new Response(JSON.stringify({ ok: true }), { status: 200, headers: h });
	}
	return new Response(JSON.stringify({ error: "action" }), { status: 400, headers: h });
}
export default {
	async scheduled(event, env, ctx) {
		const nowMs = Number(event?.scheduledTime ?? Date.now());
		const cron = String(event?.cron ?? "");
		const res = await callScheduledInternal(env, ctx, { nowMs, cron, action: "scheduled" });
		if (res.status === 503) return;
		if (res.status >= 500) {
			let detail = "";
			try { detail = (await res.text()).slice(0, 500); } catch {}
			throw new Error(`scheduled jobs failed: ${res.status} ${detail}`);
		}
	},
	async fetch(request, env, ctx) {
		const benchStart = Date.now();
		const benchWant = env.TEST_MODE === "1" && request.headers.get("x-bench") === "1";
		benchOps = benchWant ? [] : null;
		envSingleton = env;
		const url = new URL(request.url);
		const isTestPath = url.pathname.startsWith("/_test/") || url.pathname.startsWith("/__test/") || url.pathname.startsWith("/_load/test/") || url.pathname.startsWith("/t02/") || url.pathname.startsWith("/api/_test/");
		if (url.pathname.startsWith("/__vtodo/")) {
			const h = new Headers({ "content-type": "text/plain; charset=utf-8", "x-content-type-options": "nosniff", "cache-control": "no-store" });
			return new Response("not found\n", { status: 404, headers: h });
		}
		if (isTestPath && env.TEST_MODE !== "1") {
			const h = new Headers({ "content-type": "text/plain; charset=utf-8", "x-content-type-options": "nosniff", "referrer-policy": "same-origin", "cache-control": "no-store" });
			return new Response("not found\n", { status: 404, headers: h });
		}
		if (url.pathname === "/api/_test/gate-hold") return await gateHoldControl(request, env);
		if (url.pathname === "/api/_test/drop-after-commit") return await dropAfterCommitControl(request, env);
		if (url.pathname.startsWith("/static/")) {
			const gr = await closedGate(url, env, ctx);
			if (gr && gr.status === 503) {
				const { out } = cleanHeaders(gr);
				return finishResponse(request, gr, out, env.LOADER_TESTING === "1");
			}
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
		// Measuring and fault headers are for tests only.
		if (env.TEST_MODE !== "1") for (const name of [...headers.keys()]) if (name.startsWith("x-bench") || name.startsWith("x-test-")) headers.delete(name);
		const nowSec = /^\d{1,12}$/.test(testNow) ? Number(testNow) : Math.floor(Date.now() / 1000);
		const idemRaw = (request.headers.get("idempotency-key") ?? "").trim();
		const idem = idemRaw.length > 0 && idemRaw.length <= 200 ? idemRaw : "";
		headers.delete("x-vtodo-client-key");
		headers.set("x-vtodo-request-id", crypto.randomUUID());
		if (idem) headers.set("x-vtodo-client-key", idem);
		headers.set("x-vtodo-now", String(nowSec));
		headers.set("x-vtodo-now-iso", new Date(nowSec * 1000).toISOString().replace(".000Z", "Z"));
		let appMethod = request.method;
		if (request.method === "OPTIONS") {
			appMethod = "POST";
			headers.set("x-vtodo-real-method", "OPTIONS");
		}
		const internal = new Request(request.url, { method: appMethod, headers, body: ["GET", "HEAD"].includes(appMethod) ? undefined : request.body, redirect: "manual" });
		const isLive = /^\/api\/v1\/events\/?$/.test(url.pathname) || /^\/events\/?$/.test(url.pathname);
		if (isLive) {
			const lr = await appFetch(internal, env, ctx);
			if (lr.status !== 200 || lr.headers.get("x-vtodo-live") !== "events") {
				const { out } = cleanHeaders(lr);
				return finishResponse(request, lr, out, env.LOADER_TESTING === "1");
			}
			let info = null;
			try { info = JSON.parse(await lr.text()); } catch {}
			const stub = dataStub(env, ctx);
			if (!info || !stub || typeof stub.fetch !== "function") {
				return new Response("live updates aren't available\n", { status: 503, headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" } });
			}
			const test = env.TEST_MODE === "1";
			const hbRaw = test ? Number(url.searchParams.get("heartbeat_ms") || 0) : 0;
			const maxRaw = test ? Number(url.searchParams.get("max_ms") || 0) : 0;
			const heartbeatMs = hbRaw >= 50 ? Math.min(hbRaw, 60000) : 10000;
			const maxMs = maxRaw >= 500 ? Math.min(maxRaw, 30 * 60 * 1000) : 30 * 60 * 1000;
			const streamTag = `live:${crypto.randomUUID()}`;
			const sse = await openSse(request, stub, {
				channel: `user:${info.uid}`, name: "vTodo", sseEvent: "change",
				heartbeatMs, maxMs, retryMs: 5000, tags: [streamTag],
			});
			let cursor = Number(request.headers.get("last-event-id") || url.searchParams.get("last_event_id") || 0);
			if (!Number.isSafeInteger(cursor) || cursor < 0) cursor = 0;
			try { const argsLine = JSON.stringify(JSON.stringify({ user_id: Number(info.uid), cursor, reply_tag: streamTag })); await stub.artery("t23_live_replay", argsLine, "vTodo"); } catch {}
			const liveHeaders = new Headers(sse.headers);
			liveHeaders.set("x-content-type-options", "nosniff");
			liveHeaders.set("referrer-policy", "same-origin");
			return new Response(sse.body, { status: sse.status, headers: liveHeaders });
		}
		let response;
		try {
			response = await appFetch(internal, env, ctx);
		} catch (err) {
			// Storage/object trouble is an error (503), never a 500 or a sign-in redirect.
			const headers = new Headers({ "content-type": "text/plain; charset=utf-8", "retry-after": "30", "cache-control": "no-store" });
			secHeaders(headers, url, env, true);
			if (benchWant) { headers.set("x-bench-worker-ms", String(Date.now() - benchStart)); headers.set("x-bench-ops", (benchOps ?? []).join(" ")); }
			return new Response("Service temporarily unavailable\n", { status: 503, headers });
		}
		const { out, tasks } = cleanHeaders(response);
		for (const task of tasks) {
			if (task === "mail") ctx.waitUntil(Promise.resolve().catch(() => {}));
		}
		if (!out.has("x-content-type-options")) out.set("x-content-type-options", "nosniff");
		if (!out.has("referrer-policy")) out.set("referrer-policy", "same-origin");
		if (benchWant) { out.set("x-bench-worker-ms", String(Date.now() - benchStart)); out.set("x-bench-ops", (benchOps ?? []).join(" ")); }
		return finishResponse(request, response, out, env.LOADER_TESTING === "1");
	},
};
