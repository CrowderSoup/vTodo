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

function limitedShim() {
	let s = read("build/shim.mjs");
	const importLine = 'import { checkDOValueBytes, checkDORowValues, checkDOValueRows } from "./do_limits.js";\n';
	s = importLine + s;
	const putOld = 'try{return y.kv.put(s(i,f),s(d,m)),0}catch(k){return o(String(k?.message??k)),-2}';
	const putNew = 'try{checkDOValueBytes("key",f);checkDOValueBytes("value",m);return y.kv.put(s(i,f),s(d,m)),0}catch(k){return o(String(k?.message??k)),-2}';
	if (!s.includes(putOld)) throw new Error("local shim: st_put pattern missing");
	s = s.replace(putOld, putNew);
	const getOld = 'try{const m=d.kv.get(s(i,f));return m==null?-1:o(typeof m=="string"?m:JSON.stringify(m))}catch(m){return o(String(m?.message??m)),-2}';
	const getNew = 'try{const __g=d.kv.get(s(i,f));if(__g==null)return -1;const __gs=typeof __g=="string"?__g:JSON.stringify(__g);checkDOValueBytes("value",new TextEncoder().encode(__gs).length);return o(__gs)}catch(m){return o(String(m?.message??m)),-2}';
	if (!s.includes(getOld)) throw new Error("local shim: st_get pattern missing");
	s = s.replace(getOld, getNew);
	const sqlOld = 'try{const S=k.sql.exec(s(i,f),...gt(b(d,m)));if(y)return o(Tt(S.columnNames,[...S.raw()]));for(const O of S.raw());const x=S.rowsWritten??0,';
	const sqlNew = 'try{const __v=gt(b(d,m));checkDORowValues(__v);const S=k.sql.exec(s(i,f),...__v);if(y){const __rs=[...S.raw()];checkDOValueRows(__rs);return o(Tt(S.columnNames,__rs))}for(const O of S.raw())checkDORowValues(O);const x=S.rowsWritten??0,';
	if (!s.includes(sqlOld)) throw new Error("local shim: st_sql pattern missing");
	s = s.replace(sqlOld, sqlNew);
	return s;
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
