// The site area on D1: mail through a stand-in, rate limits that start over after a clash, flashes kept together,
// and an invite that is sent once even when the request runs again.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import { Miniflare } from "miniflare";
import { statementsOf } from "../d1.mjs";
import { offline } from "../local.mjs";

const ORIGIN = "https://todo.crowder.cloud", NOW = 1793519100;
const root = new URL("../..", import.meta.url).pathname;
const read = (f) => fs.readFileSync(root + f, "utf8");
const ownerKey = crypto.createHash("sha256").update("browser-owner").digest("hex");

const mail = [];
const resend = http.createServer(async (req, res) => {
	const chunks = [];
	for await (const c of req) chunks.push(c);
	const body = Buffer.concat(chunks).toString("utf8");
	const json = JSON.parse(body);
	const status = JSON.stringify(json.to).includes("fail") ? 500 : 200;
	mail.push({ headers: req.headers, body: json });
	res.writeHead(status, { "content-type": "application/json" });
	res.end(status === 200 ? '{"id":"test"}' : '{"error":"refused"}');
});
await new Promise((r) => resend.listen(0, "127.0.0.1", r));
const mailUrl = `http://127.0.0.1:${resend.address().port}/emails`;

const entry = `import app from "./worker_d1.js";
import { wrapD1Env } from "./d1_limits.js";
const clock = Date.now;
let trips = 0;
const counted = (env, meanwhile, times) => {
	const limited = wrapD1Env(env);
	const DB = new Proxy(limited.DB, { get(db, k) { if (k === "batch") return async (all) => { trips++; const rows = await db.batch(all); if (meanwhile && times-- > 0) await env.DB.prepare(meanwhile).run(); return rows; }; return db[k]; } });
	return new Proxy(limited, { get: (t, k) => (k === "DB" ? DB : t[k]) });
};
export default {
	async fetch(request, env, ctx) {
		const now = request.headers.get("x-vtodo-now");
		Date.now = now ? () => Number(now) * 1000 : clock;
		trips = 0;
		const answer = await app.fetch(request, counted(env, request.headers.get("x-meanwhile"), Number(request.headers.get("x-meanwhile-times") ?? 1)), ctx);
		const out = new Response(answer.body, answer);
		out.headers.set("x-trips", String(trips));
		return out;
	},
};`;
const esm = (contents) => ({ type: "esm", contents });
const dev = {
	outboundService: {
		type: "fetcher",
		handler: async (request) => {
			const url = new URL(request.url);
			if (url.hostname === "api.resend.com" && url.pathname === "/emails") {
				const body = request.method === "GET" || request.method === "HEAD" ? undefined : await request.arrayBuffer();
				const headers = {};
				for (const [k, v] of request.headers) headers[k] = v;
				return await new Promise((resolve, reject) => {
					const r = http.request({ hostname: "127.0.0.1", port: resend.address().port, path: "/emails", method: request.method, headers }, (res) => {
						const chunks = [];
						res.on("data", (c) => chunks.push(c));
						res.on("end", () => {
							const h = new Headers();
							for (const [k, v] of Object.entries(res.headers)) if (Array.isArray(v)) for (const x of v) h.append(k, x); else if (v !== undefined) h.set(k, String(v));
							resolve(new Response(Buffer.concat(chunks), { status: res.statusCode, headers: h }));
						});
					});
					r.on("error", reject);
					if (body && body.byteLength > 0) r.write(Buffer.from(body));
					r.end();
				});
			}
			return offline.outboundService.handler(request);
		},
	},
};
const env = {
	SECRET_KEY: "site-check-secret", VTODO_PUBLIC_URL: ORIGIN, TIME_ZONE: "UTC", ADMIN_EMAILS: "owner@example.test",
	RESEND_KEY: "test-key", DEFAULT_FROM_EMAIL: "vTodo <todo@example.test>",
};
const mf = new Miniflare({
	workers: [{
		dev,
		config: {
			name: "vtodo", compatibilityDate: "2026-12-22",
			manifest: {
				mainModule: "entry.js",
				modules: {
					"entry.js": esm(entry), "worker_d1.js": esm(read("worker_d1.js")), "host/blood-worker.js": esm(read("host/blood-worker.js")), "d1_limits.js": esm(read("tests/d1_limits.mjs")),
					"build/steps.wasm": { type: "wasm", contents: fs.readFileSync(root + "build/steps.wasm") },
				},
			},
			env: { DB: { type: "d1", id: "vtodo" }, ...Object.fromEntries(Object.entries(env).map(([k, value]) => [k, { type: "text", value }])) },
		},
	}],
});
const db = await mf.getD1Database("DB");
const fixture = fs.readFileSync(root + "tests/browser/fixture.sql", "utf8");
const all = [...statementsOf(read("migrations_d1/0001_init.sql")), ...statementsOf(fixture)];
for (let i = 0; i < all.length; i += 100) await db.batch(all.slice(i, i + 100).map((s) => db.prepare(s)));

