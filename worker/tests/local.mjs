// Starts the Worker on this machine with its own D1 database, for the checks and the browser tests.
import fs from "node:fs";
import path from "node:path";
import { Miniflare, Response, fetch } from "miniflare";

const root = path.dirname(import.meta.dirname);
const read = (f) => fs.readFileSync(path.join(root, f), "utf8");

// D1 with Cloudflare's limits, which Miniflare doesn't have, and the time that a check asks for. With x-meanwhile, somebody
// else runs that statement after the request's first trip, or after as many as x-meanwhile-times says.
// With x-clock it isn't a request, but the minute of the clock.
const entry = `import app from "./worker.js";
import { limited } from "./limits.js";
const clock = Date.now;
let trips = 0;
const counted = (env, meanwhile, times) => {
	const DB = new Proxy(limited(env.DB), { get(db, k) { if (k === "batch") return async (all) => { trips++; const rows = await db.batch(all); if (meanwhile && times-- > 0) await env.DB.prepare(meanwhile).run(); return rows; }; return db[k]; } });
	const VUPLOAD = { fetch: (url, init) => fetch(env.VUPLOAD_AT ? url.replace("https://vupload.internal", env.VUPLOAD_AT) : url, init) };
	return new Proxy(env, { get: (t, k) => (k === "DB" ? DB : k === "VUPLOAD" ? VUPLOAD : t[k]) });
};
export default {
	async fetch(request, env, ctx) {
		const now = request.headers.get("x-vtodo-now");
		Date.now = now ? () => Number(now) * 1000 : clock;
		trips = 0;
		const bindings = counted(env, request.headers.get("x-meanwhile"), Number(request.headers.get("x-meanwhile-times") ?? 1));
		if (request.headers.has("x-clock")) { await app.scheduled({ scheduledTime: Date.now(), cron: "* * * * *" }, bindings, ctx); return new Response(); }
		const answer = await app.fetch(request, bindings, ctx);
		const out = new Response(answer.body, answer);
		out.headers.set("x-trips", String(trips));
		return out;
	},
};`;

/** Nothing of a test leaves this machine: only stand-ins on it answer, also when the Worker asks them with https. */
const offline = async (request) => {
	if (!["127.0.0.1", "localhost"].includes(new URL(request.url).hostname)) return new Response("tests stay on this machine", { status: 599 });
	const body = ["GET", "HEAD"].includes(request.method) ? undefined : await request.arrayBuffer();
	return fetch(request.url.replace(/^https:/, "http:"), { method: request.method, headers: request.headers, body, redirect: "manual" });
};

export const statementsOf = (sql) => sql.split("\n").filter((l) => l && !l.startsWith("--")).map((l) => l.replace(/;$/, ""));

/**
 * With the tables, and in them what `rows` (statements) puts there. `outside` answers what the Worker asks others, and
 * `vupload` is where a stand-in for vUpload is.
 */
export async function start({ env = {}, rows = [], port, outside, vupload = "" } = {}) {
	const esm = (contents) => ({ type: "esm", contents });
	const mf = new Miniflare({
		...(port === undefined ? {} : { host: "127.0.0.1", port }),
		workers: [{
			dev: { outboundService: { type: "fetcher", handler: outside ?? offline } },
			config: {
				name: "vtodo", compatibilityDate: "2026-12-22",
				assets: { directory: path.join(root, "build/public"), hasUserWorker: true },
				manifest: {
					mainModule: "entry.js",
					modules: {
						"entry.js": esm(entry), "worker.js": esm(read("worker.js")), "host/blood-worker.js": esm(read("host/blood-worker.js")), "limits.js": esm(read("tests/limits.mjs")),
						"build/worker.wasm": { type: "wasm", contents: fs.readFileSync(path.join(root, "build/worker.wasm")) },
					},
				},
				env: { DB: { type: "d1", id: "vtodo" }, ASSETS: { type: "assets" }, EXPORTS: { type: "r2", name: "vtodo-files" }, ...Object.fromEntries(Object.entries({ ...env, VUPLOAD_AT: vupload }).map(([k, value]) => [k, { type: "text", value }])) },
			},
		}],
	});
	const db = await mf.getD1Database("DB");
	const all = [...statementsOf(read("migrations/0001_init.sql")), ...rows];
	for (let i = 0; i < all.length; i += 100) await db.batch(all.slice(i, i + 100).map((s) => db.prepare(s)));
	return { mf, db };
}
