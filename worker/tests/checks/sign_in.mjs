// Signing in with Antigen, on the website and in the Android app, against a stand-in sign-in server with a key of its own:
// the whole way through, and every answer that has to be refused.
import crypto from "node:crypto";
import http from "node:http";
import { start } from "../local.mjs";

let checks = 0, failed = 0;
const ok = (cond, msg, more = "") => {
	checks++;
	if (!cond) { failed++; console.error("FAIL", msg, typeof more === "string" ? more : JSON.stringify(more)); }
};
const b64 = (x) => Buffer.from(x).toString("base64url");
const key = crypto.generateKeyPairSync("rsa", { modulusLength: 2048 });
const other = crypto.generateKeyPairSync("rsa", { modulusLength: 2048 });
const idToken = (claims, { alg = "RS256", by = key } = {}) => {
	const body = `${b64(JSON.stringify({ alg, kid: "k1" }))}.${b64(JSON.stringify(claims))}`;
	return `${body}.${crypto.sign("sha256", Buffer.from(body), by.privateKey).toString("base64url")}`;
};

const person = { sub: "ada-1", email: "ada@example.com", email_verified: true, name: "Ada Ünïcode", preferred_username: "ada" };
const now = Math.floor(Date.now() / 1000);
let asked = null; // what the token endpoint was asked last
let answer = null; // what it answers with: the ID token
const server = http.createServer(async (req, res) => {
	let body = "";
	for await (const part of req) body += part;
	const send = (value, status = 200) => { res.writeHead(status, { "content-type": "application/json" }); res.end(JSON.stringify(value)); };
	if (req.url === "/.well-known/openid-configuration") return send({ issuer, authorization_endpoint: `${issuer}/authorize`, token_endpoint: `${issuer}/token`, userinfo_endpoint: `${issuer}/userinfo`, jwks_uri: `${issuer}/jwks` });
	if (req.url === "/jwks") return send({ keys: [{ ...key.publicKey.export({ format: "jwk" }), kid: "k1", use: "sig", alg: "RS256" }] });
	if (req.url === "/token") { asked = Object.fromEntries(new URLSearchParams(body)); return send({ access_token: "at-1", token_type: "Bearer", id_token: answer }); }
	if (req.url === "/userinfo") return req.headers.authorization === "Bearer at-1" ? send(person) : send({}, 401);
	send({}, 404);
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const issuer = `http://127.0.0.1:${server.address().port}`;

const ctx = await start({ env: { SECRET_KEY: "sign-in-check", ANTIGEN_ISSUER: issuer, ANTIGEN_CLIENT_ID: "vtodo", ANTIGEN_CLIENT_SECRET: "s3cret&=" } });
const cookiesOf = (r) => Object.fromEntries(r.headers.getSetCookie().map((c) => c.split(";")[0].split(/=(.*)/s).slice(0, 2)));
const claims = (nonce, more = {}) => ({ iss: issuer, aud: "vtodo", exp: now + 300, iat: now, nonce, ...person, ...more });
const begin = async () => {
	const r = await ctx.call("GET", "login/start/?next=/list/%3Fq%3D1");
	const to = new URL(r.headers.get("location"));
	const [name, trip] = Object.entries(cookiesOf(r)).find(([name]) => name.endsWith("vtodo_oidc")) ?? [];
	return { r, to, name, trip, state: to.searchParams.get("state"), nonce: to.searchParams.get("nonce") };
};
const finish = (t, { trip = t.trip, state = t.state } = {}) => ctx.call("GET", `login/callback?code=c%2B1&state=${encodeURIComponent(state)}`, undefined, { cookie: `${t.name}=${trip}` });
const sessionOf = (r) => Object.entries(cookiesOf(r)).find(([name, value]) => /session/.test(name) && value);

try {
	// The website, the whole way.
	const t = await begin();
	ok(t.r.status === 302 && t.to.origin === issuer && t.to.pathname === "/authorize", "sign-in goes to the sign-in server", t.to.href);
	ok(t.to.searchParams.get("code_challenge_method") === "S256" && t.trip?.length > 60, "with a challenge, and the trip sealed in a cookie");
	ok(!Buffer.from(t.trip, "base64url").toString("latin1").includes(t.state), "the cookie doesn't show the state");
	answer = idToken(claims(t.nonce));
	let r = await finish(t);
	ok(r.status === 302 && r.headers.get("location") === "/list/?q=1", "back to the page that was asked for", `${r.status} ${r.text.slice(0, 200)}`);
	ok(asked?.code === "c+1" && asked.client_secret === "s3cret&=" && asked.client_id === "vtodo", "the code and the secret arrive as they are", asked);
	ok(crypto.createHash("sha256").update(asked?.code_verifier ?? "").digest("base64url") === t.to.searchParams.get("code_challenge"), "the verifier belongs to the challenge");
	const session = sessionOf(r);
	ok(session, "a session begins", cookiesOf(r));
	r = await ctx.call("GET", "home/", undefined, { cookie: `${session?.[0]}=${session?.[1]}` });
	ok(r.status < 400 && !(r.headers.get("location") ?? "").includes("/login"), "and it is signed in", `${r.status} ${r.headers.get("location")}`);
	r = await ctx.call("GET", "settings/", undefined, { cookie: `${session?.[0]}=${session?.[1]}` });
	ok(r.status === 200 && r.text.includes("Ada Ünïcode"), "as the person the server named", String(r.status));

	// What has to be refused. Each starts anew.
	const refused = async (what, change, status = 400) => {
		const t = await begin();
		answer = idToken(claims(t.nonce));
		const with_ = change(t) ?? {};
		const r = await finish(t, with_);
		ok(r.status === status && !sessionOf(r), `refused: ${what}`, `${r.status} ${r.text.slice(0, 160)}`);
	};
	await refused("a token signed with another key", (t) => { answer = idToken(claims(t.nonce), { by: other }); });
	await refused("a token whose claims were changed", (t) => {
		const [head, , sig] = answer.split(".");
		answer = [head, b64(JSON.stringify(claims(t.nonce, { sub: "eve" }))), sig].join(".");
	});
	await refused("a token that names another algorithm", (t) => { answer = idToken(claims(t.nonce), { alg: "HS256" }); });
	await refused("a token for another app", (t) => { answer = idToken(claims(t.nonce, { aud: "other" })); });
	await refused("a token from another server", (t) => { answer = idToken(claims(t.nonce, { iss: "https://evil.example" })); });
	await refused("a token that has run out", (t) => { answer = idToken(claims(t.nonce, { exp: now - 3600 })); });
	await refused("a token of another sign-in", () => { answer = idToken(claims("other")); });
	await refused("a cookie that was changed", (t) => {
		const b = Buffer.from(t.trip, "base64url"); b[20] ^= 1;
		return { trip: b.toString("base64url") };
	});
	await refused("a cookie that isn't one", () => ({ trip: "abc" }));
	await refused("another state", () => ({ state: "wrong" }));

	// The Android app sends the ID token itself.
	const device = (id_token, nonce = "n1") => ctx.call("POST", "api/v1/auth/antigen/", { id_token, nonce, device_name: "Pixel" });
	r = await device(idToken(claims("n1")));
	ok(r.status === 200 && r.json?.token, "the app gets a token", r.text);
	r = await ctx.call("GET", "api/v1/me/", undefined, { authorization: `Bearer ${r.json?.token}` });
	ok(r.status === 200 && r.text.includes("Ada"), "and it is the same person's", r.text.slice(0, 200));
	ok((await device(idToken(claims("n1"), { by: other }))).status === 401, "refused in the app: another key");
	ok((await device(idToken(claims("n2")))).status === 401, "refused in the app: another nonce");
} finally {
	await ctx.mf.dispose();
	server.close();
	server.closeAllConnections();
}
console.log(`${checks} sign-in checks, ${failed} failed`);
process.exit(failed ? 1 : 0);
