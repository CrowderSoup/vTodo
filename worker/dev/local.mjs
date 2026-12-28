// Shared local harness: builds nothing, starts one Miniflare at a time with a sqlite-backed Data
// Durable Object and disposes it in finally. Set persistDir to keep its SQLite file between starts.
import fs from "node:fs";
import http from "node:http";
import { gunzipSync } from "node:zlib";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Miniflare, Response, fetch as mfFetch } from "miniflare";

export const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const read = (f) => fs.readFileSync(path.join(root, f), "utf8");

// The built shim with Cloudflare's limits in front of the object's storage. A release build is minified and a
// --debug build isn't, so the calls are found by their form and not by their names; as many as expected have to be there.
function limitedShim() {
	let s = read("build/shim.mjs");
	const id = "[\\w$]+", str = `${id}\\((${id}),\\s*(${id})\\)`;
	const every = (what, times, form, by) => {
		const n = [...s.matchAll(new RegExp(form, "g"))].length;
		if (n !== times) throw new Error(`local shim: ${what} found ${n} times, expected ${times}`);
		s = s.replace(new RegExp(form, "g"), by);
	};
	every("st_put", 1, `(${id})\\.kv\\.put\\((${str}),\\s*(${str})\\)`,
		(_, st, key, _kp, kn, value, _vp, vn) => `(checkDOValueBytes("key",${kn}),checkDOValueBytes("value",${vn}),${st}.kv.put(${key},${value}))`);
	every("st_get", 1, `(${id})\\.kv\\.get\\((${str})\\)`, (_, st, key) => `__limitedValue(${st}.kv.get(${key}))`);
	every("st_sql", 2, /* whole answers and cursors */ `\\.sql\\.exec\\((${str}),\\s*\\.\\.\\.(${id}\\(${str}\\))\\)`,
		(_, sql, _qp, _qn, values) => `.sql.exec(${sql},...__limitedRow(${values}))`);
	every("st_sql rows", 1, `\\[\\.\\.\\.(${id})\\.raw\\(\\)\\]`, (_, cur) => `__limitedRows([...${cur}.raw()])`);
	return `import { checkDOValueBytes, checkDORowValues, checkDOValueRows } from "./do_limits.js";
const __limitedValue = (v) => { if (v !== undefined && v !== null) checkDOValueBytes("value", new TextEncoder().encode(typeof v === "string" ? v : JSON.stringify(v)).length); return v; };
const __limitedRow = (v) => { checkDORowValues(v); return v; };
const __limitedRows = (v) => { checkDOValueRows(v); return v; };
` + s;
}

const localEntry = `import app, { Data } from "./worker.js";
export { Data };
export default {
  async fetch(request, env, ctx) {
    const limit = 30000000;
    const cl = request.headers.get("content-length");
    if (cl !== null && Number(cl) > limit) return new Response("request body over 30 MB\\n", { status: 413, headers: { "content-type": "text/plain" } });
    if (cl === null && request.body && !["GET", "HEAD"].includes(request.method)) {
      const n = (await request.clone().arrayBuffer()).byteLength;
      if (n > limit) return new Response("request body over 30 MB\\n", { status: 413, headers: { "content-type": "text/plain" } });
    }
    return app.fetch(request, env, ctx);
  },
  scheduled: (event, env, ctx) => app.scheduled(event, env, ctx),
};`;

export function manifest() {
	return {
		mainModule: "local_entry.js",
		modules: {
			"local_entry.js": { type: "esm", contents: localEntry },
			"build/do_limits.js": { type: "esm", contents: fs.readFileSync(path.join(root, "../../vSuite-blood/common/dev/d1_limits.mjs"), "utf8") },
			"worker.js": { type: "esm", contents: read("worker.js") },
			"gate_exempt.mjs": { type: "esm", contents: read("gate_exempt.mjs") },
			"build/worker.js": { type: "esm", contents: read("build/worker.js") },
			"build/shim.mjs": { type: "esm", contents: limitedShim() },
			"build/app.wasm": { type: "wasm", contents: fs.readFileSync(path.join(root, "build/app.wasm")) },
			"build/static.mjs": { type: "esm", contents: read("build/static.mjs") },
			"vendor/vsuite/js/fetch.mjs": { type: "esm", contents: read("vendor/vsuite/js/fetch.mjs") },
			"vendor/vsuite/js/sse.mjs": { type: "esm", contents: read("vendor/vsuite/js/sse.mjs") },
		},
	};
}

