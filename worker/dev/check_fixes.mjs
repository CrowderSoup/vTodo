// Committed checks for fixes 1-12, sign-in/linking, DCR/OAuth PKCE/refresh/device/revocation.
import fs from "node:fs";
import path from "node:path";
import { gunzipSync } from "node:zlib";
import { start, root } from "./local.mjs";

let checks = 0, failed = 0;
const ok = (c, n) => { checks++; if (!c) { failed++; console.error("FAIL", n); } };
const eq = (a, b, n) => ok(a === b, `${n} (got ${JSON.stringify(a)}, want ${JSON.stringify(b)})`);
const form = (o) => new URLSearchParams(o).toString();
const b64u = (b) => Buffer.from(b).toString("base64url");

async function req(mf, url, opts = {}) {
	const r = await mf.dispatchFetch(url, { redirect: "manual", ...opts });
	let raw = new Uint8Array(await r.arrayBuffer());
	if (raw.length > 2 && raw[0] === 0x1f && raw[1] === 0x8b) raw = new Uint8Array(gunzipSync(raw));
	const text = new TextDecoder().decode(raw);
	let json = null; try { json = JSON.parse(text); } catch {}
	return { status: r.status, headers: r.headers, text, json, cookies: (r.headers.getSetCookie?.() ?? []).map((c) => c.split(";")[0]) };
}
const L = { "x-loader-token": "test-loader-secret" };
const dom = async (mf, op, args, h = {}) => (await req(mf, "http://localhost/_test/domain", { method: "POST", headers: { ...L, "content-type": "application/json", ...h }, body: JSON.stringify({ op, args: JSON.stringify(args) }) })).json;

// Fix 7: secrets have no default and sign-in refuses without one.
{
	const { mf } = await start();
	try {
		const r = await req(mf, "http://localhost/login/");
		eq(r.status, 503, "login refused without SECRET_KEY");
		ok(r.cookies.every((c) => !c.includes("vtodo_oidc")), "no trip cookie without secret");
	} finally { await mf.dispose(); }
}

