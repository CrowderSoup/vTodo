// Sign-in and OAuth on D1 when two requests use the same one-time thing at once, or somebody
// else changes it between the read and the write. Every kind of code and rotating refresh token.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import { Response as Answer } from "miniflare";
import { startD1, statementsOf } from "../d1.mjs";
import { offline } from "../local.mjs";

const ORIGIN = "https://todo.crowder.cloud";
const NOW = 1793519100;
const fixture = statementsOf(fs.readFileSync(new URL("../browser/fixture.sql", import.meta.url), "utf8"));
const b64 = (x) => Buffer.from(x).toString("base64url");
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const b64sha = (s) => crypto.createHash("sha256").update(s).digest("base64url");
const key = crypto.generateKeyPairSync("rsa", { modulusLength: 2048 });
const other = crypto.generateKeyPairSync("rsa", { modulusLength: 2048 });
const idToken = (claims, { alg = "RS256", by = key } = {}) => {
	const body = `${b64(JSON.stringify({ alg, kid: "k1" }))}.${b64(JSON.stringify(claims))}`;
	const signed = crypto.sign("sha256", Buffer.from(body), by.privateKey).toString("base64url");
	return `${body}.${signed}`;
};
const tokenClaims = new Map();
let atSeq = 0;
let mode = "ok";
let userinfoSub = "";
let lastTokenForm = null;