const one = (sql, ...bind) => db.prepare(sql).bind(...bind).first();
const allRows = (sql, ...bind) => db.prepare(sql).bind(...bind).all().then((r) => r.results);
const send = (path, { method = "GET", body, headers = {}, who = "" } = {}) => mf.dispatchFetch(ORIGIN + path, {
	method, body, redirect: "manual",
	headers: {
		"x-vtodo-now": String(NOW), origin: ORIGIN, "sec-fetch-site": "same-origin",
		...(body === undefined ? {} : { "content-type": "application/x-www-form-urlencoded" }),
		...(who ? { cookie: `__Host-sessionid=browser-${who}` } : {}),
		...headers,
	},
});
try {
	// A new waitlist address gets a confirmation letter; its link adds the address once.
	mail.length = 0;
	const post = await send("/waitlist/", { method: "POST", body: "email=New%40Example.test", headers: { "x-forwarded-for": "203.0.113.20" } });
	assert.equal(post.status, 200);
	assert.equal(mail.length, 1);
	assert.deepEqual(mail[0].body.to, ["new@example.test"]);
	const link = /https:\/\/todo\.crowder\.cloud\/waitlist\/confirm\/([^\s]+)\//.exec(mail[0].body.text);
	assert.ok(link, "the letter carries a confirmation link");
	const confirmed = await send(`/waitlist/confirm/${link[1]}/`);
	assert.equal(confirmed.status, 200);
	assert.equal((await one("SELECT COUNT(*) AS n FROM waitlist_waitlistentry WHERE email = 'new@example.test'")).n, 1);
	console.log("PASS the waitlist letter carries a working link and confirms the address");

	// A failed letter still counts the tries.
	const failed = await send("/waitlist/", { method: "POST", body: "email=fail%40example.test", headers: { "x-forwarded-for": "203.0.113.21" } });
	assert.equal(failed.status, 400);
	assert.equal((await one("SELECT count FROM site_rate_limit WHERE key = 'waitlist_email:fail@example.test'")).count, 1);
	console.log("PASS a letter that cannot be sent is refused and still counts");

	// Three tries per address a day, then a polite refusal.
	for (let i = 1; i < 4; i++) {
		const r = await send("/waitlist/", { method: "POST", body: "email=repeat%40example.test", headers: { "x-forwarded-for": "203.0.113.22" } });
		assert.equal(r.status, 200, `try ${i} answered ${r.status}`);
	}
	const limited = await send("/waitlist/", { method: "POST", body: "email=repeat%40example.test", headers: { "x-forwarded-for": "203.0.113.22" } });
	assert.equal(limited.status, 400);
	const limitRow = await one("SELECT resets_at, count FROM site_rate_limit WHERE key = 'waitlist_email:repeat@example.test'");
	assert.deepEqual([limitRow.count, limitRow.resets_at], [4, NOW + 86400]);
	console.log("PASS the waitlist answer rate limits an address and keeps its window");

	// The edit lands between the read and the write: it starts over, counts both hits, and sends one letter.
	mail.length = 0;
	const clash = await send("/waitlist/", {
		method: "POST", body: "email=clash%40example.test",
		headers: {
			"x-forwarded-for": "203.0.113.23",
			"x-meanwhile": `INSERT INTO site_rate_limit (key, resets_at, count) VALUES ('waitlist_ip:203.0.113.23', ${NOW + 3600}, 1)`,
		},
	});
	assert.equal(clash.status, 200);
	assert.equal((await one("SELECT count FROM site_rate_limit WHERE key = 'waitlist_ip:203.0.113.23'")).count, 2);
	assert.equal(mail.length, 1, "the letter goes after the write, once");
	console.log("PASS a rate limit changed under it starts over and still sends one letter");

	// Two sign-up mode changes at once leave both flashes.
	const [a, b] = await Promise.all([
		send("/admin-panel/signup-mode/", { method: "POST", body: "signup_mode=open", who: "owner" }),
		send("/admin-panel/signup-mode/", { method: "POST", body: "signup_mode=private", who: "owner" }),
	]);
	assert.ok([a.status, b.status].every((s) => s === 302), `signup modes answered ${a.status} ${b.status}`);
	const sess = await one("SELECT session_data FROM django_session WHERE session_key = ?", ownerKey);
	const messages = JSON.parse(sess.session_data)._messages ?? [];
	assert.equal(messages.filter((m) => m.message === "Signup mode updated.").length, 2);
	assert.ok(["open", "private"].includes((await one("SELECT signup_mode FROM siteadmin_sitesettings WHERE id = 1")).signup_mode));
	console.log("PASS two sign-up changes at once keep both flashes");

	// A change under an invite starts the request over; the same idempotency key goes with both sends.
	mail.length = 0;
	const again = await send("/admin-panel/invites/", {
		method: "POST", body: "email=again%40example.test", who: "owner",
		headers: { "x-meanwhile": `UPDATE django_session SET session_data = json_set(session_data, '$.other', 'kept') WHERE session_key = '${ownerKey}'` },
	});
	assert.equal(again.status, 302);
	assert.equal((await one("SELECT COUNT(*) AS n FROM siteadmin_siteinvite WHERE email = 'again@example.test'")).n, 1);
	const sentAgain = mail.filter((m) => m.body.to.includes("again@example.test"));
	assert.ok(sentAgain.length >= 2, "the invite ran again after the clash");
	assert.equal(new Set(sentAgain.map((m) => m.headers["idempotency-key"])).size, 1);
	const sess2 = JSON.parse((await one("SELECT session_data FROM django_session WHERE session_key = ?", ownerKey)).session_data);
	assert.equal(sess2.other, "kept");
	assert.ok((sess2._messages ?? []).some((m) => m.message === "Invited again@example.test."));
	console.log("PASS an invite sent again after a clash keeps its idempotency key and one row");

	// A failed invite leaves no row and says so in the session.
	const before = (await one("SELECT COUNT(*) AS n FROM siteadmin_siteinvite")).n;
	const badInvite = await send("/admin-panel/invites/", { method: "POST", body: "email=fail-invite%40example.test", who: "owner" });
	assert.equal(badInvite.status, 302);
	assert.equal((await one("SELECT COUNT(*) AS n FROM siteadmin_siteinvite")).n, before);
	const sess3 = JSON.parse((await one("SELECT session_data FROM django_session WHERE session_key = ?", ownerKey)).session_data);
	assert.ok((sess3._messages ?? []).some((m) => m.message === "Failed to send invite email. Please try again later."));
	console.log("PASS an invite whose letter fails leaves no row and flashes the failure");

	// Five letters to one address in an hour, then it stops sending.
	mail.length = 0;
	for (let i = 0; i < 6; i++) {
		const r = await send("/admin-panel/invites/", { method: "POST", body: "email=many%40example.test", who: "owner" });
		assert.equal(r.status, 302);
	}
	assert.equal((await one("SELECT COUNT(*) AS n FROM siteadmin_siteinvite WHERE email = 'many@example.test'")).n, 5);
	assert.equal(mail.filter((m) => m.body.to.includes("many@example.test")).length, 5);
	const manyRow = await one("SELECT resets_at, count FROM site_rate_limit WHERE key = 'invite:many@example.test'");
	assert.deepEqual([manyRow.count, manyRow.resets_at], [5, NOW + 3600]);
	console.log("PASS an address gets five invites an hour and no more");
	assert.equal((await one("SELECT COUNT(*) AS n FROM vtodo_sure")).n, 0);
} finally {
	await mf.dispose();
	resend.close();
}
