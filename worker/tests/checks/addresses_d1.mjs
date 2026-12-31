// Which address answers what: the old ones send people on and keep answering programs, an unknown one gets nothing, and
// only our own pages can send a form.
import assert from "node:assert/strict";
import { startD1 } from "../d1.mjs";

const NEW = "https://todo.crowder.cloud", OLD = "https://vtodo.crowdersoup.com", MCP = "https://mcp.vtodo.crowdersoup.com";
const { mf } = await startD1({ env: { SECRET_KEY: "addresses", ANDROID_APP_LINK_FINGERPRINTS: "aa:bb, " } });
const ask = (url, options = {}) => mf.dispatchFetch(url, { redirect: "manual", ...options });
const status = async (url, options) => (await ask(url, options)).status;
try {
	for (const host of [NEW, OLD]) {
		const up = await ask(`${host}/up`);
		assert.equal(up.status, 200);
		assert.equal(await up.text(), "OK");
		assert.equal(up.headers.get("x-content-type-options"), "nosniff");
		assert.equal(up.headers.get("referrer-policy"), "same-origin");
		assert.equal(up.headers.get("x-frame-options"), "DENY");
		assert.equal(up.headers.get("strict-transport-security"), "max-age=31536000; includeSubDomains");
		assert.equal(up.headers.get("content-security-policy"), "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:; connect-src 'self' https://crowdersoup-vupload.sfo3.digitaloceanspaces.com; font-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'");
	}
	console.log("PASS both addresses answer, with the headers that protect a page");

	for (const path of ["/up", "/login/", "/.well-known/oauth-authorization-server"]) assert.equal(await status(`https://evil.test${path}`), 404, path);
	for (const path of ["/", "/board/", "/o/token/"]) assert.equal(await status(MCP + path), 404, path);
	assert.equal(await status(`${OLD}/mcp`), 404);
	console.log("PASS an address that isn't ours gets nothing, and the old MCP address only has MCP");

	for (const path of ["/", "/board/?x=1", "/settings/", "/waitlist/confirm/tok-1/?next=%2Fboard%2F"]) {
		for (const method of ["GET", "HEAD"]) {
			const page = await ask(OLD + path, { method });
			assert.equal(page.status, 302, path);
			assert.equal(page.headers.get("location"), NEW + path);
		}
	}
	for (const path of ["/api/v1/me/", "/settings/export.ics", "/o/authorize/", "/.well-known/assetlinks.json", "/integrations/google-calendar/callback/"]) {
		assert.ok(!(await ask(OLD + path)).headers.get("location")?.startsWith(NEW), path);
	}
	console.log("PASS the old address sends people on, and answers programs itself");

	for (const [host, resource, issuer] of [[NEW, `${NEW}/mcp`, `${NEW}/o`], [OLD, `${MCP}/mcp`, `${OLD}/o`], [MCP, `${MCP}/mcp`, `${OLD}/o`]]) {
		const said = await (await ask(`${host}/.well-known/oauth-protected-resource/mcp`)).json();
		assert.equal(said.resource, resource);
		assert.deepEqual(said.authorization_servers, [issuer]);
		if (host === MCP) continue;
		const server = await (await ask(`${host}/.well-known/oauth-authorization-server`)).json();
		assert.equal(server.issuer, issuer);
		assert.equal(server.token_endpoint, `${issuer}/token/`);
		assert.deepEqual(server.code_challenge_methods_supported, ["S256"]);
	}
	const [app] = await (await ask(`${NEW}/.well-known/assetlinks.json`)).json();
	assert.deepEqual(app.target.sha256_cert_fingerprints, ["AA:BB"]);
	console.log("PASS programs and the phone app find what they look for at each address");

	const form = (headers) => status(`${NEW}/waitlist/`, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded", "cf-connecting-ip": "203.0.113.7", ...headers }, body: "email=" });
	assert.equal(await form({ origin: "https://evil.test", "sec-fetch-site": "cross-site" }), 403);
	assert.equal(await form({}), 403);
	assert.notEqual(await form({ origin: NEW, "sec-fetch-site": "same-origin" }), 403);
	console.log("PASS only our own pages can send a form");
} finally { await mf.dispose(); }