// No test may contact a real server. Loopback stand-ins pass, Google's certificates are
// answered here (an empty key set), and everything else is refused and remembered.
export const refused = [];
export const offline = {
	outboundService: {
		type: "fetcher",
		handler: async (request) => {
			const url = new URL(request.url);
			if (url.hostname === "127.0.0.1" || url.hostname === "localhost") {
				const bodyIn = request.method === "GET" || request.method === "HEAD" ? Buffer.alloc(0) : Buffer.from(await request.arrayBuffer());
				const headersIn = {};
				for (const [k, v] of request.headers) headersIn[k] = v;
				const once = () => new Promise((resolve, reject) => {
					const r = http.request({ hostname: url.hostname, port: url.port, path: url.pathname + url.search, method: request.method, headers: headersIn }, (res) => {
						const chunks = [];
						res.on("data", (c) => chunks.push(c));
						res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks) }));
						res.on("error", (e) => reject(e));
					});
					r.on("error", (e) => reject(e));
					if (bodyIn.length) r.write(bodyIn);
					r.end();
				});
				let out;
				try { out = await once(); }
				catch (e) { out = await once(); }
				const h = new Headers();
				for (const [k, v] of Object.entries(out.headers)) if (Array.isArray(v)) for (const one of v) h.append(k, one); else if (v !== undefined) h.set(k, String(v));
				const noBody = [204, 205, 304].includes(out.status) || out.body.length === 0;
				return new Response(noBody ? null : out.body, { status: out.status, headers: h });
			}
			if (url.hostname === "www.googleapis.com" && url.pathname.endsWith("/certs")) {
				return new Response(JSON.stringify({ keys: [] }), { headers: { "content-type": "application/json" } });
			}
			refused.push(request.url);
			return new Response("refused: tests stay on this laptop", { status: 599 });
		},
	},
};

export async function start({ persist, loader = "test-loader-secret", omitLoader = false, testing = "1", env = {}, compatibilityDate = "2026-12-22", https = false, autoOpen = true, port } = {}) {
	const envMap = { EXPORTS: { type: "r2", name: "vtodo-test-files" }, TEST_MODE: "1", ...env };
	const mf = new Miniflare({
		...(https ? { https: true } : {}),
		...(port !== undefined ? { host: "127.0.0.1", port } : {}),
		...(persist ? { resourcePersistencePath: persist } : {}),
		workers: [{
			dev: offline,
			config: {
				name: "vtodo-blood",
				compatibilityDate,
				manifest: manifest(),
				env: { ...(omitLoader ? {} : { LOADER_TOKEN: { type: "text", value: loader } }), LOADER_TESTING: { type: "text", value: testing }, ...Object.fromEntries(Object.entries(envMap).map(([k, v]) => [k, v && typeof v === "object" && "type" in v ? v : { type: "text", value: v }])) },
				exports: { Data: { type: "durable-object", storage: "sqlite" } },
			},
		}],
	});
	if (autoOpen && loader && !omitLoader) {
		const r = await mf.dispatchFetch("http://localhost/_load/open", {
			method: "POST",
			headers: { "content-type": "application/json", "x-loader-token": loader },
			body: JSON.stringify({ test_open: true }),
		});
		if (r.status !== 200 && r.status !== 409) throw new Error("test setup open failed: " + r.status + " " + (await r.text()));
	}
	async function call(method, url, body, headers = {}) {
		const h = { ...headers };
		if (loader && !("x-loader-token" in h)) h["x-loader-token"] = loader;
		if (body !== undefined) h["content-type"] = "application/json";
		const res = await mf.dispatchFetch("http://localhost/" + url.replace(/^\//, ""), {
			redirect: "manual",
			method,
			headers: h,
			body: body === undefined ? undefined : JSON.stringify(body),
		});
		let bytes = new Uint8Array(await res.arrayBuffer());
		if (bytes.length > 2 && bytes[0] === 0x1f && bytes[1] === 0x8b) {
			try { bytes = new Uint8Array(gunzipSync(bytes)); } catch {}
		}
		const text = new TextDecoder().decode(bytes);
		let json = null;
		try { json = JSON.parse(text); } catch {}
		return { status: res.status, text, json, headers: res.headers };
	}
	const url = port !== undefined ? (await mf.ready).href.replace(/\/$/, "") : null;
	return { mf, call, url };
}
