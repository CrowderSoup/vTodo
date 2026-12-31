// Google Calendar's pages on D1: the connection state is used once, by the person who started it, and disconnect cleans up.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import http from "node:http";
import { startD1 } from "../d1.mjs";

const ORIGIN = "https://todo.crowder.cloud", NOW = 1793519100;
const KEY = "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=";
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const state = { createFail: false, calls: [] };
const server = http.createServer(async (req, res) => {
	let body = "";
	for await (const c of req) body += c;
	state.calls.push(`${req.method} ${req.url}`);
	const send = (st, obj) => { res.statusCode = st; if (obj === undefined) return res.end(); res.setHeader("content-type", "application/json"); res.end(JSON.stringify(obj)); };
	const form = new URLSearchParams(body);
	if (req.url === "/token") {
		if (form.get("grant_type") === "authorization_code") {
			if (form.get("code") === "norefresh") return send(200, { access_token: "at" });
			if (form.get("code") === "bad") return send(500, { error: "boom" });
			return send(200, { access_token: "at", refresh_token: "rt-1" });
		}
		if (form.get("refresh_token") !== "rt-1") return send(400, { error: "invalid_grant" });
		return send(200, { access_token: "at" });
	}
	if (req.url === "/revoke") return send(200, {});
	if (req.url === "/api/calendars" && req.method === "POST") {
		if (state.createFail) { state.createFail = false; return send(500, { error: "quota" }); }
		return send(200, { id: "cal-new" });
	}
	if (req.url.startsWith("/api/calendars/") && req.method === "DELETE") return send(204);
	send(404, { error: "no route" });
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const base = `http://127.0.0.1:${server.address().port}`;
const seed = [
	`INSERT INTO users_user (id,password,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',0,'owner','Owner','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)`,
	`INSERT INTO users_user (id,password,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (2,'!',0,'other','Other','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)`,
	`INSERT INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (10,'Personal','personal','2026-01-01T00:00:00Z',1),(11,'Other','personal','2026-01-01T00:00:00Z',2)`,
	`INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner','2026-01-01T00:00:00Z',1,10),(2,'owner','2026-01-01T00:00:00Z',2,11)`,
	`INSERT INTO tasks_taskstatus (name,slug,"order",color,is_done,workspace_id) VALUES ('To Do','todo',0,'',0,10),('Done','done',1,'',1,10),('To Do','todo',0,'',0,11),('Done','done',1,'',1,11)`,
	`INSERT INTO tasks_task (id,title,notes,status,"order",tags,created_at,updated_at,is_archived,recurrence_from,previous_status,workspace_id,ical_uid,field_values,field_reasons) VALUES (100,'Task','','todo',0,'[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',0,'completion','',10,'u100','{}','{}')`,
	`INSERT INTO integrations_externallink (provider,external_id,external_url,metadata,task_id) VALUES ('google_calendar','evt-1','','{}',100)`,
	`INSERT INTO django_session (session_key,session_data,expire_date) VALUES ('${sha("sess1")}','{"user_id":1}','2030-01-01T00:00:00Z')`,
	`INSERT INTO django_session (session_key,session_data,expire_date) VALUES ('${sha("sess2")}','{"user_id":2}','2030-01-01T00:00:00Z')`,
];
const { mf, db } = await startD1({
	env: { VTODO_PUBLIC_URL: ORIGIN, GOOGLE_CLIENT_ID: "cid", GOOGLE_CLIENT_SECRET: "csec", GOOGLE_AUTH_URL: `${base}/auth`, GOOGLE_TOKEN_URL: `${base}/token`, GOOGLE_REVOKE_URL: `${base}/revoke`, GOOGLE_CALENDAR_API_BASE: `${base}/api`, INTEGRATIONS_ENCRYPTION_KEY: KEY },
	rows: seed,
});
const send = (who, method, path, headers = {}) => mf.dispatchFetch(ORIGIN + path, { method, redirect: "manual", headers: { "x-vtodo-now": String(NOW), origin: ORIGIN, "sec-fetch-site": "same-origin", ...(who ? { cookie: `__Host-sessionid=${who}` } : {}), ...headers } });
const one = async (sql) => (await db.prepare(sql).all()).results[0];
try {
	// Connect stores a state in the person's session and sends Google's consent page.
	let r = await send("sess1", "GET", "/integrations/google-calendar/connect/");
	assert.equal(r.status, 302);
	const auth = new URL(r.headers.get("location"));
	assert.equal(auth.searchParams.get("redirect_uri"), `${ORIGIN}/integrations/google-calendar/callback/`);
	assert.equal(auth.searchParams.get("scope"), "https://www.googleapis.com/auth/calendar");
	const stateValue = auth.searchParams.get("state");
	assert.ok(stateValue.length >= 43);
	assert.equal(JSON.parse((await one(`SELECT session_data FROM django_session WHERE session_key = '${sha("sess1")}'`)).session_data).google_calendar_oauth_state, stateValue);
	console.log("PASS connect sends Google a one-time state kept in the person's session");

	// Another person cannot use it, and it stays for the person it was made for.
	r = await send("sess2", "GET", `/integrations/google-calendar/callback/?code=good&state=${encodeURIComponent(stateValue)}`);
	assert.equal(r.status, 302);
	assert.equal(r.headers.get("location"), "/settings/calendar/");
	assert.equal((await db.prepare("SELECT COUNT(*) AS n FROM integrations_googlecalendarconnection").first()).n, 0);
	assert.equal(JSON.parse((await one(`SELECT session_data FROM django_session WHERE session_key = '${sha("sess1")}'`)).session_data).google_calendar_oauth_state, stateValue);
	console.log("PASS another person's callback can't use the state");

	// The right person connects; the state is then gone, so a second callback fails.
	r = await send("sess1", "GET", `/integrations/google-calendar/callback/?code=good&state=${encodeURIComponent(stateValue)}`);
	assert.equal(r.status, 302);
	assert.equal(r.headers.get("location"), "/settings/calendar/");
	const conn = await db.prepare("SELECT calendar_id, refresh_token_encrypted, is_active, last_sync_error FROM integrations_googlecalendarconnection WHERE user_id = 1").first();
	assert.deepEqual([conn.calendar_id, conn.is_active, conn.last_sync_error], ["cal-new", 1, ""]);
	assert.ok(conn.refresh_token_encrypted.startsWith("gAAAAA"));
	assert.equal(JSON.parse((await one(`SELECT session_data FROM django_session WHERE session_key = '${sha("sess1")}'`)).session_data).google_calendar_oauth_state, undefined);
	const sess = JSON.parse((await one(`SELECT session_data FROM django_session WHERE session_key = '${sha("sess1")}'`)).session_data);
	assert.ok(sess._messages.some((m) => m.message === "Connected Google Calendar."));
	r = await send("sess1", "GET", `/integrations/google-calendar/callback/?code=good&state=${encodeURIComponent(stateValue)}`);
	assert.equal(r.headers.get("location"), "/settings/calendar/");
	const sess2 = JSON.parse((await one(`SELECT session_data FROM django_session WHERE session_key = '${sha("sess1")}'`)).session_data);
	assert.ok(sess2._messages.at(-1).message === "Google Calendar connection failed. Please try again.");
	console.log("PASS a state works once, and a repeated callback is refused");

	// Bad Google answers leave the connection as it was and flash what went wrong.
	for (const [code, text] of [["norefresh", "refresh token"], ["bad", "Couldn't connect"]]) {
		const st = new URL((await send("sess1", "GET", "/integrations/google-calendar/connect/")).headers.get("location")).searchParams.get("state");
		r = await send("sess1", "GET", `/integrations/google-calendar/callback/?code=${code}&state=${encodeURIComponent(st)}`);
		assert.equal(r.status, 302);
		const last = JSON.parse((await one(`SELECT session_data FROM django_session WHERE session_key = '${sha("sess1")}'`)).session_data)._messages.at(-1);
		assert.ok(last.message.includes(text), last.message);
	}
	state.createFail = true;
	const stFail = new URL((await send("sess1", "GET", "/integrations/google-calendar/connect/")).headers.get("location")).searchParams.get("state");
	r = await send("sess1", "GET", `/integrations/google-calendar/callback/?code=good&state=${encodeURIComponent(stFail)}`);
	assert.equal(r.status, 302);
	const afterFail = await db.prepare("SELECT calendar_id, is_active FROM integrations_googlecalendarconnection WHERE user_id = 1").first();
	assert.deepEqual([afterFail.calendar_id, afterFail.is_active], ["", 1]);
	console.log("PASS failed callbacks flash why and leave the connection setup incomplete");

	// Disconnect needs a matching person, refuses GET and other sites, and removes the connection and its links.
	assert.equal((await send("", "POST", "/integrations/google-calendar/disconnect/")).status, 302); // login
	r = await send("sess1", "POST", "/integrations/google-calendar/disconnect/", { origin: "https://evil.example", "sec-fetch-site": "cross-site" });
	assert.equal(r.status, 403);
	assert.equal((await send("sess1", "GET", "/integrations/google-calendar/disconnect/")).status, 405);
	assert.equal((await send("sess1", "OPTIONS", "/integrations/google-calendar/disconnect/")).status, 200);
	state.calls.length = 0;
	r = await send("sess1", "POST", "/integrations/google-calendar/disconnect/");
	assert.equal(r.status, 302);
	assert.equal(r.headers.get("location"), "/settings/calendar/");
	assert.deepEqual([(await db.prepare("SELECT COUNT(*) AS n FROM integrations_googlecalendarconnection").first()).n, (await db.prepare("SELECT COUNT(*) AS n FROM integrations_externallink").first()).n], [0, 0]);
	assert.ok(state.calls.some((c) => c === "POST /revoke"));
	const last = JSON.parse((await one(`SELECT session_data FROM django_session WHERE session_key = '${sha("sess1")}'`)).session_data)._messages.at(-1);
	assert.equal(last.message, "Disconnected Google Calendar.");
	console.log("PASS disconnect removes the connection and its links for its own person");
} finally { server.close(); await mf.dispose(); }