const { mf } = await start({ autoOpen: false, env: { SECRET_KEY: "test-secret-key" } });
const base = "http://localhost";
try {
	// fix 8: loader sequences: missing and lower than MAX are refused.
	const seqTables = [...fs.readFileSync(path.join(root, "migrations/0001_t01_init.sql"), "utf8").matchAll(/CREATE TABLE "([^"]+)" \("id" INTEGER PRIMARY KEY AUTOINCREMENT/g)].map((m) => m[1]);
	ok(seqTables.length === 42, `42 id tables parsed (${seqTables.length})`);
	const emptyExpected = {};
	for (const t of seqTables) emptyExpected[t] = 0;
	// add new/internal tables with no id
	for (const t of ["auth_account_links", "request_receipts"]) emptyExpected[t] = 0;
	const allTables = [...new Set([...seqTables, ...fs.readFileSync(path.join(root, "migrations/0001_t01_init.sql"), "utf8").matchAll(/CREATE TABLE "([^"]+)"/g)].map((m) => m[1]))];
	for (const t of allTables) emptyExpected[t] = emptyExpected[t] ?? 0;
	await req(mf, `${base}/_load/begin`, { method: "POST", headers: { ...L, "content-type": "application/json" }, body: JSON.stringify({ run: "seq-test", manifest_hash: "h" }) });
	let fin = (await req(mf, `${base}/_load/finish`, { method: "POST", headers: { ...L, "content-type": "application/json" }, body: JSON.stringify({ run: "seq-test", expected: JSON.stringify(emptyExpected), sequences: "{}" }) })).json;
	ok(fin.ok === false && String(fin.error).includes("missing sequences"), `missing sequence refused: ${JSON.stringify(fin)}`);
	const seqs = Object.fromEntries(seqTables.map((t) => [t, { last_value: "0", is_called: true }]));
	await req(mf, `${base}/_load/step`, { method: "POST", headers: { ...L, "content-type": "application/json" }, body: JSON.stringify({ run: "seq-test", table: "waitlist_waitlistentry", cursor: 0, rows: `[[5,"x@example.com","2026-01-01T00:00:00Z"]]` }) });
	const exp2 = { ...emptyExpected, waitlist_waitlistentry: 1 };
	fin = (await req(mf, `${base}/_load/finish`, { method: "POST", headers: { ...L, "content-type": "application/json" }, body: JSON.stringify({ run: "seq-test", expected: JSON.stringify(exp2), sequences: JSON.stringify(seqs) }) })).json;
	ok(fin.ok === false && String(fin.error).includes("sequence lower than max id"), `low sequence refused: ${JSON.stringify(fin)}`);
	await req(mf, `${base}/_load/open`, { method: "POST", headers: { ...L, "content-type": "application/json" }, body: JSON.stringify({ test_open: true }) });

	// Setup four people and shared workspace.
	const h1 = await dom(mf, "t08_create_human", { id: 1, username: "u1", display_name: "Owner", timezone: "UTC", now: "2026-01-01T00:00:00Z" });
	for (const [id, name] of [[2, "Member"], [3, "Viewer"], [4, "Outsider"]]) await dom(mf, "t08_create_human", { id, username: `u${id}`, display_name: name, timezone: "UTC", now: "2026-01-01T00:00:00Z" });
	const shared = (await dom(mf, "t08_create_shared", { owner_id: 1, name: "Shared", now: "2026-01-01T00:00:00Z" })).workspace_id;
	await dom(mf, "t08_add_member", { workspace_id: shared, user_id: 2, role: "member", now: "2026-01-01T00:00:00Z" });
	await dom(mf, "t08_add_member", { workspace_id: shared, user_id: 3, role: "viewer", now: "2026-01-01T00:00:00Z" });
	const tok = {};
	for (const id of [1, 2, 3, 4]) {
		const g = await dom(mf, "t04_google_sign_in", { email: `u${id}@example.com`, email_verified: true, name: `U${id}`, device_name: "Phone", now: "2026-01-01T00:00:00Z" });
		// Google sign-in created its own account; link that account's email to our t08 ids not needed: use returned user id for permissions.
		tok[id] = g;
	}
	// Map actual users by email: use t04 auth on created tokens; tests use actual user ids from tokens.
	const uid = (k) => tok[k].user_id;
	// Recreate workspace using actual accounts? t08 users separate from Google accounts. Simpler make all via Google, share ws owned by uid1.
	const ws = (await dom(mf, "t08_create_shared", { owner_id: uid(1), name: "Team", now: "2026-01-01T00:00:00Z" })).workspace_id;
	await dom(mf, "t08_add_member", { workspace_id: ws, user_id: uid(2), role: "member", now: "2026-01-01T00:00:00Z" });
	await dom(mf, "t08_add_member", { workspace_id: ws, user_id: uid(3), role: "viewer", now: "2026-01-01T00:00:00Z" });
	const H = (k, w) => { const h = { authorization: "Token " + tok[k].token }; if (w !== undefined) h["x-workspace-id"] = String(w); return h; };
	const now = 1767225600; // 2026-01-01T00:00:00Z
	const frozen = { "x-vtodo-now": String(now) };
	const create = async (k, w, body) => (await req(mf, `${base}/api/v1/tasks/`, { method: "POST", headers: { ...H(k, w), ...frozen, "content-type": "application/json" }, body: JSON.stringify(body) })).json;
	const t1 = await create(1, ws, { title: "Shared task" });
	ok(t1.id > 0, "owner creates shared task");

	// fix 3: X-Workspace-Id is enforced on single task.
	const personal1 = (await dom(mf, "t04_google_sign_in", { email: "u1@example.com", email_verified: true, name: "U1", device_name: "P2", now: "2026-01-02T00:00:00Z" })); // same user new token
	const pws = (await dom(mf, "t10_tasks_list", { viewer_id: uid(1), now: "2026-01-01T00:00:00Z" })).length >= 0 ? (await dom(mf, "t04_auth_api", { token: tok[1].token, now: "2026-01-01T00:00:00Z" })).account_id : 0;
	let r = await req(mf, `${base}/api/v1/tasks/${t1.id}/`, { headers: { ...H(1, 0), ...frozen } });
	// wrong workspace header: use t08 personal workspace of user uid1 drawn via creating task without header then reading its workspace by list? Use shared id+1 nonexistent safe:
	const personalWsId = (await req(mf, `${base}/api/v1/tasks/`, { method: "POST", headers: { ...H(1, 0), ...frozen, "content-type": "application/json" }, body: JSON.stringify({ title: "Personal" }) })).json.id;
	// get personal workspace id by query? t10 returns task; fetch via object domain list gives no workspace id. Use different existing workspace: create another shared owned by uid1.
	const otherWs = (await dom(mf, "t08_create_shared", { owner_id: uid(1), name: "Other", now: "2026-01-01T00:00:00Z" })).workspace_id;
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/`, { headers: { ...H(1, otherWs), ...frozen } });
	eq(r.status, 404, "single task wrong X-Workspace-Id 404");
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/`, { headers: { ...H(1, ws), ...frozen } });
	eq(r.status, 200, "single task own X-Workspace-Id 200");
	r = await req(mf, `${base}/api/v1/tasks/`, { headers: { ...H(1, 999999), ...frozen } });
	eq(r.status, 404, "list nonexistent workspace 404");
	r = await req(mf, `${base}/api/v1/tasks/`, { headers: { ...H(1), "x-workspace-id": "garbage", ...frozen } });
	eq(r.status, 404, "garbage workspace header 404");

	// fix 2: outsider gets 404 for existing and missing ids across endpoints.
	for (const [m, suffix, body] of [["PATCH", "", { title: "Hack" }], ["DELETE", "", undefined], ["POST", "/move/", { new_status: "done" }], ["POST", "/claim/", {}], ["POST", "/release/", {}], ["POST", "/blocked-by/", { task: 999999 }]]) {
		for (const id of [t1.id, 999999]) {
			const r2 = await req(mf, `${base}/api/v1/tasks/${id}/${suffix}`, { method: m, headers: { ...H(4, ws), ...frozen, "content-type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
			eq(r2.status, 404, `outsider ${m} ${suffix} id=${id} -> 404`);
		}
	}

	// fix 4: viewer cannot claim/release; claim/release leave updated_at unchanged.
	const before = (await req(mf, `${base}/api/v1/tasks/${t1.id}/`, { headers: { ...H(1, ws), ...frozen } })).json;
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/claim/`, { method: "POST", headers: { ...H(3, ws), ...frozen, "content-type": "application/json" }, body: "{}" });
	eq(r.status, 403, "viewer claim 403");
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/release/`, { method: "POST", headers: { ...H(3, ws), ...frozen, "content-type": "application/json" }, body: "{}" });
	eq(r.status, 403, "viewer release 403");
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/claim/`, { method: "POST", headers: { ...H(2, ws), ...frozen, "content-type": "application/json" }, body: JSON.stringify({ lease_seconds: 60 }) });
	eq(r.status, 200, "member claim 200");
	eq(r.json.updated_at, before.updated_at, "claim does not change updated_at");
	// fix 1: claim live at same second, lapsed later (lapsed reads unclaimed)
	eq(r.json.claimed_by, uid(2), "claim live shown");
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/`, { headers: { ...H(2, ws), "x-vtodo-now": String(now + 3600) } });
	eq(r.json.claimed_by, null, "lapsed claim shown as unclaimed");

	// fix 6: viewer 0 has no access.
	for (const [op, args] of [
		["t10_task_get", { task_id: t1.id, viewer_id: 0, workspace_id: ws, now: "2026-01-01T00:00:00Z" }],
		["t10_tasks_list", { viewer_id: 0, workspace_id: ws, now: "2026-01-01T00:00:00Z" }],
		["t10_task_activity", { task_pk: t1.id, viewer_id: 0, workspace_id: ws, now: "2026-01-01T00:00:00Z" }],
	]) {
		const o = await dom(mf, op, args);
		if (Array.isArray(o)) ok(o.length === 0 || o[0].ok === false, `${op} viewer 0 denied`);
		else eq(o.ok, false, `${op} viewer 0 denied`);
	}

	// fix 5: claim-next skips tasks held by self and done-status raw tasks.
	const t2 = await create(2, ws, { title: "Assigned task", assignee: uid(2) });
	r = await req(mf, `${base}/api/v1/tasks/${t2.id}/claim/`, { method: "POST", headers: { ...H(2, ws), ...frozen, "content-type": "application/json" }, body: JSON.stringify({ lease_seconds: 60 }) });
	eq(r.status, 200, "member claims assigned task");
	const cn = await req(mf, `${base}/api/v1/tasks/claim-next/`, { method: "POST", headers: { ...H(2, ws), ...frozen, "content-type": "application/json" }, body: "{}" });
	ok(cn.status === 204 || (cn.json && cn.json.id !== t2.id), "claim-next skips task already held by self");

	// fix 11 & 12: Django-shaped errors, unknown body fields ignored.
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/claim/`, { method: "POST", headers: { ...H(2, ws), ...frozen, "content-type": "application/json" }, body: JSON.stringify({ lease_seconds: true }) });
	eq(r.status, 400, "bad lease 400");
	ok(r.json && r.json.lease_seconds && !String(r.text).includes("bad_lease"), "lease error uses Django field shape");
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/`, { method: "PATCH", headers: { ...H(1, ws), ...frozen, "content-type": "application/json" }, body: JSON.stringify({ title: "Renamed", totally_unknown: 1 }) });
	eq(r.status, 200, "unknown field ignored");
	eq(r.json.title, "Renamed", "known field updated");

	// sign-in linking and new-person signup modes / old links ignored.
	const s1 = await dom(mf, "t04_sign_in_session", { issuer: "https://id.crowder.cloud", sub: "ant-sub-1", email: "link@example.com", email_verified: true, name: "L", now: "2026-01-01T00:00:00Z", session_token: "sess-a", expires_at: "2030-01-01T00:00:00Z" });
	eq(s1.ok, true, "antigen creates new person");
	// old social/google rows do not count: simulate existing EmailIdentity owner via google sign-in, then antigen first link.
	const g = await dom(mf, "t04_google_sign_in", { email: "known@example.com", email_verified: true, name: "Known", device_name: "D", now: "2026-01-01T00:00:00Z" });
	const a = await dom(mf, "t04_sign_in_session", { issuer: "https://id.crowder.cloud", sub: "ant-sub-2", email: "known@example.com", email_verified: true, name: "Known2", now: "2026-01-01T00:00:00Z", session_token: "sess-b", expires_at: "2030-01-01T00:00:00Z" });
	eq(a.account, g.user_id, "verified email first-sign-in links existing account");
	const a2 = await dom(mf, "t04_sign_in_session", { issuer: "https://id.crowder.cloud", sub: "ant-sub-3", email: "known@example.com", email_verified: true, name: "X", now: "2026-01-01T00:00:00Z" });
	eq(a2.ok, false, "email already linked to another sub refused");
	// mapping conflict refusal
	const map = await dom(mf, "t04_apply_mapping", { links: [{ issuer: "https://id.crowder.cloud", sub: "ant-sub-2", account: g.user_id + 999 }], now: "2026-01-01T00:00:00Z" });
	eq(map.ok, false, "mapping to missing account refused");

	// DCR, code+PKCE, refresh grace, parallel refresh, device flow, revocation.
	const dcr = await req(mf, `${base}/o/register/`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ client_name: "Test", redirect_uris: ["https://client.example/cb"], grant_types: ["authorization_code", "refresh_token"], token_endpoint_auth_method: "none" }) });
	eq(dcr.status, 201, "DCR public client 201");
	const app = dcr.json;
	const badDcr = await req(mf, `${base}/o/register/`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ client_name: "Bad", grant_types: ["urn:ietf:params:oauth:grant-type:device_code"], token_endpoint_auth_method: "none" }) });
	eq(badDcr.status, 400, "DCR rejects device_code grant");
	// L1: client registration cannot choose the receipt id or time and throw away everyone's receipts.
	const dumpTable = async (table) => {
		const r = await req(mf, `${base}/_load/dump`, { method: "POST", headers: { ...L, "content-type": "application/json" }, body: JSON.stringify({ table, after: "", limit: 1000 }) });
		ok(r.status === 200 && r.json?.ok === true, `dump ${table}`);
		return r.json?.rows ?? [];
	};
	const seedReceipt = async (id, version) => {
		const r = await req(mf, `${base}/_load/test/migration`, { method: "POST", headers: { ...L, "content-type": "application/json" }, body: JSON.stringify({ migrations: JSON.stringify([{ version, name: "receipt_keep", statements: [`INSERT OR REPLACE INTO request_receipts (id,answer,created_at) VALUES ('${id}','old','2030-01-01T00:00:00Z')`] }]) }) });
		ok(r.status === 200 && r.json?.ok === true, `seed receipt ${id}`);
	};
	await seedReceipt("keep-post", 99300);
	const evilDcr = await req(mf, `${base}/o/register/`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ client_name: "Evil", redirect_uris: ["https://client.example/evil"], grant_types: ["authorization_code", "refresh_token"], token_endpoint_auth_method: "none", _request_id: "chosen-post", _receipt_now: "9999-12-31T00:00:00Z", now: "1999-01-01T00:00:00Z" }) });
	eq(evilDcr.status, 201, "DCR with reserved keys still registers");
	let receipts = await dumpTable("request_receipts");
	ok(JSON.stringify(receipts).includes("keep-post"), "DCR POST body does not delete old receipts");
	ok(!JSON.stringify(receipts).includes("chosen-post"), "DCR POST body _request_id is not a receipt id");
	ok(!JSON.stringify(receipts).includes("9999-12-31"), "DCR POST body _receipt_now is not used");
	let apps = await dumpTable("oauth2_provider_application");
	ok(!JSON.stringify(apps).includes("1999-01-01"), "DCR POST body now is not used");
	await seedReceipt("keep-put", 99301);
	const evilPut = await req(mf, `${base}/o/register/${evilDcr.json.client_id}/`, { method: "PUT", headers: { authorization: `Bearer ${evilDcr.json.registration_access_token}`, "content-type": "application/json" }, body: JSON.stringify({ client_name: "Evil2", redirect_uris: ["https://client.example/evil2"], grant_types: ["authorization_code", "refresh_token"], token_endpoint_auth_method: "none", _request_id: "chosen-put", _receipt_now: "9999-12-31T00:00:00Z", now: "1999-01-01T00:00:00Z" }) });
	eq(evilPut.status, 200, "DCR PUT with reserved keys still updates");
	receipts = await dumpTable("request_receipts");
	ok(JSON.stringify(receipts).includes("keep-put"), "DCR PUT body does not delete old receipts");
	ok(!JSON.stringify(receipts).includes("chosen-put"), "DCR PUT body _request_id is not a receipt id");
	ok(!JSON.stringify(receipts).includes("9999-12-31"), "DCR PUT body _receipt_now is not used");
	apps = await dumpTable("oauth2_provider_application");
	ok(!JSON.stringify(apps).includes("1999-01-01"), "DCR PUT body now is not used");
	const verifier = "verifier-" + "x".repeat(50);
	const challenge = b64u(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
	const cookie = "__Host-sessionid=sess-a";
	let ar = await req(mf, `${base}/o/authorize/`, { headers: { cookie } });
	eq(ar.status, 400, "authorize missing params 400");
	const q = { client_id: app.client_id, redirect_uri: "https://client.example/cb", response_type: "code", scope: "tasks", state: "st", code_challenge: challenge, code_challenge_method: "S256" };
	ar = await req(mf, `${base}/o/authorize/?${form(q)}`, { headers: { cookie } });
	eq(ar.status, 200, "authorize GET consent 200");
	const csrf = (ar.cookies.find((c) => c.includes("csrftoken")) ?? "").split("=")[1] ?? "";
	const postAllow = await req(mf, `${base}/o/authorize/`, { method: "POST", headers: { cookie: cookie + `; __Host-csrftoken=${csrf}`, origin: "https://todo.crowder.cloud", "content-type": "application/x-www-form-urlencoded" }, body: form({ ...q, csrfmiddlewaretoken: csrf, allow: "Authorize" }) });
	eq(postAllow.status, 302, "authorize POST redirects code");
	const code = new URL(postAllow.headers.get("location")).searchParams.get("code");
	ok(!!code, "authorization code issued");
	const tokenReq = (grant) => req(mf, `${base}/o/token/`, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body: form(grant) });
	let tk = await tokenReq({ grant_type: "authorization_code", client_id: app.client_id, code, redirect_uri: "https://client.example/cb", code_verifier: verifier });
	eq(tk.status, 200, "code exchange 200");
	const replayCode = await tokenReq({ grant_type: "authorization_code", client_id: app.client_id, code, redirect_uri: "https://client.example/cb", code_verifier: verifier });
	eq(replayCode.status, 400, "code replay rejected");
	// refresh keeps refresh token; grace returns same access; parallel refresh both succeed same
	const refs = await Promise.all([1, 2].map(() => tokenReq({ grant_type: "refresh_token", client_id: app.client_id, refresh_token: tk.json.refresh_token })));
	ok(refs.every((x) => x.status === 200), "parallel refresh both 200");
	eq(refs[0].json.access_token, refs[1].json.access_token, "parallel refresh same access token");
	eq(refs[0].json.refresh_token, tk.json.refresh_token, "auth-code refresh token stays same");
	// device flow with session cookie and csrf
	let dev = await req(mf, `${base}/o/device-authorization/`, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body: form({ client_id: "vchat", scope: "tasks" }) });
	eq(dev.status, 200, "device authorization 200");
	ok(/^[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}$/.test(dev.json.user_code), "user code format");
	let page = await req(mf, `${base}/o/device/?user_code=${dev.json.user_code}`, { headers: { cookie } });
	eq(page.status, 200, "device confirm page 200");
	ok(page.text.includes("Verified app") && page.text.includes("vChat"), "device page shows app and verified badge");
	const dcsrf = (page.cookies.find((c) => c.includes("csrftoken")) ?? "").split("=")[1] ?? "";
	let appr = await req(mf, `${base}/o/device/`, { method: "POST", headers: { cookie: cookie + `; __Host-csrftoken=${dcsrf}`, origin: "https://todo.crowder.cloud", "content-type": "application/x-www-form-urlencoded" }, body: form({ csrfmiddlewaretoken: dcsrf, user_code: dev.json.user_code, action: "approve" }) });
	eq(appr.status, 200, "device approve 200");
	const dt = await tokenReq({ grant_type: "urn:ietf:params:oauth:grant-type:device_code", client_id: "vchat", device_code: dev.json.device_code });
	eq(dt.status, 200, "device token issued");
	const dReplay = await tokenReq({ grant_type: "urn:ietf:params:oauth:grant-type:device_code", client_id: "vchat", device_code: dev.json.device_code });
	eq(dReplay.status, 400, "device code single-use");
	// device refresh rotates, then age revoked token and replay -> 400 and family revoked persisted.
	const dr = await tokenReq({ grant_type: "refresh_token", client_id: "vchat", refresh_token: dt.json.refresh_token });
	eq(dr.status, 200, "device refresh 200");
	ok(dr.json.refresh_token !== dt.json.refresh_token, "device refresh rotates token");
	await req(mf, `${base}/_load/test/migration`, { method: "POST", headers: { ...L, "content-type": "application/json" }, body: JSON.stringify({ migrations: JSON.stringify([{ version: 99001, name: "age_revoked", statements: [`UPDATE oauth2_provider_refreshtoken SET revoked = '2020-01-01T00:00:00.000000+00:00' WHERE token = '${dt.json.refresh_token}'`] }]) }) });
	const replay = await tokenReq({ grant_type: "refresh_token", client_id: "vchat", refresh_token: dt.json.refresh_token });
	eq(replay.status, 400, "reused rotated refresh rejected");
	let me = await req(mf, `${base}/api/v1/me/`, { headers: { authorization: "Bearer " + dr.json.access_token } });
	eq(me.status, 401, "family revocation persisted after error answer");
	// revoke endpoint
	const rv = await req(mf, `${base}/o/revoke_token/`, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body: form({ token: refs[0].json.access_token, client_id: app.client_id }) });
	eq(rv.status, 200, "revoke endpoint 200");
	me = await req(mf, `${base}/api/v1/me/`, { headers: { authorization: "Bearer " + refs[0].json.access_token } });
	eq(me.status, 401, "revoked access token refused");
} finally { await mf.dispose(); }

console.log(`${checks} regression/OAuth checks, ${failed} failed`);
if (failed) process.exit(1);
