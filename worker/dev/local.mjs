// Shared local harness: builds nothing, starts one Miniflare at a time with a sqlite-backed Data
// Durable Object and disposes it in finally. Set persistDir to keep its SQLite file between starts.
import fs from "node:fs";
import { gunzipSync } from "node:zlib";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Miniflare } from "miniflare";

export const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const read = (f) => fs.readFileSync(path.join(root, f), "utf8");

export function manifest() {
	return {
		mainModule: "worker.js",
		modules: {
			"worker.js": { type: "esm", contents: read("worker.js") },
			"build/worker.js": { type: "esm", contents: read("build/worker.js") },
			"build/shim.mjs": { type: "esm", contents: read("build/shim.mjs") },
			"build/app.wasm": { type: "wasm", contents: fs.readFileSync(path.join(root, "build/app.wasm")) },
			"build/static.mjs": { type: "esm", contents: read("build/static.mjs") },
			"vendor/vsuite/js/fetch.mjs": { type: "esm", contents: read("vendor/vsuite/js/fetch.mjs") },
		},
	};
}

export async function start({ persist, loader = "test-loader-secret", omitLoader = false, testing = "1", env = {}, compatibilityDate = "2026-12-22", https = false } = {}) {
	const mf = new Miniflare({
		...(https ? { https: true } : {}),
		...(persist ? { resourcePersistencePath: persist } : {}),
		workers: [{
			config: {
				name: "vtodo-blood",
				compatibilityDate,
				manifest: manifest(),
				env: { ...(omitLoader ? {} : { LOADER_TOKEN: { type: "text", value: loader } }), LOADER_TESTING: { type: "text", value: testing }, ...Object.fromEntries(Object.entries(env).map(([k, v]) => [k, { type: "text", value: v }])) },
				exports: { Data: { type: "durable-object", storage: "sqlite" } },
			},
		}],
	});
	async function call(method, url, body, headers = {}) {
		const h = { ...headers };
		if (loader && !("x-loader-token" in h)) h["x-loader-token"] = loader;
		if (body !== undefined) h["content-type"] = "application/json";
		const res = await mf.dispatchFetch("http://localhost/" + url.replace(/^\//, ""), {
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
	return { mf, call };
}
