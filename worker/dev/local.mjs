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

const localEntry = `import app, { Data as Real } from "./worker.js";
import { checkDOValueBytes, checkDORowValues, checkDOValueRows } from "./d1_limits.js";

// Cloudflare's limits in front of the object's storage, which Miniflare doesn't have.
const enc = new TextEncoder();
const over = (target, own) => new Proxy(target, { get(t, k) { if (k in own) return own[k]; const v = t[k]; return typeof v === "function" ? v.bind(t) : v; } });
const limited = (storage) => over(storage, {
  kv: over(storage.kv, {
    get(key) { const v = storage.kv.get(key); if (typeof v === "string") checkDOValueBytes("value", enc.encode(v).length); return v; },
    put(key, value) { checkDOValueBytes("key", enc.encode(key).length); checkDOValueBytes("value", enc.encode(value).length); storage.kv.put(key, value); },
  }),
  sql: over(storage.sql, {
    exec(sql, ...values) {
      checkDORowValues(values);
      const cursor = storage.sql.exec(sql, ...values);
      return over(cursor, { raw() { const rows = [...cursor.raw()]; checkDOValueRows(rows); return rows; } });
    },
  }),
});
export class Data extends Real {
  get storage() { return (this.limited ??= limited(super.storage)); }
}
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
			"d1_limits.js": { type: "esm", contents: read("dev/d1_limits.mjs") },
			"build/app.wasm": { type: "wasm", contents: fs.readFileSync(path.join(root, "build/app.wasm")) },
			...Object.fromEntries(["worker.js", "gate_exempt.mjs", "fetch.mjs", "sse.mjs", "build/static.mjs", "packages/cf_host/cloudflare.js", "packages/cf_host/blood-worker.js"]
				.map((f) => [f, { type: "esm", contents: read(f) }])),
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
