// The front page's waitlist, and the admin panel: letters through a stand-in for Resend, and who tries too often.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import { startD1, statementsOf } from "../d1.mjs";

const ORIGIN = "https://todo.crowder.cloud", NOW = 1793519100;
const ownerKey = crypto.createHash("sha256").update("browser-owner").digest("hex");

const mail = [];
async function outside(request) {
	assert.equal(request.url, "https://api.resend.com/emails");
	const body = await request.json();
	mail.push({ body });
	return new Response("{}", { status: JSON.stringify(body.to).includes("fail") ? 500 : 200 });
}
const { mf, db } = await startD1({
	outside,
	env: { SECRET_KEY: "site-check-secret", VTODO_PUBLIC_URL: ORIGIN, ADMIN_EMAILS: "owner@example.test", RESEND_KEY: "test-key", DEFAULT_FROM_EMAIL: "vTodo <todo@example.test>" },
	rows: statementsOf(fs.readFileSync(new URL("../browser/fixture.sql", import.meta.url), "utf8")),
});
const one = (sql, ...bind) => db.prepare(sql).bind(...bind).first();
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
	const post = await send("/waitlist/", { method: "POST", body: "email=New%40Example.test", headers: { "cf-connecting-ip": "203.0.113.20" } });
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
	const failed = await send("/waitlist/", { method: "POST", body: "email=fail%40example.test", headers: { "cf-connecting-ip": "203.0.113.21" } });
	assert.equal(failed.status, 400);
	assert.equal((await one("SELECT count FROM tries WHERE key = 'waitlist_email:fail@example.test'")).count, 1);
	console.log("PASS a letter that cannot be sent is refused and still counts");

	// Three tries per address a day, then a polite refusal.
	for (let i = 1; i < 4; i++) {
		const r = await send("/waitlist/", { method: "POST", body: "email=repeat%40example.test", headers: { "cf-connecting-ip": "203.0.113.22" } });
		assert.equal(r.status, 200, `try ${i} answered ${r.status}`);
	}
	const limited = await send("/waitlist/", { method: "POST", body: "email=repeat%40example.test", headers: { "cf-connecting-ip": "203.0.113.22" } });
	assert.equal(limited.status, 400);
	const limitRow = await one("SELECT until, count FROM tries WHERE key = 'waitlist_email:repeat@example.test'");
	assert.deepEqual([limitRow.count, limitRow.until], [4, NOW + 86400]);
	console.log("PASS the waitlist answer rate limits an address and keeps its window");

	// Ten at once from one place: eight are let through, and none is lost in the counting.
	mail.length = 0;
	const many = await Promise.all(Array.from({ length: 10 }, (_, i) => send("/waitlist/", { method: "POST", body: `email=at-once-${i}%40example.test`, headers: { "cf-connecting-ip": "203.0.113.23" } })));
	assert.deepEqual([many.filter((r) => r.status === 200).length, mail.length], [8, 8]);
	assert.equal((await one("SELECT count FROM tries WHERE key = 'waitlist_ip:203.0.113.23'")).count, 10);
	console.log("PASS ten at once are counted one by one");

	// Another page of ours, or none, can't change anything here.
	assert.equal((await send("/admin-panel/signup-mode/", { method: "POST", body: "signup_mode=private", who: "owner", headers: { origin: "https://evil.example", "sec-fetch-site": "cross-site" } })).status, 403);
	for (const who of ["member", "agent"]) assert.equal((await send("/admin-panel/signup-mode/", { method: "POST", body: "signup_mode=private", who })).status, 403);
	assert.equal((await send("/admin-panel/signup-mode/", { method: "POST", body: "signup_mode=private", who: "owner" })).status, 302);
	assert.equal((await one("SELECT signup_mode FROM siteadmin_sitesettings WHERE id = 1")).signup_mode, "private");
	console.log("PASS only an admin on our own page changes who may sign up");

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
	const manyRow = await one("SELECT until, count FROM tries WHERE key = 'invite:many@example.test'");
	assert.deepEqual([manyRow.count, manyRow.until], [6, NOW + 3600]);
	console.log("PASS an address gets five invites an hour and no more");
} finally {
	await mf.dispose();
}
