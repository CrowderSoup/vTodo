// OAuth on D1: each flow once from start to end, and every refusal that keeps one person's or
// one app's things from another.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import { startD1, statementsOf } from "../d1.mjs";

const ORIGIN = "https://todo.crowder.cloud";
const NOW = 1793519100;
const fixture = statementsOf(fs.readFileSync(new URL("../browser/fixture.sql", import.meta.url), "utf8"));
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const challenge = (v) => crypto.createHash("sha256").update(v).digest("base64url");
const form = (fields) => new URLSearchParams(fields).toString();
const basic = (id, secret) => {
	const pair = Buffer.from(`${id}:${secret}`).toString("base64");
	return { authorization: "Basic " + pair };
};
const formHeaders = { "content-type": "application/x-www-form-urlencoded" };

const { mf, db } = await startD1({
	env: {
		SECRET_KEY: "oauth-check-secret",
		VTODO_PUBLIC_URL: ORIGIN,
		VTODO_DEVICE_FLOW_CLIENT_IDS: "vchat,other-device",
	},
	rows: fixture,
});
const one = (sql, ...args) => db.prepare(sql).bind(...args).first();
const run = (sql, ...args) => db.prepare(sql).bind(...args).run();
const call = async (method, path, { body, headers = {}, now = NOW, who = "" } = {}) => {
	const sendHeaders = {
		"x-vtodo-now": String(now),
		origin: ORIGIN,
		"sec-fetch-site": "same-origin",
		...(who ? { cookie: who } : {}),
		...headers,
	};
	const res = await mf.dispatchFetch(ORIGIN + path, {
		method,
		body,
		redirect: "manual",
		headers: sendHeaders,
	});
	const text = await res.text();
	let json = null;
	try {
		json = JSON.parse(text);
	} catch {}
	return { status: res.status, headers: res.headers, text, json };
};
const sessionFor = async (uid) => {
	const token = crypto.randomBytes(32).toString("base64url");
	await run(
		"INSERT OR REPLACE INTO django_session (session_key, session_data, expire_date) VALUES (?, ?, '2030-01-01T00:00:00Z')",
		sha(token),
		JSON.stringify({ user_id: uid }),
	);
	return `__Host-sessionid=${token}`;
};
const owner = await sessionFor(1);
const member = await sessionFor(2);

