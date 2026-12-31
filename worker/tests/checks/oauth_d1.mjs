// OAuth on D1: each flow once from start to end, and every refusal that keeps one person's or
// one app's things from another.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import { startD1, statementsOf } from "../d1.mjs";

const ORIGIN = "https://todo.crowder.cloud", NOW = 1793519100;
const fixture = statementsOf(fs.readFileSync(new URL("../browser/fixture.sql", import.meta.url), "utf8"));
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const challenge = (v) => crypto.createHash("sha256").update(v).digest("base64url");
const form = (fields) => new URLSearchParams(fields).toString();
const basic = (id, secret) => ({ authorization: "Basic " + Buffer.from(`${id}:${secret}`).toString("base64") });
const formHeaders = { "content-type": "application/x-www-form-urlencoded" };

const { mf, db } = await startD1({
	env: { SECRET_KEY: "oauth-check-secret", VTODO_PUBLIC_URL: ORIGIN, VTODO_DEVICE_FLOW_CLIENT_IDS: "vchat,other-device" },
	rows: fixture,
});
const one = (sql, ...args) => db.prepare(sql).bind(...args).first();
const run = (sql, ...args) => db.prepare(sql).bind(...args).run();
const call = async (method, path, { body, headers = {}, now = NOW, who = "" } = {}) => {
	const res = await mf.dispatchFetch(ORIGIN + path, {
		method, body, redirect: "manual",
		headers: { "x-vtodo-now": String(now), origin: ORIGIN, "sec-fetch-site": "same-origin", ...(who ? { cookie: who } : {}), ...headers },
	});
	const text = await res.text();
	let json = null; try { json = JSON.parse(text); } catch {}
	return { status: res.status, headers: res.headers, text, json };
};
const sessionFor = async (uid) => {
	const token = crypto.randomBytes(32).toString("base64url");
	await run("INSERT OR REPLACE INTO django_session (session_key, session_data, expire_date) VALUES (?, ?, '2030-01-01T00:00:00Z')", sha(token), JSON.stringify({ user_id: uid }));
	return `__Host-sessionid=${token}`;
};
const owner = await sessionFor(1), member = await sessionFor(2);

let pass = 0;
const ok = (msg) => { pass++; console.log("PASS " + msg); };
const register = async (body) => {
	const r = await call("POST", "/o/register/", { body: JSON.stringify(body), headers: { "content-type": "application/json" } });
	assert.equal(r.status, 201, `register ${JSON.stringify(body)}: ${r.status} ${r.text}`);
	return r.json;
};
const tokenForm = (fields, headers = {}, now = NOW) => call("POST", "/o/token/", { body: form(fields), headers: { ...formHeaders, ...headers }, now });
const authorizeCode = async (app, extras = {}) => {
	const fields = {
		response_type: "code", client_id: app.client_id, redirect_uri: app.redirect_uris[0], scope: "tasks",
		state: "state-1", code_challenge: challenge("verifier-1"), code_challenge_method: "S256", allow: "Authorize", ...extras,
	};
	const r = await call("POST", "/o/authorize/", { body: form(fields), headers: formHeaders, who: owner });
	assert.equal(r.status, 302, `authorize: ${r.status} ${r.text.slice(0, 120)}`);
	const to = new URL(r.headers.get("location"));
	return { code: to.searchParams.get("code"), location: to, response: r };
};
const seedCode = async (appId, code, { user = 1, expires = "2030-01-01T00:00:00Z", redirect = "https://conf.example/cb", challengeMethod = "S256", challengeValue = challenge("verifier-1"), resource = "[]" } = {}) => {
	await run(`INSERT INTO oauth2_provider_grant (code,expires,redirect_uri,scope,application_id,user_id,created,updated,code_challenge,code_challenge_method,nonce,claims,resource)
		VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)`, code, expires, redirect, "tasks", appId, user, "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z", challengeValue, challengeMethod, "", "{}", resource);
};

