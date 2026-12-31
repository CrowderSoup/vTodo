// Who may do what through the API and object operations (outsiders, viewers, the workspace header), claiming tasks, and
// how programs get in: registering an OAuth client, code with PKCE, refreshing, device sign-in and revoking.
import fs from "node:fs";
import path from "node:path";
import { gunzipSync } from "node:zlib";
import { start, root } from "../local.mjs";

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

// secrets have no default and sign-in refuses without one.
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
	// loader sequences: missing and lower than MAX are refused.
	const seqTables = [...fs.readFileSync(path.join(root, "migrations/0001_init.sql"), "utf8").matchAll(/CREATE TABLE "([^"]+)" \("id" INTEGER PRIMARY KEY AUTOINCREMENT/g)].map((m) => m[1]);
	ok(seqTables.length === 42, `42 id tables parsed (${seqTables.length})`);
	const emptyExpected = {};
	for (const t of seqTables) emptyExpected[t] = 0;
	// add new/internal tables with no id
	for (const t of ["auth_account_links", "request_receipts"]) emptyExpected[t] = 0;
	const allTables = [...new Set([...seqTables, ...fs.readFileSync(path.join(root, "migrations/0001_init.sql"), "utf8").matchAll(/CREATE TABLE "([^"]+)"/g)].map((m) => m[1]))];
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

	// Four people, and a workspace with the first three.
	const tok = {};
	for (const id of [1, 2, 3, 4]) {
		tok[id] = await dom(mf, "google_sign_in", { email: `u${id}@example.com`, email_verified: true, name: `U${id}`, device_name: "Phone", now: "2026-01-01T00:00:00Z" });
	}
	const uid = (k) => tok[k].user_id;
	const ws = (await dom(mf, "create_shared", { owner_id: uid(1), name: "Team", now: "2026-01-01T00:00:00Z" })).workspace_id;
	await dom(mf, "add_member", { workspace_id: ws, user_id: uid(2), role: "member", now: "2026-01-01T00:00:00Z" });
	await dom(mf, "add_member", { workspace_id: ws, user_id: uid(3), role: "viewer", now: "2026-01-01T00:00:00Z" });
	const H = (k, w) => { const h = { authorization: "Token " + tok[k].token }; if (w !== undefined) h["x-workspace-id"] = String(w); return h; };
	const now = 1767225600; // 2026-01-01T00:00:00Z
	const frozen = { "x-vtodo-now": String(now) };
	const create = async (k, w, body) => (await req(mf, `${base}/api/v1/tasks/`, { method: "POST", headers: { ...H(k, w), ...frozen, "content-type": "application/json" }, body: JSON.stringify(body) })).json;
	const t1 = await create(1, ws, { title: "Shared task" });
	ok(t1.id > 0, "owner creates shared task");

	// X-Workspace-Id is enforced on single task.
	let r = await req(mf, `${base}/api/v1/tasks/${t1.id}/`, { headers: { ...H(1, 0), ...frozen } });
	const otherWs = (await dom(mf, "create_shared", { owner_id: uid(1), name: "Other", now: "2026-01-01T00:00:00Z" })).workspace_id;
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/`, { headers: { ...H(1, otherWs), ...frozen } });
	eq(r.status, 404, "single task wrong X-Workspace-Id 404");
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/`, { headers: { ...H(1, ws), ...frozen } });
	eq(r.status, 200, "single task own X-Workspace-Id 200");
	r = await req(mf, `${base}/api/v1/tasks/`, { headers: { ...H(1, 999999), ...frozen } });
	eq(r.status, 404, "list nonexistent workspace 404");
	r = await req(mf, `${base}/api/v1/tasks/`, { headers: { ...H(1), "x-workspace-id": "garbage", ...frozen } });
	eq(r.status, 404, "garbage workspace header 404");
	// One query may bind 100 values: many tags, with every other filter on, must stay under it.
	const manyTags = Array.from({ length: 80 }, (_, n) => `exclude_tags=none${n}`).join("&");
	r = await req(mf, `${base}/api/v1/tasks/?open=1&claimable=1&${manyTags}`, { headers: { ...H(1, ws), ...frozen } });
	ok(r.status === 200 && r.json.some((t) => t.id === t1.id), `80 tag filters at once: ${r.status} ${r.text?.slice(0, 200)}`);
	// ?format=api answers with a page: what people wrote is text in it, not HTML.
	const odd = await create(1, ws, { title: "<script>alert(1)</script>" });
	r = await req(mf, `${base}/api/v1/tasks/${odd.id}/?format=api`, { headers: { ...H(1, ws), ...frozen } });
	ok(r.headers.get("content-type").startsWith("text/html") && r.text.includes("&lt;script&gt;alert(1)") && !r.text.includes("<script>"), "a title is escaped in the page of ?format=api");
	await req(mf, `${base}/api/v1/tasks/${odd.id}/`, { method: "DELETE", headers: { ...H(1, ws), ...frozen } });

	// outsider gets 404 for existing and missing ids across endpoints.
	for (const [m, suffix, body] of [["PATCH", "", { title: "Hack" }], ["DELETE", "", undefined], ["POST", "/move/", { new_status: "done" }], ["POST", "/claim/", {}], ["POST", "/release/", {}], ["POST", "/blocked-by/", { task: 999999 }]]) {
		for (const id of [t1.id, 999999]) {
			const r2 = await req(mf, `${base}/api/v1/tasks/${id}/${suffix}`, { method: m, headers: { ...H(4, ws), ...frozen, "content-type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
			eq(r2.status, 404, `outsider ${m} ${suffix} id=${id} -> 404`);
		}
	}

	// viewer cannot claim/release; claim/release leave updated_at unchanged.
	const before = (await req(mf, `${base}/api/v1/tasks/${t1.id}/`, { headers: { ...H(1, ws), ...frozen } })).json;
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/claim/`, { method: "POST", headers: { ...H(3, ws), ...frozen, "content-type": "application/json" }, body: "{}" });
	eq(r.status, 403, "viewer claim 403");
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/release/`, { method: "POST", headers: { ...H(3, ws), ...frozen, "content-type": "application/json" }, body: "{}" });
	eq(r.status, 403, "viewer release 403");
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/claim/`, { method: "POST", headers: { ...H(2, ws), ...frozen, "content-type": "application/json" }, body: JSON.stringify({ lease_seconds: 60 }) });
	eq(r.status, 200, "member claim 200");
	eq(r.json.updated_at, before.updated_at, "claim does not change updated_at");
	// claim live at same second, lapsed later (lapsed reads unclaimed)
	eq(r.json.claimed_by, uid(2), "claim live shown");
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/`, { headers: { ...H(2, ws), "x-vtodo-now": String(now + 3600) } });
	eq(r.json.claimed_by, null, "lapsed claim shown as unclaimed");

	// viewer 0 has no access.
	for (const [op, args] of [
		["task_get", { task_id: t1.id, viewer_id: 0, workspace_id: ws, now: "2026-01-01T00:00:00Z" }],
		["tasks_all", { viewer_id: 0, workspace_id: ws, now: "2026-01-01T00:00:00Z" }],
		["task_activity", { task_pk: t1.id, viewer_id: 0, workspace_id: ws, now: "2026-01-01T00:00:00Z" }],
	]) {
		const o = await dom(mf, op, args);
		if (Array.isArray(o)) ok(o.length === 0 || o[0].ok === false, `${op} viewer 0 denied`);
		else eq(o.ok, false, `${op} viewer 0 denied`);
	}

	// claim-next skips tasks held by self and done-status raw tasks.
	const t2 = await create(2, ws, { title: "Assigned task", assignee: uid(2) });
	r = await req(mf, `${base}/api/v1/tasks/${t2.id}/claim/`, { method: "POST", headers: { ...H(2, ws), ...frozen, "content-type": "application/json" }, body: JSON.stringify({ lease_seconds: 60 }) });
	eq(r.status, 200, "member claims assigned task");
	const cn = await req(mf, `${base}/api/v1/tasks/claim-next/`, { method: "POST", headers: { ...H(2, ws), ...frozen, "content-type": "application/json" }, body: "{}" });
	ok(cn.status === 204 || (cn.json && cn.json.id !== t2.id), "claim-next skips task already held by self");

	// errors name the field, unknown body fields ignored.
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/claim/`, { method: "POST", headers: { ...H(2, ws), ...frozen, "content-type": "application/json" }, body: JSON.stringify({ lease_seconds: true }) });
	eq(r.status, 400, "bad lease 400");
	ok(r.json && r.json.lease_seconds && !String(r.text).includes("bad_lease"), "a wrong lease is told under its field");
	r = await req(mf, `${base}/api/v1/tasks/${t1.id}/`, { method: "PATCH", headers: { ...H(1, ws), ...frozen, "content-type": "application/json" }, body: JSON.stringify({ title: "Renamed", totally_unknown: 1 }) });
	eq(r.status, 200, "unknown field ignored");
	eq(r.json.title, "Renamed", "known field updated");

	// sign-in linking and new-person signup modes / old links ignored.
	const s1 = await dom(mf, "sign_in_session", { issuer: "https://id.crowder.cloud", sub: "ant-sub-1", email: "link@example.com", email_verified: true, name: "L", now: "2026-01-01T00:00:00Z", session_token: "sess-a", expires_at: "2030-01-01T00:00:00Z" });
	eq(s1.ok, true, "antigen creates new person");
	// old social/google rows do not count: simulate existing EmailIdentity owner via google sign-in, then antigen first link.
	const g = await dom(mf, "google_sign_in", { email: "known@example.com", email_verified: true, name: "Known", device_name: "D", now: "2026-01-01T00:00:00Z" });
	const a = await dom(mf, "sign_in_session", { issuer: "https://id.crowder.cloud", sub: "ant-sub-2", email: "known@example.com", email_verified: true, name: "Known2", now: "2026-01-01T00:00:00Z", session_token: "sess-b", expires_at: "2030-01-01T00:00:00Z" });
	eq(a.account, g.user_id, "verified email first-sign-in links existing account");
	const a2 = await dom(mf, "sign_in_session", { issuer: "https://id.crowder.cloud", sub: "ant-sub-3", email: "known@example.com", email_verified: true, name: "X", now: "2026-01-01T00:00:00Z" });
	eq(a2.ok, false, "email already linked to another sub refused");

	// DCR, code+PKCE, refresh grace, parallel refresh, device flow, revocation.
	const dcr = await req(mf, `${base}/o/register/`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ client_name: "Test", redirect_uris: ["https://client.example/cb"], grant_types: ["authorization_code", "refresh_token"], token_endpoint_auth_method: "none" }) });
	eq(dcr.status, 201, "DCR public client 201");
	const app = dcr.json;
	const badDcr = await req(mf, `${base}/o/register/`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ client_name: "Bad", grant_types: ["urn:ietf:params:oauth:grant-type:device_code"], token_endpoint_auth_method: "none" }) });
	eq(badDcr.status, 400, "DCR rejects device_code grant");
	// client registration cannot choose the receipt id or time and throw away everyone's receipts.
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
	// Outside clients may send null text fields and unknown metadata; our own PUT arguments always win.
	const nullDcr = await req(mf, `${base}/o/register/`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ client_name: null, redirect_uris: ["https://client.example/null"], grant_types: ["authorization_code"], token_endpoint_auth_method: null, client_uri: "https://client.example", logo_uri: "https://client.example/logo.png" }) });
	eq(nullDcr.status, 201, "DCR accepts null text fields and unknown metadata");
	eq(nullDcr.json?.token_endpoint_auth_method, "client_secret_basic", "null token_endpoint_auth_method takes the default");
	ok(!!nullDcr.json?.client_secret && !("client_name" in (nullDcr.json ?? {})), "null client_name is empty");
	const nullPut = await req(mf, `${base}/o/register/${nullDcr.json.client_id}/`, { method: "PUT", headers: { authorization: `Bearer ${nullDcr.json.registration_access_token}`, "content-type": "application/json" }, body: JSON.stringify({ client_name: null, redirect_uris: ["https://client.example/null2"], grant_types: ["authorization_code"], token_endpoint_auth_method: null, client_uri: "https://client.example", logo_uri: "https://client.example/logo.png", path_client_id: "hijack", registration_access_token: "hijack", read_only: true, delete_application: true }) });
	eq(nullPut.status, 200, "DCR PUT accepts null text fields and ignores our argument names");
	eq(nullPut.json?.client_id, nullDcr.json.client_id, "DCR PUT keeps our client id");
	ok(!!nullPut.json?.registration_access_token && nullPut.json.registration_access_token !== "hijack" && nullPut.json.registration_access_token !== nullDcr.json.registration_access_token, "DCR PUT rotates our registration token");
	ok(!("delete" in (nullPut.json ?? {})), "DCR PUT ignores a client-supplied delete_application");
	eq(JSON.stringify(nullPut.json?.redirect_uris), JSON.stringify(["https://client.example/null2"]), "DCR PUT still updates metadata beside nulls");
	eq(nullPut.json?.token_endpoint_auth_method, "client_secret_basic", "DCR PUT null auth method takes the default");
	const verifier = "verifier-" + "x".repeat(50);
	const challenge = b64u(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
	const cookie = "__Host-sessionid=sess-a";
	let ar = await req(mf, `${base}/o/authorize/`, { headers: { cookie } });
	eq(ar.status, 400, "authorize missing params 400");
	const q = { client_id: app.client_id, redirect_uri: "https://client.example/cb", response_type: "code", scope: "tasks", state: "st", code_challenge: challenge, code_challenge_method: "S256" };
	ar = await req(mf, `${base}/o/authorize/?${form(q)}`, { headers: { cookie } });
	eq(ar.status, 200, "authorize GET consent 200");
	const postAllow = await req(mf, `${base}/o/authorize/`, { method: "POST", headers: { cookie: cookie, origin: "https://todo.crowder.cloud", "content-type": "application/x-www-form-urlencoded" }, body: form({ ...q, allow: "Authorize" }) });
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
	// device flow with a session cookie
	let dev = await req(mf, `${base}/o/device-authorization/`, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body: form({ client_id: "vchat", scope: "tasks" }) });
	eq(dev.status, 200, "device authorization 200");
	ok(/^[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}$/.test(dev.json.user_code), "user code format");
	let page = await req(mf, `${base}/o/device/?user_code=${dev.json.user_code}`, { headers: { cookie } });
	eq(page.status, 200, "device confirm page 200");
	ok(page.text.includes("Verified app") && page.text.includes("vChat"), "device page shows app and verified badge");
	let appr = await req(mf, `${base}/o/device/`, { method: "POST", headers: { cookie: cookie, origin: "https://todo.crowder.cloud", "content-type": "application/x-www-form-urlencoded" }, body: form({ user_code: dev.json.user_code, action: "approve" }) });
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

	// A deactivated person's code is refused like an unknown code, their tokens introspect inactive, and reactivation restores the rule.
	const inactiveSession = "sess-inactive";
	const signed = await dom(mf, "sign_in_session", { issuer: "https://id.crowder.cloud", sub: "ant-sub-inactive", email: "inactive@example.com", email_verified: true, name: "Inactive", now: "2026-01-01T00:00:00Z", session_token: inactiveSession, expires_at: "2030-01-01T00:00:00Z" });
	eq(signed.ok, true, "inactive check signs in");
	const inactiveCookie = `__Host-sessionid=${inactiveSession}`;
	const authorizeCode = async () => {
		const res = await req(mf, `${base}/o/authorize/`, { method: "POST", headers: { cookie: inactiveCookie, origin: "https://todo.crowder.cloud", "content-type": "application/x-www-form-urlencoded" }, body: form({ ...q, allow: "Authorize" }) });
		eq(res.status, 302, "inactive check authorizes code");
		return new URL(res.headers.get("location")).searchParams.get("code");
	};
	const activeCode = await authorizeCode();
	const activeTk = await tokenReq({ grant_type: "authorization_code", client_id: app.client_id, code: activeCode, redirect_uri: "https://client.example/cb", code_verifier: verifier });
	eq(activeTk.status, 200, "active token issued for introspection");
	const pendingCode = await authorizeCode();
	const introspect = (token) => req(mf, `${base}/o/introspect/`, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body: form({ client_id: app.client_id, token }) });
	let intro = await introspect(activeTk.json.access_token);
	eq(intro.status, 200, "valid token introspects 200");
	eq(intro.json?.active, true, "valid token is active before deactivation");
	const setActive = async (id, active, version) => {
		const res = await req(mf, `${base}/_load/test/migration`, { method: "POST", headers: { ...L, "content-type": "application/json" }, body: JSON.stringify({ migrations: JSON.stringify([{ version, name: active ? "person_active" : "person_inactive", statements: [`UPDATE users_user SET is_active = ${active ? 1 : 0} WHERE id = ${id}`] }]) }) });
		ok(res.status === 200 && res.json?.ok === true, `set person active ${active}`);
	};
	await setActive(signed.account, false, 99302);
	const accessBefore = (await dumpTable("oauth2_provider_accesstoken")).length;
	const refreshBefore = (await dumpTable("oauth2_provider_refreshtoken")).length;
	const deadExchange = await tokenReq({ grant_type: "authorization_code", client_id: app.client_id, code: pendingCode, redirect_uri: "https://client.example/cb", code_verifier: verifier });
	const unknownExchange = await tokenReq({ grant_type: "authorization_code", client_id: app.client_id, code: "not-a-code", redirect_uri: "https://client.example/cb", code_verifier: verifier });
	eq(deadExchange.status, unknownExchange.status, "inactive person's code is refused like an unknown code");
	eq(deadExchange.text, unknownExchange.text, "inactive person's code gets the same words as an unknown code");
	eq(deadExchange.status, 400, "inactive person's code returns 400");
	eq(deadExchange.json?.error, "invalid_grant", "inactive person's code error is invalid_grant");
	eq((await dumpTable("oauth2_provider_accesstoken")).length, accessBefore, "refused code exchange writes no access tokens");
	eq((await dumpTable("oauth2_provider_refreshtoken")).length, refreshBefore, "refused code exchange writes no refresh tokens");
	intro = await introspect(activeTk.json.access_token);
	const unknownIntro = await introspect("not-a-token");
	eq(intro.status, unknownIntro.status, "inactive owner token introspects with the unknown token status");
	eq(intro.text, unknownIntro.text, "inactive owner token introspects with the unknown token answer");
	eq(intro.json?.active, false, "inactive owner token is not active");
	eq(JSON.stringify(intro.json), JSON.stringify({ active: false }), "inactive owner token answer has only active false");
	await setActive(signed.account, true, 99303);
	intro = await introspect(activeTk.json.access_token);
	eq(intro.status, 200, "reactivated owner token introspects 200");
	eq(intro.json?.active, true, "reactivated owner token is active again");
} finally { await mf.dispose(); }

console.log(`${checks} access checks, ${failed} failed`);
if (failed) process.exit(1);