let pass = 0;
const ok = (msg) => {
	pass++;
	console.log("PASS " + msg);
};
const register = async (body) => {
	const r = await call("POST", "/o/register/", {
		body: JSON.stringify(body),
		headers: { "content-type": "application/json" },
	});
	assert.equal(r.status, 201, `register ${JSON.stringify(body)}: ${r.status} ${r.text}`);
	return r.json;
};
const tokenForm = (fields, headers = {}, now = NOW) => call("POST", "/o/token/", {
	body: form(fields),
	headers: { ...formHeaders, ...headers },
	now,
});
const authorizeCode = async (app, extras = {}) => {
	const fields = {
		response_type: "code",
		client_id: app.client_id,
		redirect_uri: app.redirect_uris[0],
		scope: "tasks",
		state: "state-1",
		code_challenge: challenge("verifier-1"),
		code_challenge_method: "S256",
		allow: "Authorize",
		...extras,
	};
	const r = await call("POST", "/o/authorize/", { body: form(fields), headers: formHeaders, who: owner });
	assert.equal(r.status, 302, `authorize: ${r.status} ${r.text.slice(0, 120)}`);
	const to = new URL(r.headers.get("location"));
	return { code: to.searchParams.get("code"), location: to, response: r };
};
const seedCode = async (appId, code, options = {}) => {
	const {
		user = 1,
		expires = "2030-01-01T00:00:00Z",
		redirect = "https://conf.example/cb",
		challengeMethod = "S256",
		challengeValue = challenge("verifier-1"),
		resource = "[]",
	} = options;
	await run(
		`INSERT INTO oauth2_provider_grant
			(code,expires,redirect_uri,scope,application_id,user_id,created,updated,
			code_challenge,code_challenge_method,nonce,claims,resource)
			VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)`,
		code,
		expires,
		redirect,
		"tasks",
		appId,
		user,
		"2026-01-01T00:00:00Z",
		"2026-01-01T00:00:00Z",
		challengeValue,
		challengeMethod,
		"",
		"{}",
		resource,
	);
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
	const pub = await register({
		client_name: "Check Public",
		redirect_uris: ["https://pub.example/cb", "https://pub.example/cb2"],
		grant_types: ["authorization_code", "refresh_token"],
		token_endpoint_auth_method: "none",
	});
	assert.equal(pub.token_endpoint_auth_method, "none");
	assert.ok(!("client_secret" in pub));

	const read = await call("GET", `/o/register/${pub.client_id}/`, {
		headers: { authorization: `Bearer ${pub.registration_access_token}` },
	});
	assert.equal(read.status, 200);
	assert.equal(read.json.client_name, "Check Public");

	const updateBody = {
		client_name: "Check Public 2",
		redirect_uris: ["https://pub.example/cb", "https://pub.example/cb2"],
		token_endpoint_auth_method: "none",
	};
	const updated = await call("PUT", `/o/register/${pub.client_id}/`, {
		body: JSON.stringify(updateBody),
		headers: {
			authorization: `Bearer ${pub.registration_access_token}`,
			"content-type": "application/json",
		},
	});
	assert.equal(updated.status, 200);
	assert.notEqual(updated.json.registration_access_token, pub.registration_access_token);
	pub.registration_access_token = updated.json.registration_access_token;

	const oldRead = await call("GET", `/o/register/${pub.client_id}/`, {
		headers: { authorization: `Bearer ${read.json.registration_access_token}` },
	});
	assert.equal(oldRead.status, 401);
	ok("registration registers, reads, updates and rotates its token");

	// A confidential app's authorization code, refresh, introspection and revocation.
	const conf = await register({
		client_name: "Check Confidential",
		redirect_uris: ["https://conf.example/cb"],
		grant_types: ["authorization_code", "refresh_token"],
		token_endpoint_auth_method: "client_secret_basic",
	});
	assert.ok(conf.client_secret);
	const confId = (await one(
		"SELECT id FROM oauth2_provider_application WHERE client_id = ?",
		conf.client_id,
	)).id;
	const pubId = (await one(
		"SELECT id FROM oauth2_provider_application WHERE client_id = ?",
		pub.client_id,
	)).id;
	const confAuth = basic(conf.client_id, conf.client_secret);

	const auth = await authorizeCode(conf);
	assert.equal(auth.code.length, 64);
	assert.equal(auth.location.searchParams.get("state"), "state-1");
	assert.equal(auth.location.searchParams.get("iss"), `${ORIGIN}/o`);

	const codeFields = {
		grant_type: "authorization_code",
		code: auth.code,
		redirect_uri: "https://conf.example/cb",
		code_verifier: "verifier-1",
	};
	const issued = await tokenForm(codeFields, confAuth);
	assert.equal(issued.status, 200, issued.text);
	assert.equal(issued.json.token_type, "Bearer");
	assert.equal(issued.json.scope, "tasks");
	assert.equal(issued.json.expires_in, 3600);

	// A code works once.
	const replay = await tokenForm(codeFields, confAuth);
	assert.equal(replay.status, 400);
	assert.equal(replay.json.error, "invalid_grant");

	// Refresh after the short grace window replaces the access token and keeps the refresh token.
	const refreshed = await tokenForm(
		{ grant_type: "refresh_token", refresh_token: issued.json.refresh_token },
		confAuth,
		NOW + 200,
	);
	assert.equal(refreshed.status, 200, refreshed.text);
	assert.notEqual(refreshed.json.access_token, issued.json.access_token);
	assert.equal(refreshed.json.refresh_token, issued.json.refresh_token);

	const introspected = await call(
		"GET",
		`/o/introspect/?token=${refreshed.json.access_token}&client_id=${conf.client_id}`,
		{ headers: confAuth, now: NOW + 200 },
	);
	assert.equal(introspected.status, 200);
	assert.equal(introspected.json.active, true);
	assert.equal(introspected.json.scope, "tasks");
	assert.equal(introspected.json.username, "owner");

	const revoked = await call("POST", "/o/revoke_token/", {
		body: form({ token: refreshed.json.access_token }),
		headers: { ...formHeaders, ...confAuth },
		now: NOW + 200,
	});
	assert.equal(revoked.status, 200);
	const afterRevoke = await call(
		"GET",
		`/o/introspect/?token=${refreshed.json.access_token}&client_id=${conf.client_id}`,
		{ headers: confAuth, now: NOW + 200 },
	);
	assert.equal(afterRevoke.json.active, false);
	ok("authorization code, refresh, introspection and revocation work for one client");

	// Two exchanges of one authorization code at the same moment give one token pair.
	const raceAuth = await authorizeCode(conf, { state: "race" });
	const raceFields = {
		grant_type: "authorization_code",
		code: raceAuth.code,
		redirect_uri: "https://conf.example/cb",
		code_verifier: "verifier-1",
	};
	const beforeRaceAccess = (await one("SELECT COUNT(*) AS n FROM oauth2_provider_accesstoken")).n;
	const beforeRaceRefresh = (await one("SELECT COUNT(*) AS n FROM oauth2_provider_refreshtoken")).n;
	const raceAnswers = await Promise.all([
		tokenForm(raceFields, confAuth),
		tokenForm(raceFields, confAuth),
	]);
	assert.deepEqual(raceAnswers.map((r) => r.status).sort(), [200, 400]);
	assert.equal(raceAnswers.filter((r) => r.json?.access_token).length, 1);
	assert.equal((await one("SELECT COUNT(*) AS n FROM oauth2_provider_accesstoken")).n, beforeRaceAccess + 1);
	assert.equal((await one("SELECT COUNT(*) AS n FROM oauth2_provider_refreshtoken")).n, beforeRaceRefresh + 1);
	assert.equal(await one("SELECT id FROM oauth2_provider_grant WHERE code = ?", raceAuth.code), null);

	// A code removed while the exchange reads it writes nothing.
	await seedCode(confId, "meanwhile-code");
	const beforeMeanwhile = (await one("SELECT COUNT(*) AS n FROM oauth2_provider_accesstoken")).n;
	const meanwhile = await tokenForm(
		{
			grant_type: "authorization_code",
			code: "meanwhile-code",
			redirect_uri: "https://conf.example/cb",
			code_verifier: "verifier-1",
		},
		{ ...confAuth, "x-meanwhile": "DELETE FROM oauth2_provider_grant WHERE code = 'meanwhile-code'" },
	);
	assert.equal(meanwhile.status, 400);
	assert.equal(meanwhile.json.error, "invalid_grant");
	assert.equal((await one("SELECT COUNT(*) AS n FROM oauth2_provider_accesstoken")).n, beforeMeanwhile);
	ok("one authorization code spent at the same moment gives one pair, and one changed meanwhile gives none");

	// Refusing doesn't lead to an address that isn't the app's.
	const denyTo = (redirect_uri) => call("POST", "/o/authorize/", {
		body: form({
			response_type: "code",
			client_id: conf.client_id,
			redirect_uri,
			scope: "tasks",
			state: "no",
			code_challenge: challenge("verifier-1"),
			code_challenge_method: "S256",
		}),
		headers: formHeaders,
		who: owner,
	});
	assert.match((await denyTo("https://conf.example/cb")).headers.get("location"), /^https:\/\/conf\.example\/cb\?error=access_denied/);
	const denyElsewhere = await denyTo("https://evil.example/cb");
	assert.equal(denyElsewhere.status, 400);
	assert.equal(denyElsewhere.headers.get("location"), null);
	ok("refusing an app only goes back to its own address");

	// A refresh token that got a new access token while it was being revoked takes that one with it.
	const token = "INSERT INTO oauth2_provider_accesstoken (id,token,expires,scope,application_id,user_id,created,updated,token_checksum,resource) VALUES";
	const appId = (await one("SELECT id FROM oauth2_provider_application WHERE client_id = ?", conf.client_id)).id;
	await run(`${token} (9601,'revoke-old','2030-01-01T00:00:00Z','tasks',${appId},1,'2026-01-01T00:00:00Z','2026-01-01T00:00:00Z','revoke-old','[]')`);
	await run(
		`INSERT INTO oauth2_provider_refreshtoken (id,token,access_token_id,application_id,user_id,created,updated,revoked,token_family,token_checksum,resource)
			VALUES (9601,'revoke-rt',9601,${appId},1,'2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,'fam-revoke',?,'[]')`,
		sha("revoke-rt"),
	);
	await run(`${token} (9602,'revoke-new','2030-01-01T00:00:00Z','tasks',${appId},1,'2026-01-01T00:00:00Z','2026-01-01T00:00:00Z','revoke-new','[]')`);
	const endedToken = await call("POST", "/o/revoke_token/", {
		body: form({ token: "revoke-rt" }),
		headers: {
			...formHeaders,
			...confAuth,
			"x-meanwhile": "UPDATE oauth2_provider_refreshtoken SET access_token_id = 9602 WHERE id = 9601",
		},
	});
	assert.equal(endedToken.status, 200);
	assert.equal((await one("SELECT COUNT(*) AS n FROM oauth2_provider_accesstoken WHERE id = 9602")).n, 0);
	assert.notEqual((await one("SELECT revoked FROM oauth2_provider_refreshtoken WHERE id = 9601")).revoked, null);
	ok("revoking also ends an access token made meanwhile");

	// Refusals. Each protects an app or a person from another.
	const wrongRedirect = await call("POST", "/o/authorize/", {
		body: form({
			response_type: "code",
			client_id: conf.client_id,
			redirect_uri: "https://evil.example/cb",
			scope: "tasks",
			state: "bad",
			code_challenge: challenge("v"),
			code_challenge_method: "S256",
			allow: "Authorize",
		}),
		headers: formHeaders,
		who: owner,
	});
	assert.equal(wrongRedirect.status, 400);
	assert.ok(wrongRedirect.text.includes("Mismatching redirect URI."));

	await seedCode(confId, "wrong-redir-code");
	const wrongRedirToken = await tokenForm(
		{
			grant_type: "authorization_code",
			code: "wrong-redir-code",
			redirect_uri: "https://other.example/cb",
			code_verifier: "verifier-1",
		},
		confAuth,
	);
	assert.equal(wrongRedirToken.status, 400);
	assert.equal(wrongRedirToken.json.error, "invalid_request");
	assert.equal(wrongRedirToken.json.error_description, "Mismatching redirect URI.");

	const noPkce = await call("POST", "/o/authorize/", {
		body: form({
			response_type: "code",
			client_id: conf.client_id,
			redirect_uri: "https://conf.example/cb",
			scope: "tasks",
			state: "bad-pkce",
			allow: "Authorize",
		}),
		headers: formHeaders,
		who: owner,
	});
	assert.equal(noPkce.status, 302);
	const noPkceLoc = new URL(noPkce.headers.get("location"));
	assert.equal(noPkceLoc.searchParams.get("error"), "invalid_request");
	assert.equal(noPkceLoc.searchParams.get("error_description"), "Code challenge required.");

	await seedCode(confId, "wrong-pkce-code");
	const wrongPkce = await tokenForm(
		{
			grant_type: "authorization_code",
			code: "wrong-pkce-code",
			redirect_uri: "https://conf.example/cb",
			code_verifier: "wrong",
		},
		confAuth,
	);
	assert.equal(wrongPkce.status, 400);
	assert.equal(wrongPkce.json.error, "invalid_grant");

	const missingPkce = await tokenForm(
		{
			grant_type: "authorization_code",
			code: "wrong-pkce-code",
			redirect_uri: "https://conf.example/cb",
		},
		confAuth,
	);
	assert.equal(missingPkce.status, 400);
	assert.equal(missingPkce.json.error, "invalid_request");
	assert.equal(missingPkce.json.error_description, "Code verifier required.");

	const plain = await call("POST", "/o/authorize/", {
		body: form({
			response_type: "code",
			client_id: conf.client_id,
			redirect_uri: "https://conf.example/cb",
			scope: "tasks",
			state: "plain",
			code_challenge: "plain",
			code_challenge_method: "plain",
			allow: "Authorize",
		}),
		headers: formHeaders,
		who: owner,
	});
	assert.equal(plain.status, 302);
	const plainLoc = new URL(plain.headers.get("location"));
	assert.equal(plainLoc.searchParams.get("error"), "invalid_request");
	assert.ok(plainLoc.searchParams.get("error_description").includes('"plain"'));

	await seedCode(confId, "expired-code", { expires: "2020-01-01T00:00:00Z" });
	const expired = await tokenForm(
		{
			grant_type: "authorization_code",
			code: "expired-code",
			redirect_uri: "https://conf.example/cb",
			code_verifier: "verifier-1",
		},
		confAuth,
	);
	assert.equal(expired.status, 400);
	assert.equal(expired.json.error, "invalid_grant");

	await seedCode(confId, "other-client-code");
	const otherCode = await tokenForm({
		grant_type: "authorization_code",
		code: "other-client-code",
		redirect_uri: "https://conf.example/cb",
		code_verifier: "verifier-1",
		client_id: pub.client_id,
	});
	assert.equal(otherCode.status, 400);
	assert.equal(otherCode.json.error, "invalid_grant");

	await run(
		`INSERT INTO oauth2_provider_accesstoken
			(token,expires,scope,application_id,user_id,created,updated,token_checksum,resource)
			VALUES ('other-rt-at','2030-01-01T00:00:00Z','tasks',?,1,
			'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',?,'[]')`,
		pubId,
		sha("other-rt-at"),
	);
	await run(
		`INSERT INTO oauth2_provider_refreshtoken
			(token,access_token_id,application_id,user_id,created,updated,token_family,token_checksum,resource)
			VALUES ('other-rt',(SELECT id FROM oauth2_provider_accesstoken WHERE token='other-rt-at'),
			?,1,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z','fam-other-rt',?,'[]')`,
		pubId,
		sha("other-rt"),
	);
	const otherRefresh = await tokenForm(
		{ grant_type: "refresh_token", refresh_token: "other-rt" },
		confAuth,
	);
	assert.equal(otherRefresh.status, 400);
	assert.equal(otherRefresh.json.error, "invalid_grant");

	// Wrong secret: the code survives the refusal and still works with the right secret.
	const secretAuth = await authorizeCode(conf, { state: "secret" });
	const wrongSecret = await tokenForm({
		grant_type: "authorization_code",
		code: secretAuth.code,
		redirect_uri: "https://conf.example/cb",
		code_verifier: "verifier-1",
		client_id: conf.client_id,
		client_secret: "wrong",
	});
	assert.equal(wrongSecret.status, 401);
	assert.equal(wrongSecret.json.error, "invalid_client");
	const secretOk = await tokenForm(
		{
			grant_type: "authorization_code",
			code: secretAuth.code,
			redirect_uri: "https://conf.example/cb",
			code_verifier: "verifier-1",
		},
		confAuth,
	);
	assert.equal(secretOk.status, 200);

	// A switched-off person's code, refresh token and access token all do nothing.
	await run("UPDATE users_user SET is_active = 0 WHERE id = 4");
	await seedCode(confId, "off-code", { user: 4 });
	const offCode = await tokenForm(
		{
			grant_type: "authorization_code",
			code: "off-code",
			redirect_uri: "https://conf.example/cb",
			code_verifier: "verifier-1",
		},
		confAuth,
	);
	assert.equal(offCode.status, 400);
	assert.equal(offCode.json.error, "invalid_grant");

	await run(
		`INSERT INTO oauth2_provider_accesstoken
			(token,expires,scope,application_id,user_id,created,updated,token_checksum,resource)
			VALUES ('off-at','2030-01-01T00:00:00Z','tasks',?,4,
			'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',?,'[]')`,
		confId,
		sha("off-at"),
	);
	await run(
		`INSERT INTO oauth2_provider_refreshtoken
			(token,access_token_id,application_id,user_id,created,updated,token_family,token_checksum,resource)
			VALUES ('off-rt',(SELECT id FROM oauth2_provider_accesstoken WHERE token='off-at'),
			?,4,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z','fam-off',?,'[]')`,
		confId,
		sha("off-rt"),
	);
	const offRefresh = await tokenForm(
		{ grant_type: "refresh_token", refresh_token: "off-rt" },
		confAuth,
	);
	assert.equal(offRefresh.json.error, "invalid_grant");
	const offIntrospect = await call(
		"GET",
		`/o/introspect/?token=off-at&client_id=${conf.client_id}`,
		{ headers: confAuth },
	);
	assert.equal(offIntrospect.json.active, false);

	const badScope = await call("POST", "/o/authorize/", {
		body: form({
			response_type: "code",
			client_id: conf.client_id,
			redirect_uri: "https://conf.example/cb",
			scope: "admin",
			state: "scope",
			code_challenge: challenge("v"),
			code_challenge_method: "S256",
			allow: "Authorize",
		}),
		headers: formHeaders,
		who: owner,
	});
	assert.equal(badScope.status, 302);
	assert.equal(new URL(badScope.headers.get("location")).searchParams.get("error"), "invalid_scope");
	const badDeviceScope = await call("POST", "/o/device-authorization/", {
		body: form({ client_id: "vchat", scope: "admin" }),
		headers: formHeaders,
	});
	assert.equal(badDeviceScope.json.error, "invalid_scope");

	// A resource beyond the grant is refused on both code and refresh.
	const resAuth = await authorizeCode(conf, {
		state: "resource",
		resource: "https://api.example.test/v1",
	});
	const resCode = await tokenForm(
		{
			grant_type: "authorization_code",
			code: resAuth.code,
			redirect_uri: "https://conf.example/cb",
			code_verifier: "verifier-1",
			resource: "https://other.example.test/v1",
		},
		confAuth,
	);
	assert.equal(resCode.status, 400);
	assert.equal(resCode.json.error, "invalid_target");
	assert.ok(resCode.json.error_description.includes("cannot escalate"));
	const resOk = await tokenForm(
		{
			grant_type: "authorization_code",
			code: resAuth.code,
			redirect_uri: "https://conf.example/cb",
			code_verifier: "verifier-1",
			resource: "https://api.example.test/v1",
		},
		confAuth,
	);
	assert.equal(resOk.status, 200);
	const resRefresh = await tokenForm(
		{
			grant_type: "refresh_token",
			refresh_token: resOk.json.refresh_token,
			resource: "https://other.example.test/v1",
		},
		confAuth,
		NOW + 200,
	);
	assert.equal(resRefresh.status, 400);
	assert.equal(resRefresh.json.error, "invalid_target");
	assert.ok(resRefresh.json.error_description.includes("Token refresh cannot request resources beyond"));

	// Revoking someone else's token is 404 and leaves it there.
	assert.equal((await call("POST", "/o/authorized_tokens/760/delete/", { who: member })).status, 404);
	assert.ok(await one("SELECT id FROM oauth2_provider_accesstoken WHERE id = 760"));
	assert.equal((await call("POST", "/o/authorized_tokens/762/delete/", { who: member })).status, 302);
	assert.equal(await one("SELECT id FROM oauth2_provider_accesstoken WHERE id = 762"), null);

	// Another client's registration token cannot read or update this one.
	const crossReg = await call("GET", `/o/register/${pub.client_id}/`, {
		headers: { authorization: `Bearer ${conf.registration_access_token}` },
	});
	assert.equal(crossReg.status, 401);
	assert.equal(crossReg.json.error, "invalid_token");
	ok("wrong redirect, PKCE, plain, expiry, clients, secret, switched-off, scope, resource, other owner and other registration are refused");

	// Device sign-in: pending/slow, approve, token exchange, rotation race, deny and expiry.
	const devAuth = (extra = {}) => call("POST", "/o/device-authorization/", {
		body: form({ client_id: "vchat", scope: "tasks" }),
		headers: formHeaders,
		...extra,
	});
	const dev1 = (await devAuth()).json;
	const poll1 = await tokenForm({
		grant_type: "urn:ietf:params:oauth:grant-type:device_code",
		device_code: dev1.device_code,
		client_id: "vchat",
	});
	assert.equal(poll1.status, 400);
	assert.equal(poll1.json.error, "authorization_pending");
	const poll2 = await tokenForm({
		grant_type: "urn:ietf:params:oauth:grant-type:device_code",
		device_code: dev1.device_code,
		client_id: "vchat",
	});
	assert.equal(poll2.status, 400);
	assert.equal(poll2.json.error, "slow_down");

	const dev2 = (await devAuth()).json;
	const checkPage = await call("GET", `/o/device/?user_code=${encodeURIComponent(dev2.user_code)}`, {
		who: owner,
	});
	assert.equal(checkPage.status, 200);
	const approve = await call("POST", "/o/device/", {
		body: form({ user_code: dev2.user_code, action: "approve" }),
		headers: formHeaders,
		who: owner,
	});
	assert.equal(approve.status, 200);
	const devTokens = await tokenForm({
		grant_type: "urn:ietf:params:oauth:grant-type:device_code",
		device_code: dev2.device_code,
		client_id: "vchat",
	});
	assert.equal(devTokens.status, 200, devTokens.text);
	assert.ok(devTokens.json.refresh_token);

	// Two refreshes of one device refresh token at the same moment rotate once, both get the pair.
	const beforeRotAccess = (await one("SELECT COUNT(*) AS n FROM oauth2_provider_accesstoken")).n;
	const beforeRotRefresh = (await one("SELECT COUNT(*) AS n FROM oauth2_provider_refreshtoken")).n;
	const rotateFields = {
		grant_type: "refresh_token",
		client_id: "vchat",
		refresh_token: devTokens.json.refresh_token,
	};
	const rotations = await Promise.all([
		tokenForm(rotateFields, {}, NOW + 10),
		tokenForm(rotateFields, {}, NOW + 10),
	]);
	assert.deepEqual(rotations.map((r) => r.status), [200, 200]);
	const devRotated = rotations[0];
	assert.equal(devRotated.json.access_token, rotations[1].json.access_token);
	assert.equal(devRotated.json.refresh_token, rotations[1].json.refresh_token);
	assert.notEqual(devRotated.json.access_token, devTokens.json.access_token);
	assert.notEqual(devRotated.json.refresh_token, devTokens.json.refresh_token);
	assert.equal((await one("SELECT COUNT(*) AS n FROM oauth2_provider_accesstoken")).n, beforeRotAccess);
	assert.equal((await one("SELECT COUNT(*) AS n FROM oauth2_provider_refreshtoken")).n, beforeRotRefresh + 1);

	// A device refresh token changed while it is exchanged writes no new pair.
	const vchat = await one("SELECT id FROM oauth2_provider_application WHERE client_id = 'vchat'");
	await run(
		`INSERT INTO oauth2_provider_accesstoken
			(id,token,expires,scope,application_id,user_id,created,updated,
			source_refresh_token_id,id_token_id,token_checksum,resource)
			VALUES (9401,'race-device-at','2030-01-01T00:00:00Z','tasks',?,1,
			'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',NULL,NULL,?,'[]')`,
		vchat.id,
		sha("race-device-at"),
	);
	await run(
		`INSERT INTO oauth2_provider_refreshtoken
			(id,token,access_token_id,application_id,user_id,created,updated,revoked,
			token_family,token_checksum,resource)
			VALUES (9402,'race-device-rt',9401,?,1,'2025-01-01T00:00:00Z',
			'2025-01-01T00:00:00Z',NULL,'fam-race-device',?,'[]')`,
		vchat.id,
		sha("race-device-rt"),
	);
	const beforeChangedAccess = (await one("SELECT COUNT(*) AS n FROM oauth2_provider_accesstoken")).n;
	const beforeChangedRefresh = (await one("SELECT COUNT(*) AS n FROM oauth2_provider_refreshtoken")).n;
	const changedRefresh = await tokenForm(
		{ grant_type: "refresh_token", client_id: "vchat", refresh_token: "race-device-rt" },
		{ "x-meanwhile": "UPDATE oauth2_provider_refreshtoken SET revoked = '2029-01-01T00:00:00Z', access_token_id = NULL WHERE id = 9402" },
		NOW + 10,
	);
	assert.equal(changedRefresh.status, 400);
	assert.equal(changedRefresh.json.error, "invalid_grant");
	assert.equal(
		(await one("SELECT COUNT(*) AS n FROM oauth2_provider_accesstoken")).n,
		beforeChangedAccess,
	);
	assert.equal(
		(await one("SELECT COUNT(*) AS n FROM oauth2_provider_refreshtoken")).n,
		beforeChangedRefresh,
	);
	const changedRow = await one("SELECT revoked FROM oauth2_provider_refreshtoken WHERE id = 9402");
	assert.equal(changedRow.revoked, "2029-01-01T00:00:00Z");

	const devGrace = await tokenForm(rotateFields, {}, NOW + 20);
	assert.equal(devGrace.status, 200);
	assert.equal(devGrace.json.access_token, devRotated.json.access_token);
	assert.equal(devGrace.json.refresh_token, devRotated.json.refresh_token);
	const oldAfterGrace = await tokenForm(rotateFields, {}, NOW + 200);
	assert.equal(oldAfterGrace.json.error, "invalid_grant");
	const rotatedAgain = await tokenForm(
		{ grant_type: "refresh_token", client_id: "vchat", refresh_token: devRotated.json.refresh_token },
		{},
		NOW + 10,
	);
	assert.equal(rotatedAgain.json.error, "invalid_grant");

	const dev3 = (await devAuth()).json;
	const deny = await call("POST", "/o/device/", {
		body: form({ user_code: dev3.user_code, action: "deny" }),
		headers: formHeaders,
		who: owner,
	});
	assert.equal(deny.status, 200);
	const denied = await tokenForm({
		grant_type: "urn:ietf:params:oauth:grant-type:device_code",
		device_code: dev3.device_code,
		client_id: "vchat",
	});
	assert.equal(denied.json.error, "access_denied");

	await run(
		`INSERT INTO oauth2_provider_devicegrant
			(device_code,user_code,interval,expires,status,client_id,last_checked,user_id,scope)
			VALUES ('expired-device','EXPD-EXPD',5,'2020-01-01T00:00:00Z','authorized',
			'vchat','2026-01-01T00:00:00Z',1,'tasks')`,
	);
	const expiredDevice = await tokenForm({
		grant_type: "urn:ietf:params:oauth:grant-type:device_code",
		device_code: "expired-device",
		client_id: "vchat",
	});
	assert.equal(expiredDevice.json.error, "expired_token");
	ok("device sign-in polls, approves, exchanges, rotates once, denies and expires");

	// A form from another site cannot authorize, approve a device or revoke a token.
	const crossSite = [
		["/o/authorize/", owner],
		["/o/device/", owner],
		["/o/authorized_tokens/", owner],
		["/o/authorized_tokens/760/delete/", member],
	];
	for (const [path, who] of crossSite) {
		const refused = await call("POST", path, {
			body: "x=1",
			headers: { ...formHeaders, origin: "https://evil.example", "sec-fetch-site": "cross-site" },
			who,
		});
		assert.equal(refused.status, 403, `${path} from another site answered ${refused.status}`);
	}
	ok("OAuth page forms from another site are refused");
} finally {
	await mf.dispose();
}
console.log(`PASS ${pass} OAuth checks`);