try {
	// Discovery metadata and the open 404 addresses.
	const meta = await call("GET", "/.well-known/oauth-authorization-server");
	assert.equal(meta.status, 200);
	assert.equal(meta.json.issuer, `${ORIGIN}/o`);
	assert.ok(meta.json.token_endpoint.endsWith("/o/token/"));
	assert.equal((await call("GET", "/o/.well-known/jwks.json")).status, 404);
	ok("OAuth discovery metadata and the open addresses answer");

	// Dynamic registration, reading it, updating it and rotating its token.
	const pub = await register({ client_name: "Check Public", redirect_uris: ["https://pub.example/cb", "https://pub.example/cb2"], grant_types: ["authorization_code", "refresh_token"], token_endpoint_auth_method: "none" });
	assert.equal(pub.token_endpoint_auth_method, "none");
	assert.ok(!("client_secret" in pub));
	const read = await call("GET", `/o/register/${pub.client_id}/`, { headers: { authorization: `Bearer ${pub.registration_access_token}` } });
	assert.equal(read.status, 200);
	assert.equal(read.json.client_name, "Check Public");
	const updated = await call("PUT", `/o/register/${pub.client_id}/`, { body: JSON.stringify({ client_name: "Check Public 2", redirect_uris: ["https://pub.example/cb", "https://pub.example/cb2"], token_endpoint_auth_method: "none" }), headers: { authorization: `Bearer ${pub.registration_access_token}`, "content-type": "application/json" } });
	assert.equal(updated.status, 200);
	assert.notEqual(updated.json.registration_access_token, pub.registration_access_token);
	pub.registration_access_token = updated.json.registration_access_token;
	assert.equal((await call("GET", `/o/register/${pub.client_id}/`, { headers: { authorization: `Bearer ${read.json.registration_access_token}` } })).status, 401);
	ok("registration registers, reads, updates and rotates its token");

	// A confidential app's authorization code, refresh, introspection and revocation.
	const conf = await register({ client_name: "Check Confidential", redirect_uris: ["https://conf.example/cb"], grant_types: ["authorization_code", "refresh_token"], token_endpoint_auth_method: "client_secret_basic" });
	assert.ok(conf.client_secret);
	const confId = (await one("SELECT id FROM oauth2_provider_application WHERE client_id = ?", conf.client_id)).id;
	const pubId = (await one("SELECT id FROM oauth2_provider_application WHERE client_id = ?", pub.client_id)).id;
	const auth = await authorizeCode(conf);
	assert.equal(auth.code.length, 64);
	assert.equal(auth.location.searchParams.get("state"), "state-1");
	assert.equal(auth.location.searchParams.get("iss"), `${ORIGIN}/o`);
	const codeFields = { grant_type: "authorization_code", code: auth.code, redirect_uri: "https://conf.example/cb", code_verifier: "verifier-1" };
	const issued = await tokenForm(codeFields, basic(conf.client_id, conf.client_secret));
	assert.equal(issued.status, 200, issued.text);
	assert.equal(issued.json.token_type, "Bearer");
	assert.equal(issued.json.scope, "tasks");
	assert.equal(issued.json.expires_in, 3600);
	// A code works once.
	const replay = await tokenForm(codeFields, basic(conf.client_id, conf.client_secret));
	assert.equal(replay.status, 400);
	assert.equal(replay.json.error, "invalid_grant");
	// Refresh after the short grace window replaces the access token and keeps the refresh token.
	const refreshed = await tokenForm({ grant_type: "refresh_token", refresh_token: issued.json.refresh_token }, basic(conf.client_id, conf.client_secret), NOW + 200);
	assert.equal(refreshed.status, 200, refreshed.text);
	assert.notEqual(refreshed.json.access_token, issued.json.access_token);
	assert.equal(refreshed.json.refresh_token, issued.json.refresh_token);
	const introspected = await call("GET", `/o/introspect/?token=${refreshed.json.access_token}&client_id=${conf.client_id}`, { headers: basic(conf.client_id, conf.client_secret), now: NOW + 200 });
	assert.equal(introspected.status, 200);
	assert.equal(introspected.json.active, true);
	assert.equal(introspected.json.scope, "tasks");
	assert.equal(introspected.json.username, "owner");
	const revoked = await call("POST", "/o/revoke_token/", { body: form({ token: refreshed.json.access_token }), headers: { ...formHeaders, ...basic(conf.client_id, conf.client_secret) }, now: NOW + 200 });
	assert.equal(revoked.status, 200);
	assert.equal((await call("GET", `/o/introspect/?token=${refreshed.json.access_token}&client_id=${conf.client_id}`, { headers: basic(conf.client_id, conf.client_secret), now: NOW + 200 })).json.active, false);
	ok("authorization code, refresh, introspection and revocation work for one client");

	// Refusals. Each protects an app or a person from another.
	const wrongRedirect = await call("POST", "/o/authorize/", { body: form({ response_type: "code", client_id: conf.client_id, redirect_uri: "https://evil.example/cb", scope: "tasks", state: "bad", code_challenge: challenge("v"), code_challenge_method: "S256", allow: "Authorize" }), headers: formHeaders, who: owner });
	assert.equal(wrongRedirect.status, 400);
	assert.ok(wrongRedirect.text.includes("Mismatching redirect URI."));
	await seedCode(confId, "wrong-redir-code");
	const wrongRedirToken = await tokenForm({ grant_type: "authorization_code", code: "wrong-redir-code", redirect_uri: "https://other.example/cb", code_verifier: "verifier-1" }, basic(conf.client_id, conf.client_secret));
	assert.equal(wrongRedirToken.status, 400);
	assert.equal(wrongRedirToken.json.error, "invalid_request");
	assert.equal(wrongRedirToken.json.error_description, "Mismatching redirect URI.");
	const noPkce = await call("POST", "/o/authorize/", { body: form({ response_type: "code", client_id: conf.client_id, redirect_uri: "https://conf.example/cb", scope: "tasks", state: "bad-pkce", allow: "Authorize" }), headers: formHeaders, who: owner });
	assert.equal(noPkce.status, 302);
	const noPkceLoc = new URL(noPkce.headers.get("location"));
	assert.equal(noPkceLoc.searchParams.get("error"), "invalid_request");
	assert.equal(noPkceLoc.searchParams.get("error_description"), "Code challenge required.");
	await seedCode(confId, "wrong-pkce-code");
	const wrongPkce = await tokenForm({ grant_type: "authorization_code", code: "wrong-pkce-code", redirect_uri: "https://conf.example/cb", code_verifier: "wrong" }, basic(conf.client_id, conf.client_secret));
	assert.equal(wrongPkce.status, 400);
	assert.equal(wrongPkce.json.error, "invalid_grant");
	const missingPkce = await tokenForm({ grant_type: "authorization_code", code: "wrong-pkce-code", redirect_uri: "https://conf.example/cb" }, basic(conf.client_id, conf.client_secret));
	assert.equal(missingPkce.status, 400);
	assert.equal(missingPkce.json.error, "invalid_request");
	assert.equal(missingPkce.json.error_description, "Code verifier required.");
	const plain = await call("POST", "/o/authorize/", { body: form({ response_type: "code", client_id: conf.client_id, redirect_uri: "https://conf.example/cb", scope: "tasks", state: "plain", code_challenge: "plain", code_challenge_method: "plain", allow: "Authorize" }), headers: formHeaders, who: owner });
	assert.equal(plain.status, 302);
	assert.equal(new URL(plain.headers.get("location")).searchParams.get("error"), "invalid_request");
	assert.ok(new URL(plain.headers.get("location")).searchParams.get("error_description").includes('"plain"'));
	await seedCode(confId, "expired-code", { expires: "2020-01-01T00:00:00Z" });
	const expired = await tokenForm({ grant_type: "authorization_code", code: "expired-code", redirect_uri: "https://conf.example/cb", code_verifier: "verifier-1" }, basic(conf.client_id, conf.client_secret));
	assert.equal(expired.status, 400);
	assert.equal(expired.json.error, "invalid_grant");
	await seedCode(confId, "other-client-code");
	const otherCode = await tokenForm({ grant_type: "authorization_code", code: "other-client-code", redirect_uri: "https://conf.example/cb", code_verifier: "verifier-1", client_id: pub.client_id }, {});
	assert.equal(otherCode.status, 400);
	assert.equal(otherCode.json.error, "invalid_grant");
	await run(`INSERT INTO oauth2_provider_accesstoken (token,expires,scope,application_id,user_id,created,updated,token_checksum,resource) VALUES ('other-rt-at','2030-01-01T00:00:00Z','tasks',?,1,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',?,'[]')`, pubId, sha("other-rt-at"));
	await run(`INSERT INTO oauth2_provider_refreshtoken (token,access_token_id,application_id,user_id,created,updated,token_family,token_checksum,resource) VALUES ('other-rt',(SELECT id FROM oauth2_provider_accesstoken WHERE token='other-rt-at'),?,1,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z','fam-other-rt',?,'[]')`, pubId, sha("other-rt"));
	const otherRefresh = await tokenForm({ grant_type: "refresh_token", refresh_token: "other-rt" }, basic(conf.client_id, conf.client_secret));
	assert.equal(otherRefresh.status, 400);
	assert.equal(otherRefresh.json.error, "invalid_grant");
	// Wrong secret: the code survives the refusal and still works with the right secret.
	const secretAuth = await authorizeCode(conf, { state: "secret" });
	const wrongSecret = await tokenForm({ grant_type: "authorization_code", code: secretAuth.code, redirect_uri: "https://conf.example/cb", code_verifier: "verifier-1", client_id: conf.client_id, client_secret: "wrong" });
	assert.equal(wrongSecret.status, 401);
	assert.equal(wrongSecret.json.error, "invalid_client");
	assert.equal((await tokenForm({ grant_type: "authorization_code", code: secretAuth.code, redirect_uri: "https://conf.example/cb", code_verifier: "verifier-1" }, basic(conf.client_id, conf.client_secret))).status, 200);
	// A switched-off person's code, refresh token and access token all do nothing.
	await run("UPDATE users_user SET is_active = 0 WHERE id = 4");
	await seedCode(confId, "off-code", { user: 4 });
	const offCode = await tokenForm({ grant_type: "authorization_code", code: "off-code", redirect_uri: "https://conf.example/cb", code_verifier: "verifier-1" }, basic(conf.client_id, conf.client_secret));
	assert.equal(offCode.status, 400);
	assert.equal(offCode.json.error, "invalid_grant");
	await run(`INSERT INTO oauth2_provider_accesstoken (token,expires,scope,application_id,user_id,created,updated,token_checksum,resource) VALUES ('off-at','2030-01-01T00:00:00Z','tasks',?,4,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',?,'[]')`, confId, sha("off-at"));
	await run(`INSERT INTO oauth2_provider_refreshtoken (token,access_token_id,application_id,user_id,created,updated,token_family,token_checksum,resource) VALUES ('off-rt',(SELECT id FROM oauth2_provider_accesstoken WHERE token='off-at'),?,4,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z','fam-off',?,'[]')`, confId, sha("off-rt"));
	assert.equal((await tokenForm({ grant_type: "refresh_token", refresh_token: "off-rt" }, basic(conf.client_id, conf.client_secret))).json.error, "invalid_grant");
	assert.equal((await call("GET", `/o/introspect/?token=off-at&client_id=${conf.client_id}`, { headers: basic(conf.client_id, conf.client_secret) })).json.active, false);
	const badScope = await call("POST", "/o/authorize/", { body: form({ response_type: "code", client_id: conf.client_id, redirect_uri: "https://conf.example/cb", scope: "admin", state: "scope", code_challenge: challenge("v"), code_challenge_method: "S256", allow: "Authorize" }), headers: formHeaders, who: owner });
	assert.equal(badScope.status, 302);
	assert.equal(new URL(badScope.headers.get("location")).searchParams.get("error"), "invalid_scope");
	assert.equal((await call("POST", "/o/device-authorization/", { body: form({ client_id: "vchat", scope: "admin" }), headers: formHeaders })).json.error, "invalid_scope");
	// A resource beyond the grant is refused on both code and refresh.
	const resAuth = await authorizeCode(conf, { state: "resource", resource: "https://api.example.test/v1" });
	const resCode = await tokenForm({ grant_type: "authorization_code", code: resAuth.code, redirect_uri: "https://conf.example/cb", code_verifier: "verifier-1", resource: "https://other.example.test/v1" }, basic(conf.client_id, conf.client_secret));
	assert.equal(resCode.status, 400);
	assert.equal(resCode.json.error, "invalid_target");
	assert.ok(resCode.json.error_description.includes("cannot escalate"));
	const resOk = await tokenForm({ grant_type: "authorization_code", code: resAuth.code, redirect_uri: "https://conf.example/cb", code_verifier: "verifier-1", resource: "https://api.example.test/v1" }, basic(conf.client_id, conf.client_secret));
	assert.equal(resOk.status, 200);
	const resRefresh = await tokenForm({ grant_type: "refresh_token", refresh_token: resOk.json.refresh_token, resource: "https://other.example.test/v1" }, basic(conf.client_id, conf.client_secret), NOW + 200);
	assert.equal(resRefresh.status, 400);
	assert.equal(resRefresh.json.error, "invalid_target");
	assert.ok(resRefresh.json.error_description.includes("Token refresh cannot request resources beyond"));
	// Revoking someone else's token is 404 and leaves it there.
	assert.equal((await call("POST", "/o/authorized_tokens/760/delete/", { who: member })).status, 404);
	assert.ok(await one("SELECT id FROM oauth2_provider_accesstoken WHERE id = 760"));
	assert.equal((await call("POST", "/o/authorized_tokens/762/delete/", { who: member })).status, 302);
	assert.equal(await one("SELECT id FROM oauth2_provider_accesstoken WHERE id = 762"), null);
	// Another client's registration token cannot read or update this one.
	const crossReg = await call("GET", `/o/register/${pub.client_id}/`, { headers: { authorization: `Bearer ${conf.registration_access_token}` } });
	assert.equal(crossReg.status, 401);
	assert.equal(crossReg.json.error, "invalid_token");
	ok("wrong redirect, PKCE, plain, expiry, clients, secret, switched-off, scope, resource, other owner and other registration are refused");

	// Device sign-in: pending/slow, approve, token exchange and refresh rotation, deny, expiry.
	const devAuth = (who = "", extra = {}) => call("POST", "/o/device-authorization/", { body: form({ client_id: "vchat", scope: "tasks" }), headers: formHeaders, ...extra });
	const dev1 = (await devAuth()).json;
	const poll1 = await tokenForm({ grant_type: "urn:ietf:params:oauth:grant-type:device_code", device_code: dev1.device_code, client_id: "vchat" });
	assert.equal(poll1.status, 400);
	assert.equal(poll1.json.error, "authorization_pending");
	const poll2 = await tokenForm({ grant_type: "urn:ietf:params:oauth:grant-type:device_code", device_code: dev1.device_code, client_id: "vchat" });
	assert.equal(poll2.status, 400);
	assert.equal(poll2.json.error, "slow_down");
	const dev2 = (await devAuth()).json;
	const checkPage = await call("GET", `/o/device/?user_code=${encodeURIComponent(dev2.user_code)}`, { who: owner });
	assert.equal(checkPage.status, 200);
	const approve = await call("POST", "/o/device/", { body: form({ user_code: dev2.user_code, action: "approve" }), headers: formHeaders, who: owner });
	assert.equal(approve.status, 200);
	const devTokens = await tokenForm({ grant_type: "urn:ietf:params:oauth:grant-type:device_code", device_code: dev2.device_code, client_id: "vchat" });
	assert.equal(devTokens.status, 200, devTokens.text);
	assert.ok(devTokens.json.refresh_token);
	const devRotated = await tokenForm({ grant_type: "refresh_token", client_id: "vchat", refresh_token: devTokens.json.refresh_token }, {}, NOW + 10);
	assert.equal(devRotated.status, 200);
	assert.notEqual(devRotated.json.refresh_token, devTokens.json.refresh_token);
	const devGrace = await tokenForm({ grant_type: "refresh_token", client_id: "vchat", refresh_token: devTokens.json.refresh_token }, {}, NOW + 20);
	assert.equal(devGrace.status, 200);
	assert.equal(devGrace.json.access_token, devRotated.json.access_token);
	assert.equal(devGrace.json.refresh_token, devRotated.json.refresh_token);
	assert.equal((await tokenForm({ grant_type: "refresh_token", client_id: "vchat", refresh_token: devTokens.json.refresh_token }, {}, NOW + 200)).json.error, "invalid_grant");
	assert.equal((await tokenForm({ grant_type: "refresh_token", client_id: "vchat", refresh_token: devRotated.json.refresh_token }, {}, NOW + 10)).json.error, "invalid_grant");
	const dev3 = (await devAuth()).json;
	assert.equal((await call("POST", "/o/device/", { body: form({ user_code: dev3.user_code, action: "deny" }), headers: formHeaders, who: owner })).status, 200);
	assert.equal((await tokenForm({ grant_type: "urn:ietf:params:oauth:grant-type:device_code", device_code: dev3.device_code, client_id: "vchat" })).json.error, "access_denied");
	await run(`INSERT INTO oauth2_provider_devicegrant (device_code,user_code,interval,expires,status,client_id,last_checked,user_id,scope) VALUES ('expired-device','EXPD-EXPD',5,'2020-01-01T00:00:00Z','authorized','vchat','2026-01-01T00:00:00Z',1,'tasks')`);
	assert.equal((await tokenForm({ grant_type: "urn:ietf:params:oauth:grant-type:device_code", device_code: "expired-device", client_id: "vchat" })).json.error, "expired_token");
	ok("device sign-in polls, approves, exchanges, rotates, denies and expires");

	// A form from another site cannot authorize, approve a device or revoke a token.
	for (const [path, who] of [["/o/authorize/", owner], ["/o/device/", owner], ["/o/authorized_tokens/", owner], ["/o/authorized_tokens/760/delete/", member]]) {
		const refused = await call("POST", path, { body: "x=1", headers: { ...formHeaders, origin: "https://evil.example", "sec-fetch-site": "cross-site" }, who });
		assert.equal(refused.status, 403, `${path} from another site answered ${refused.status}`);
	}
	ok("OAuth page forms from another site are refused");
} finally {
	await mf.dispose();
}
console.log(`PASS ${pass} OAuth checks`);