// A sign-in server whose code carries the nonce, sub and email: nonce~sub~email.
const server = http.createServer(async (req, res) => {
	let body = "";
	for await (const part of req) body += part;
	const send = (value, status = 200) => {
		res.writeHead(status, { "content-type": "application/json" });
		res.end(JSON.stringify(value));
	};
	if (req.url === "/.well-known/openid-configuration") {
		return send({
			issuer,
			authorization_endpoint: `${issuer}/authorize`,
			token_endpoint: `${issuer}/token`,
			userinfo_endpoint: `${issuer}/userinfo`,
			jwks_uri: `${issuer}/jwks`,
		});
	}
	if (req.url === "/jwks") {
		return send({ keys: [{ ...key.publicKey.export({ format: "jwk" }), kid: "k1", use: "sig", alg: "RS256" }] });
	}
	if (req.url === "/token") {
		const form = Object.fromEntries(new URLSearchParams(body));
		lastTokenForm = form;
		const parts = String(form.code ?? "").split("~");
		const nonce = parts[1] ?? "";
		const sub = parts[2] ?? "d1-sub";
		const email = parts[3] ?? `${sub}@example.test`;
		let claims = {
			iss: issuer,
			aud: "vtodo",
			exp: NOW + 300,
			iat: NOW,
			nonce,
			sub,
			email,
			email_verified: true,
			name: "Dee One",
			preferred_username: sub,
		};
		if (mode === "wrongnonce") claims = { ...claims, nonce: "other" };
		if (mode === "aud") claims = { ...claims, aud: "other" };
		if (mode === "iss") claims = { ...claims, iss: "https://evil.example" };
		if (mode === "expired") claims = { ...claims, exp: NOW - 3600 };
		if (mode === "future") claims = { ...claims, iat: NOW + 3600 };
		if (mode === "unverified") claims = { ...claims, email_verified: false };
		let jwt = idToken(claims, {
			by: mode === "otherkey" ? other : key,
			alg: mode === "alg" ? "HS256" : "RS256",
		});
		if (mode === "tamper") {
			const [h, , sig] = jwt.split(".");
			jwt = [h, b64(JSON.stringify({ ...claims, sub: "eve" })), sig].join(".");
		}
		const access = `at-${++atSeq}`;
		tokenClaims.set(access, claims);
		if (mode === "no_id_token") return send({ access_token: access, token_type: "Bearer" });
		return send({ access_token: access, token_type: "Bearer", id_token: jwt });
	}
	if (req.url === "/userinfo") {
		const token = String(req.headers.authorization ?? "").replace(/^Bearer /, "");
		const claims = tokenClaims.get(token);
		if (!claims) return send({}, 401);
		return send(userinfoSub ? { ...claims, sub: userinfoSub } : claims);
	}
	send({}, 404);
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const issuer = `https://127.0.0.1:${server.address().port}`;

// Google's keys are ours here. Everything else stays as offline as in the other checks.
const outside = (request) => (request.url === "https://www.googleapis.com/oauth2/v3/certs"
	? Answer.json({ keys: [{ ...key.publicKey.export({ format: "jwk" }), kid: "k1", use: "sig", alg: "RS256" }] })
	: offline.outboundService.handler(request));
const { mf, db } = await startD1({
	outside,
	env: {
		GOOGLE_CLIENT_ID: "website.apps.googleusercontent.com",
		SECRET_KEY: "d1-check-secret",
		VTODO_PUBLIC_URL: ORIGIN,
		ANTIGEN_ISSUER: issuer,
		ANTIGEN_CLIENT_ID: "vtodo",
		ANTIGEN_CLIENT_SECRET: "s3cret&=",
		VTODO_DEVICE_FLOW_CLIENT_IDS: "vchat",
	},
	rows: fixture,
});
const one = async (sql, ...args) => await db.prepare(sql).bind(...args).first();
const run = async (sql, ...args) => await db.prepare(sql).bind(...args).run();
const count = async (table) => (await one(`SELECT COUNT(*) AS n FROM ${table}`)).n;
const call = async (method, path, { body, headers = {}, now = NOW } = {}) => {
	const res = await mf.dispatchFetch(ORIGIN + path, {
		method,
		body,
		redirect: "manual",
		headers: {
			"x-vtodo-now": String(now),
			origin: ORIGIN,
			"sec-fetch-site": "same-origin",
			...headers,
		},
	});
	const text = await res.text();
	let json = null;
	try {
		json = JSON.parse(text);
	} catch {}
	return { status: res.status, headers: res.headers, text, json };
};
const cookiesOf = (res) => Object.fromEntries(
	res.headers.getSetCookie().map((c) => c.split(";")[0].split(/=(.*)/s).slice(0, 2)),
);
const form = (fields) => new URLSearchParams(fields).toString();
const tokenPost = (fields, headers = {}, now = NOW) => call("POST", "/o/token/", {
	body: form(fields),
	headers: { "content-type": "application/x-www-form-urlencoded", ...headers },
	now,
});

const begin = async (next = "/list/") => {
	const r = await call("GET", `/login/start/?next=${encodeURIComponent(next)}`);
	assert.equal(r.status, 302, "sign-in starts");
	const to = new URL(r.headers.get("location"));
	const cookie = Object.entries(cookiesOf(r)).find(([name]) => name.endsWith("vtodo_oidc"));
	assert.ok(cookie, "trip cookie is set");
	return {
		state: to.searchParams.get("state"),
		nonce: to.searchParams.get("nonce"),
		challenge: to.searchParams.get("code_challenge"),
		cookie: `${cookie[0]}=${cookie[1]}`,
		location: to,
	};
};
const callback = (s, sub, email, headers = {}) => call(
	"GET",
	`/login/callback?code=${encodeURIComponent(`nonce~${s.nonce}~${sub}~${email}`)}&state=${encodeURIComponent(s.state)}`,
	{ headers: { cookie: s.cookie, ...headers } },
);

let pass = 0;
const ok = (msg) => {
	pass++;
	console.log("PASS " + msg);
};

try {
	// 1. Sign-in state: two callbacks with the same state and cookie.
	await run("UPDATE siteadmin_sitesettings SET signup_mode = 'open' WHERE id = 1");
	const beforeUsers = await count("users_user");
	const beforeSessions = await count("django_session");
	const s1 = await begin();
	const [c1, c2] = await Promise.all([
		callback(s1, "state-a", "state-a@example.test"),
		callback(s1, "state-a", "state-a@example.test"),
	]);
	const statuses1 = [c1.status, c2.status].sort();
	assert.deepEqual(statuses1, [302, 400], `two callbacks with one state: ${statuses1}`);
	assert.equal(await count("users_user"), beforeUsers + 1, "one person made");
	assert.equal(await count("django_session"), beforeSessions + 1, "one session made");
	const usedState = await one("SELECT key, count FROM tries WHERE key = ?", `signin:${sha(s1.state)}`);
	assert.ok(usedState, "the state is kept as used");
	assert.equal(usedState.count, 1);
	ok("two parallel callbacks with one sign-in state make one session");

	// The state changed by somebody else before the write.
	const s2 = await begin();
	const key2 = sha(s2.state);
	const before2 = await count("django_session");
	const before2Users = await count("users_user");
	const meanwhileState = `INSERT INTO tries (key, count, until) VALUES ('signin:${key2}', 1, ${NOW + 3600})`;
	const beaten = await callback(s2, "state-b", "state-b@example.test", { "x-meanwhile": meanwhileState });
	assert.equal(beaten.status, 400, "changed sign-in state refused");
	assert.equal(await count("django_session"), before2, "no session when the state changed");
	assert.equal(await count("users_user"), before2Users, "no person from the beaten request");
	ok("a sign-in state changed meanwhile writes nothing");

	// 2. Authorization codes.
	await run(
		`INSERT INTO oauth2_provider_grant
			(id,code,expires,redirect_uri,scope,application_id,user_id,created,updated,
			code_challenge,code_challenge_method,nonce,claims,resource)
			VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)`,
		9101,
		"par-code-1",
		"2030-01-01T00:00:00Z",
		"https://client.example.test/cb",
		"tasks",
		710,
		1,
		"2026-01-01T00:00:00Z",
		"2026-01-01T00:00:00Z",
		b64sha("ver-par"),
		"S256",
		"",
		"{}",
		"[]",
	);
	const codeFields = {
		grant_type: "authorization_code",
		code: "par-code-1",
		client_id: "owner-mcp-client",
		redirect_uri: "https://client.example.test/cb",
		code_verifier: "ver-par",
	};
	const beforeAt = await count("oauth2_provider_accesstoken");
	const beforeRt = await count("oauth2_provider_refreshtoken");
	const [t1, t2] = await Promise.all([tokenPost(codeFields), tokenPost(codeFields)]);
	const tStatuses = [t1.status, t2.status].sort();
	assert.deepEqual(tStatuses, [200, 400], `two token requests with one code: ${tStatuses}`);
	assert.equal([t1, t2].filter((r) => r.json?.access_token).length, 1, "only one token");
	assert.equal(await count("oauth2_provider_accesstoken"), beforeAt + 1, "one access token row");
	assert.equal(await count("oauth2_provider_refreshtoken"), beforeRt + 1, "one refresh token row");
	assert.equal(await one("SELECT id FROM oauth2_provider_grant WHERE code = 'par-code-1'"), null, "the code is gone");
	ok("two parallel token requests with one authorization code give one token pair");

	await run(
		`INSERT INTO oauth2_provider_grant
			(id,code,expires,redirect_uri,scope,application_id,user_id,created,updated,
			code_challenge,code_challenge_method,nonce,claims,resource)
			VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)`,
		9102,
		"par-code-x",
		"2030-01-01T00:00:00Z",
		"https://client.example.test/cb",
		"tasks",
		710,
		1,
		"2026-01-01T00:00:00Z",
		"2026-01-01T00:00:00Z",
		b64sha("ver-par"),
		"S256",
		"",
		"{}",
		"[]",
	);
	const beforeAtX = await count("oauth2_provider_accesstoken");
	const x1 = await tokenPost(
		{ ...codeFields, code: "par-code-x" },
		{ "x-meanwhile": "DELETE FROM oauth2_provider_grant WHERE code = 'par-code-x'" },
	);
	assert.equal(x1.status, 400, "changed code refused");
	assert.equal(x1.json?.error, "invalid_grant");
	assert.equal(await count("oauth2_provider_accesstoken"), beforeAtX, "no token when the code changed");
	ok("an authorization code changed meanwhile writes nothing");

	// 3. Device codes.
	const dev = await call("POST", "/o/device-authorization/", {
		body: form({ client_id: "vchat", scope: "tasks" }),
		headers: { "content-type": "application/x-www-form-urlencoded" },
	});
	assert.equal(dev.status, 200, "vchat app made");
	const insertDevice = (id, code, status = "authorized") => run(
		`INSERT INTO oauth2_provider_devicegrant
			(id,device_code,user_code,interval,expires,status,client_id,last_checked,user_id,scope)
			VALUES (?,?,?,?,?,?,?,?,?,?)`,
		id,
		code,
		"BCDF-GHJK",
		5,
		"2030-01-01T00:00:00Z",
		status,
		"vchat",
		"2026-01-01T00:00:00Z",
		status === "authorized" ? 1 : null,
		"tasks",
	);
	await insertDevice(9201, "par-device-1");
	const devFields = {
		grant_type: "urn:ietf:params:oauth:grant-type:device_code",
		device_code: "par-device-1",
		client_id: "vchat",
	};
	const beforeAtD = await count("oauth2_provider_accesstoken");
	const beforeRtD = await count("oauth2_provider_refreshtoken");
	const [d1, d2] = await Promise.all([tokenPost(devFields), tokenPost(devFields)]);
	const dStatuses = [d1.status, d2.status].sort();
	assert.deepEqual(dStatuses, [200, 400], `two device token requests with one code: ${dStatuses}`);
	assert.equal([d1, d2].filter((r) => r.json?.access_token).length, 1, "only one device token pair");
	assert.equal(await count("oauth2_provider_accesstoken"), beforeAtD + 1);
	assert.equal(await count("oauth2_provider_refreshtoken"), beforeRtD + 1);
	assert.equal(
		await one("SELECT id FROM oauth2_provider_devicegrant WHERE device_code = 'par-device-1'"),
		null,
		"the device code is gone",
	);
	ok("two parallel token requests with one device code give one token pair");

	await insertDevice(9202, "par-device-x");
	const beforeAtDX = await count("oauth2_provider_accesstoken");
	const dx = await tokenPost(
		{ ...devFields, device_code: "par-device-x" },
		{ "x-meanwhile": "DELETE FROM oauth2_provider_devicegrant WHERE device_code = 'par-device-x'" },
	);
	assert.equal(dx.status, 400, "changed device code refused");
	assert.equal(await count("oauth2_provider_accesstoken"), beforeAtDX, "no token when the device code changed");
	ok("a device code changed meanwhile writes nothing");

	// 4. Rotating refresh tokens (device grant): both requests get the same new pair, only one rotates.
	const vchat = await one("SELECT id FROM oauth2_provider_application WHERE client_id = 'vchat'");
	await run(
		`INSERT INTO oauth2_provider_accesstoken
			(id,token,expires,scope,application_id,user_id,created,updated,source_refresh_token_id,
			id_token_id,token_checksum,resource)
			VALUES (9301,'par-rot-at','2030-01-01T00:00:00Z','tasks',?,1,
			'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',NULL,NULL,?,'[]')`,
		vchat.id,
		sha("par-rot-at"),
	);
	await run(
		`INSERT INTO oauth2_provider_refreshtoken
			(id,token,access_token_id,application_id,user_id,created,updated,revoked,
			token_family,token_checksum,resource)
			VALUES (9302,'par-rot-rt',9301,?,1,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',
			NULL,'fam-par-1',?,'[]')`,
		vchat.id,
		sha("par-rot-rt"),
	);
	const rotFields = { grant_type: "refresh_token", client_id: "vchat", refresh_token: "par-rot-rt" };
	const beforeAtR = await count("oauth2_provider_accesstoken");
	const beforeRtR = await count("oauth2_provider_refreshtoken");
	const [r1, r2] = await Promise.all([tokenPost(rotFields), tokenPost(rotFields)]);
	assert.deepEqual([r1.status, r2.status], [200, 200], "both rotating refresh requests succeed");
	assert.equal(r1.json.access_token, r2.json.access_token, "same new access token");
	assert.equal(r1.json.refresh_token, r2.json.refresh_token, "same new refresh token");
	assert.notEqual(r1.json.access_token, "par-rot-at");
	assert.equal(await count("oauth2_provider_accesstoken"), beforeAtR, "old access replaced by one new");
	assert.equal(await count("oauth2_provider_refreshtoken"), beforeRtR + 1, "one new refresh token in the family");
	const rotatedOld = await one("SELECT access_token_id, revoked FROM oauth2_provider_refreshtoken WHERE id = 9302");
	assert.equal(rotatedOld.access_token_id, null);
	assert.ok(rotatedOld.revoked);
	const rotatedAccess = await one(
		"SELECT id FROM oauth2_provider_accesstoken WHERE token = ?",
		r1.json.access_token,
	);
	assert.ok(rotatedAccess, "new access token row is stored");
	const newRt = await one(
		"SELECT source_refresh_token_id FROM oauth2_provider_accesstoken WHERE token = ?",
		r1.json.access_token,
	);
	assert.equal(newRt.source_refresh_token_id, 9302);
	ok("two parallel rotating refresh requests rotate once and both get the same pair");

	// Rotating refresh token changed meanwhile.
	await run(
		`INSERT INTO oauth2_provider_accesstoken
			(id,token,expires,scope,application_id,user_id,created,updated,source_refresh_token_id,
			id_token_id,token_checksum,resource)
			VALUES (9310,'par-rot-at2','2030-01-01T00:00:00Z','tasks',?,1,
			'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',NULL,NULL,?,'[]')`,
		vchat.id,
		sha("par-rot-at2"),
	);
	await run(
		`INSERT INTO oauth2_provider_refreshtoken
			(id,token,access_token_id,application_id,user_id,created,updated,revoked,
			token_family,token_checksum,resource)
			VALUES (9311,'par-rot-rt2',9310,?,1,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',
			NULL,'fam-par-2',?,'[]')`,
		vchat.id,
		sha("par-rot-rt2"),
	);
	const beforeAtR2 = await count("oauth2_provider_accesstoken");
	const beforeRtR2 = await count("oauth2_provider_refreshtoken");
	const rx = await tokenPost(
		{ grant_type: "refresh_token", client_id: "vchat", refresh_token: "par-rot-rt2" },
		{ "x-meanwhile": "UPDATE oauth2_provider_refreshtoken SET revoked = '2029-01-01T00:00:00Z', access_token_id = NULL WHERE id = 9311" },
	);
	assert.equal(rx.status, 400, "changed rotating refresh token refused");
	assert.equal(rx.json?.error, "invalid_grant");
	assert.equal(await count("oauth2_provider_accesstoken"), beforeAtR2, "no new access token");
	assert.equal(await count("oauth2_provider_refreshtoken"), beforeRtR2, "no new refresh token");
	assert.ok((await one("SELECT revoked FROM oauth2_provider_refreshtoken WHERE id = 9311")).revoked);
	ok("a rotating refresh token changed meanwhile writes no new tokens and revokes its family");

	// 5. Non-rotating refresh tokens (authorization code grant).
	await run(
		`INSERT INTO oauth2_provider_accesstoken
			(id,token,expires,scope,application_id,user_id,created,updated,source_refresh_token_id,
			id_token_id,token_checksum,resource)
			VALUES (9320,'par-nonrot-at','2030-01-01T00:00:00Z','tasks',710,1,
			'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',NULL,NULL,?,'[]')`,
		sha("par-nonrot-at"),
	);
	await run(
		`INSERT INTO oauth2_provider_refreshtoken
			(id,token,access_token_id,application_id,user_id,created,updated,revoked,
			token_family,token_checksum,resource)
			VALUES (9321,'par-nonrot-rt',9320,710,1,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',
			NULL,'fam-nonrot',?,'[]')`,
		sha("par-nonrot-rt"),
	);
	const nonrotFields = {
		grant_type: "refresh_token",
		client_id: "owner-mcp-client",
		refresh_token: "par-nonrot-rt",
	};
	const beforeAtN = await count("oauth2_provider_accesstoken");
	const beforeRtN = await count("oauth2_provider_refreshtoken");
	const [n1, n2] = await Promise.all([tokenPost(nonrotFields), tokenPost(nonrotFields)]);
	assert.deepEqual([n1.status, n2.status], [200, 200], "both non-rotating refresh requests succeed");
	assert.equal(n1.json.access_token, n2.json.access_token, "same new access token");
	assert.equal(n1.json.refresh_token, "par-nonrot-rt", "same refresh token");
	assert.equal(await count("oauth2_provider_accesstoken"), beforeAtN, "old access replaced by one new");
	assert.equal(await count("oauth2_provider_refreshtoken"), beforeRtN, "no new refresh row");
	const bound = await one("SELECT token, access_token_id FROM oauth2_provider_refreshtoken WHERE id = 9321");
	assert.equal(bound.token, "par-nonrot-rt");
	const boundAccess = await one("SELECT token FROM oauth2_provider_accesstoken WHERE id = ?", bound.access_token_id);
	assert.equal(boundAccess.token, n1.json.access_token);
	ok("two parallel non-rotating refresh requests make one new access token");

	await run(
		`INSERT INTO oauth2_provider_accesstoken
			(id,token,expires,scope,application_id,user_id,created,updated,source_refresh_token_id,
			id_token_id,token_checksum,resource)
			VALUES (9330,'par-nonrot-at2','2030-01-01T00:00:00Z','tasks',710,1,
			'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',NULL,NULL,?,'[]')`,
		sha("par-nonrot-at2"),
	);
	await run(
		`INSERT INTO oauth2_provider_refreshtoken
			(id,token,access_token_id,application_id,user_id,created,updated,revoked,
			token_family,token_checksum,resource)
			VALUES (9331,'par-nonrot-rt2',9330,710,1,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',
			NULL,'fam-nonrot2',?,'[]')`,
		sha("par-nonrot-rt2"),
	);
	const beforeAtN2 = await count("oauth2_provider_accesstoken");
	const nx = await tokenPost(
		{ grant_type: "refresh_token", client_id: "owner-mcp-client", refresh_token: "par-nonrot-rt2" },
		{ "x-meanwhile": "UPDATE oauth2_provider_refreshtoken SET access_token_id = NULL WHERE id = 9331" },
	);
	assert.equal(nx.status, 400, "changed non-rotating refresh token refused");
	assert.equal(await count("oauth2_provider_accesstoken"), beforeAtN2, "no new access token when it changed");
	ok("a non-rotating refresh token changed meanwhile writes nothing");

	// 6. A used refresh token that comes back after the grace period revokes its whole family.
	await run(
		`INSERT INTO oauth2_provider_accesstoken
			(id,token,expires,scope,application_id,user_id,created,updated,source_refresh_token_id,
			id_token_id,token_checksum,resource)
			VALUES (9340,'fam-old-at','2030-01-01T00:00:00Z','tasks',710,1,
			'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',NULL,NULL,?,'[]')`,
		sha("fam-old-at"),
	);
	await run(
		`INSERT INTO oauth2_provider_refreshtoken
			(id,token,access_token_id,application_id,user_id,created,updated,revoked,
			token_family,token_checksum,resource)
			VALUES (9341,'fam-old-rt',9340,710,1,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',
			'2026-10-31T00:00:00Z','fam-old',?,'[]')`,
		sha("fam-old-rt"),
	);
	await run(
		`INSERT INTO oauth2_provider_accesstoken
			(id,token,expires,scope,application_id,user_id,created,updated,source_refresh_token_id,
			id_token_id,token_checksum,resource)
			VALUES (9342,'fam-new-at','2030-01-01T00:00:00Z','tasks',710,1,
			'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',9341,NULL,?,'[]')`,
		sha("fam-new-at"),
	);
	await run(
		`INSERT INTO oauth2_provider_refreshtoken
			(id,token,access_token_id,application_id,user_id,created,updated,revoked,
			token_family,token_checksum,resource)
			VALUES (9343,'fam-new-rt',9342,710,1,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',
			NULL,'fam-old',?,'[]')`,
		sha("fam-new-rt"),
	);
	const used = await tokenPost({
		grant_type: "refresh_token",
		client_id: "owner-mcp-client",
		refresh_token: "fam-old-rt",
	});
	assert.equal(used.status, 400, "the old used token is refused");
	assert.equal(used.json?.error, "invalid_grant");
	assert.equal(
		await one("SELECT id FROM oauth2_provider_accesstoken WHERE id IN (9340, 9342)"),
		null,
		"family access tokens deleted",
	);
	const famOld = await one("SELECT revoked FROM oauth2_provider_refreshtoken WHERE id = 9341");
	assert.equal(famOld.revoked, "2026-10-31T00:00:00Z", "already revoked stays as it was");
	const famNew = await one("SELECT revoked, access_token_id FROM oauth2_provider_refreshtoken WHERE id = 9343");
	assert.ok(famNew.revoked);
	assert.equal(famNew.access_token_id, null);
	ok("a used refresh token that comes back after the grace period revokes the whole family");

	// A revoked token whose previous access is gone also revokes its family at once.
	await run(
		`INSERT INTO oauth2_provider_accesstoken
			(id,token,expires,scope,application_id,user_id,created,updated,source_refresh_token_id,
			id_token_id,token_checksum,resource)
			VALUES (9350,'fam2-at','2030-01-01T00:00:00Z','tasks',710,1,
			'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',NULL,NULL,?,'[]')`,
		sha("fam2-at"),
	);
	await run(
		`INSERT INTO oauth2_provider_refreshtoken
			(id,token,access_token_id,application_id,user_id,created,updated,revoked,
			token_family,token_checksum,resource)
			VALUES (9351,'fam2-rt',9350,710,1,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',
			'2026-10-31T23:00:00Z','fam-2',?,'[]')`,
		sha("fam2-rt"),
	);
	const noPrev = await tokenPost({
		grant_type: "refresh_token",
		client_id: "owner-mcp-client",
		refresh_token: "fam2-rt",
	});
	assert.equal(noPrev.status, 400);
	assert.equal(await one("SELECT id FROM oauth2_provider_accesstoken WHERE id = 9350"), null, "family access gone");
	assert.ok((await one("SELECT revoked FROM oauth2_provider_refreshtoken WHERE id = 9351")).revoked);
	ok("a revoked refresh token without its previous access revokes its family");

	// 7. Two sign-ins with different states race for one invitation: one account, one link.
	await run("UPDATE siteadmin_sitesettings SET signup_mode = 'invite_only' WHERE id = 1");
	await run(
		`INSERT INTO siteadmin_siteinvite
			(id,email,created_at,expires_at,accepted_at,invited_by_id)
			VALUES (9901,'race@example.test','2026-10-30T00:00:00Z','2027-01-01T00:00:00Z',NULL,1)`,
	);
	const beforeRaceUsers = await count("users_user");
	const beforeRaceIdentities = await count("emailauth_emailidentity");
	const [ea, eb] = await Promise.all([begin(), begin()]);
	const [re1, re2] = await Promise.all([
		callback(ea, "race-a", "race@example.test"),
		callback(eb, "race-b", "race@example.test"),
	]);
	const raceStatuses = [re1.status, re2.status].sort();
	assert.deepEqual(raceStatuses, [302, 403], `invite race gave ${raceStatuses}`);
	assert.equal(await count("users_user"), beforeRaceUsers + 1, "one account for one invite");
	assert.equal(await count("emailauth_emailidentity"), beforeRaceIdentities + 1, "one email identity");
	const linkedRace = await one("SELECT COUNT(*) AS n FROM auth_account_links WHERE sub IN ('race-a','race-b')");
	assert.equal(linkedRace.n, 1, "one identity linked");
	const invite = await one("SELECT accepted_at FROM siteadmin_siteinvite WHERE id = 9901");
	assert.ok(invite.accepted_at);
	ok("two sign-ins racing for one invitation make one account");

	// 8. Registration access tokens rotate once.
	const reg = await call("POST", "/o/register/", {
		body: JSON.stringify({
			client_name: "Race",
			redirect_uris: ["https://race.example/cb"],
			token_endpoint_auth_method: "none",
		}),
		headers: { "content-type": "application/json" },
	});
	assert.equal(reg.status, 201, "registered");
	const putBody = JSON.stringify({
		client_name: "Race 2",
		redirect_uris: ["https://race.example/cb"],
		token_endpoint_auth_method: "none",
	});
	const put1 = (headers = {}) => call("PUT", `/o/register/${reg.json.client_id}/`, {
		body: putBody,
		headers: {
			authorization: `Bearer ${reg.json.registration_access_token}`,
			"content-type": "application/json",
			...headers,
		},
	});
	const [p1, p2] = await Promise.all([put1(), put1()]);
	assert.deepEqual([p1.status, p2.status].sort(), [200, 401], "one registration token rotation wins");
	const regTokenCount = await one(
		`SELECT COUNT(*) AS n FROM oauth2_provider_accesstoken
			WHERE application_id = (SELECT id FROM oauth2_provider_application WHERE client_id = ?)
			AND scope = 'oauth2_provider:registration'`,
		reg.json.client_id,
	);
	assert.equal(regTokenCount.n, 1, "one registration token left");
	ok("two parallel registration updates rotate the token once");

	const reg2 = await call("POST", "/o/register/", {
		body: JSON.stringify({
			client_name: "Race X",
			redirect_uris: ["https://race.example/cb"],
			token_endpoint_auth_method: "none",
		}),
		headers: { "content-type": "application/json" },
	});
	const appRow = await one("SELECT id FROM oauth2_provider_application WHERE client_id = ?", reg2.json.client_id);
	const px = await call("PUT", `/o/register/${reg2.json.client_id}/`, {
		body: putBody,
		headers: {
			authorization: `Bearer ${reg2.json.registration_access_token}`,
			"content-type": "application/json",
			"x-meanwhile": `DELETE FROM oauth2_provider_accesstoken WHERE application_id = ${appRow.id} AND scope = 'oauth2_provider:registration'`,
		},
	});
	assert.equal(px.status, 401, "deleted registration token refused");
	const leftover = await one(
		`SELECT COUNT(*) AS n FROM oauth2_provider_accesstoken
			WHERE application_id = ? AND scope = 'oauth2_provider:registration'`,
		appRow.id,
	);
	assert.equal(leftover.n, 0, "no new registration token");
	ok("a registration token deleted meanwhile cannot rotate");

	// Sign-in refusals: token claims, userinfo, and who may have an account.
	const sessionOf = (res) => Object.entries(cookiesOf(res))
		.find(([name]) => name.includes("sessionid"))?.[1] ?? "";
	const refusedSignIn = async (label, setup, expected = 400) => {
		mode = "ok";
		userinfoSub = "";
		const s = await begin("/");
		setup?.();
		const r = await callback(s, "refused-sub", "refused@example.test");
		assert.equal(r.status, expected, `${label}: ${r.status} ${r.text.slice(0, 160)}`);
		assert.equal(sessionOf(r), "", `${label}: set a session`);
		mode = "ok";
		userinfoSub = "";
	};
	const refusedTokens = [
		["another nonce", "wrongnonce"],
		["another key", "otherkey"],
		["changing claims", "tamper"],
		["another algorithm", "alg"],
		["another app", "aud"],
		["another issuer", "iss"],
		["an expired token", "expired"],
		["a future token", "future"],
		["no ID token", "no_id_token"],
	];
	for (const [label, tokenMode] of refusedTokens) {
		await refusedSignIn(label, () => {
			mode = tokenMode;
		});
	}
	await refusedSignIn("userinfo about someone else", () => {
		userinfoSub = "someone-else";
	});
	await refusedSignIn("another sign-in nonce", () => {
		mode = "wrongnonce";
	});

	// The cookie has to be the one we sealed, for this state.
	{
		mode = "ok";
		userinfoSub = "";
		const s = await begin("/");
		const changed = Buffer.from(s.cookie.split("=")[1], "base64url");
		changed[20] ^= 1;
		const cookieName = s.cookie.split("=")[0];
		const badCookies = [
			[
				"changed cookie",
				`/login/callback?code=x&state=${encodeURIComponent(s.state)}`,
				`${cookieName}=${changed.toString("base64url")}`,
			],
			[
				"bad cookie",
				`/login/callback?code=x&state=${encodeURIComponent(s.state)}`,
				`${cookieName}=abc`,
			],
			[
				"wrong state",
				"/login/callback?code=x&state=wrong",
				s.cookie,
			],
		];
		for (const [label, path, cookie] of badCookies) {
			const r = await call("GET", path, { headers: { cookie } });
			assert.equal(r.status, 400, `${label}: ${r.status}`);
			assert.equal(sessionOf(r), "", `${label}: set a session`);
		}
		ok("a changed or wrong sign-in cookie and state are refused");
	}

	await run("UPDATE siteadmin_sitesettings SET signup_mode = 'invite_only' WHERE id = 1");
	await refusedSignIn("invite only", undefined, 403);
	await run("UPDATE siteadmin_sitesettings SET signup_mode = 'private' WHERE id = 1");
	await refusedSignIn("private", undefined, 403);
	await run("UPDATE siteadmin_sitesettings SET signup_mode = 'open' WHERE id = 1");
	await refusedSignIn("unverified email", () => {
		mode = "unverified";
	}, 403);
	ok("invite-only, private and unverified-email sign-ins are refused");

	// The website sign-in, from start to a session.
	mode = "ok";
	userinfoSub = "";
	const flow = await begin("/list/?q=1");
	assert.ok(flow.state && flow.nonce && flow.challenge && flow.cookie);
	const flowLocation = flow.location;
	assert.equal(flowLocation.origin, issuer);
	assert.equal(flowLocation.pathname, "/authorize");
	assert.equal(flowLocation.searchParams.get("code_challenge_method"), "S256");
	const sealedCookie = Buffer.from(flow.cookie.split("=")[1], "base64url").toString("latin1");
	assert.ok(!sealedCookie.includes(flow.state), "the cookie shows the state");
	const flowCode = `nonce~${flow.nonce}~flow-sub~flow@example.test`;
	const flowResult = await call(
		"GET",
		`/login/callback?code=${encodeURIComponent(flowCode)}&state=${encodeURIComponent(flow.state)}`,
		{ headers: { cookie: flow.cookie } },
	);
	assert.equal(flowResult.status, 302, flowResult.text.slice(0, 160));
	assert.equal(flowResult.headers.get("location"), "/list/?q=1");
	assert.equal(lastTokenForm.code, flowCode);
	assert.equal(lastTokenForm.client_secret, "s3cret&=");
	assert.equal(lastTokenForm.client_id, "vtodo");
	assert.equal(b64sha(lastTokenForm.code_verifier), flow.challenge);
	const flowSession = sessionOf(flowResult);
	assert.equal(flowSession.length, 43);
	const flowRow = await one("SELECT session_key FROM django_session WHERE session_key = ?", sha(flowSession));
	assert.ok(flowRow);
	const sessionData = await one("SELECT session_data FROM django_session WHERE session_key = ?", sha(flowSession));
	const flowWho = JSON.parse(sessionData.session_data);
	const flowPerson = await one("SELECT display_name FROM users_user WHERE id = ?", flowWho.user_id);
	assert.equal(flowPerson.display_name, "Dee One");
	const loggedIn = await call("GET", "/login/", { headers: { cookie: `__Host-sessionid=${flowSession}` } });
	assert.equal(loggedIn.status, 302);
	ok("the website signs in, keeps the verifier, and sets a working session");

	// The Android endpoint sends the ID token itself and gets a device token.
	const androidGet = await call("GET", "/api/v1/auth/antigen/");
	assert.equal(androidGet.status, 200);
	assert.equal(androidGet.json.issuer, issuer);
	assert.equal(androidGet.json.client_id, "vtodo");
	const androidClaims = (nonce = "n1") => ({
		iss: issuer,
		aud: "vtodo",
		exp: NOW + 300,
		iat: NOW,
		nonce,
		sub: "android-sub",
		email: "android@example.test",
		email_verified: true,
		name: "Droid",
		preferred_username: "droid",
	});
	const androidPost = (jwt, nonce = "n1", headers = {}) => call("POST", "/api/v1/auth/antigen/", {
		body: JSON.stringify({ id_token: jwt, nonce, device_name: "Pixel" }),
		headers: { "content-type": "application/json", ...headers },
	});
	const android = await androidPost(idToken(androidClaims()));
	assert.equal(android.status, 200, android.text);
	assert.ok(android.json.token.startsWith("vtd_"));
	const androidPerson = await one(
		`SELECT p.id FROM users_user p
			JOIN auth_account_links l ON l.user_id = p.id
			WHERE l.sub = 'android-sub'`,
	);
	assert.ok(androidPerson.id > 0);
	const deviceRow = await one(
		"SELECT id FROM api_devicetoken WHERE key_hash = ? AND user_id = ?",
		sha(android.json.token),
		androidPerson.id,
	);
	assert.ok(deviceRow);
	mode = "otherkey";
	assert.equal((await androidPost(idToken(androidClaims(), { by: other }))).status, 401);
	mode = "wrongnonce";
	assert.equal((await androidPost(idToken({ ...androidClaims(), nonce: "other" }))).status, 401);
	mode = "ok";

	// A missing or empty request nonce never matches, and a token without one never matches either.
	const noNonceRequest = async (jwt) => call("POST", "/api/v1/auth/antigen/", {
		body: JSON.stringify({ id_token: jwt, device_name: "Pixel" }),
		headers: { "content-type": "application/json" },
	});
	assert.equal((await noNonceRequest(idToken(androidClaims("n-missing")))).status, 401);
	const emptyNonceRequest = await call("POST", "/api/v1/auth/antigen/", {
		body: JSON.stringify({ id_token: idToken(androidClaims("n-missing")), nonce: "", device_name: "Pixel" }),
		headers: { "content-type": "application/json" },
	});
	assert.equal(emptyNonceRequest.status, 401);
	const noNonceClaims = { ...androidClaims() };
	delete noNonceClaims.nonce;
	assert.equal((await androidPost(idToken(noNonceClaims))).status, 401);
	ok("the Android endpoint signs in, issues a device token and refuses a bad one");

	// Google's token for an Android app is for the website's client, and its azp is the app's own.
	const googleClaims = {
		iss: "https://accounts.google.com", azp: "android.apps.googleusercontent.com", aud: "website.apps.googleusercontent.com",
		exp: NOW + 300, iat: NOW, sub: "google-1", email: "Gia@example.test", email_verified: true, name: "Gia",
	};
	const googlePost = (claims, signer = {}, headers = {}) => call("POST", "/api/v1/auth/google/", {
		body: JSON.stringify({ id_token: idToken({ ...googleClaims, ...claims }, signer), device_name: "Pixel" }),
		headers: { "content-type": "application/json", ...headers },
	});
	const ownerOf = async (res) => (await one("SELECT user_id FROM api_devicetoken WHERE key_hash = ?", sha(res.json.token))).user_id;
	const gia = await googlePost({});
	assert.equal(gia.status, 200, gia.text);
	const giaId = await ownerOf(gia);
	assert.equal((await one("SELECT COUNT(*) AS n FROM workspaces_membership WHERE user_id = ? AND role = 'owner'", giaId)).n, 1);
	assert.equal(await ownerOf(await googlePost({ email: "gia@new.example.test" })), giaId, "the same Google account stays the same person with another address");
	const me = await call("GET", "/api/v1/me/", { headers: { authorization: `Token ${gia.json.token}` } });
	assert.equal(me.json.id, giaId);
	assert.equal(await ownerOf(await googlePost({ sub: "google-2", email: "android@example.test" })), androidPerson.id, "a verified address finds the account that Antigen made");
	for (const [claims, signer, status] of [
		[{}, { by: other }, 401], [{ aud: "somebody-else" }, {}, 401], [{ iss: "https://evil.example" }, {}, 401], [{ exp: NOW - 600 }, {}, 401],
		[{ sub: "google-3", email_verified: false }, {}, 403], [{ sub: "google-3" }, {}, 403],
	]) {
		const res = await googlePost(claims, signer);
		assert.equal(res.status, status, `${JSON.stringify(claims)} ${res.text}`);
	}
	ok("Google's token for the Android app signs in, and nobody else's does");
} finally {
	await mf.dispose();
	server.close();
	server.closeAllConnections();
}
console.log(`PASS ${pass} concurrent sign-in and OAuth checks`);
