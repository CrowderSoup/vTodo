// Both addresses of the app and what each answers: redirects from the old one, metadata, headers, static files with Range, compression, CSRF.
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { gunzipSync } from "node:zlib";
import { start, root } from "../local.mjs";

let checks = 0, failed = 0;
function ok(cond, name) {
	checks++;
	if (!cond) { failed++; console.error("FAIL", name); }
}
function eq(a, b, name) { ok(a === b, `${name} (got ${JSON.stringify(a)}, want ${JSON.stringify(b)})`); }

const NEW = "https://todo.crowder.cloud";
const OLD = "https://vtodo.crowdersoup.com";
const MCP = "https://mcp.vtodo.crowdersoup.com";
const FP = "aa:bb:cc:dd:ee:ff:00:11:22:33:44:55:66:77:88:99:aa:bb:cc:dd:ee:ff:00:11:22:33:44:55:66:77:88:99";
const FP_UP = FP.toUpperCase();
const CSP_EXPECT = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:; connect-src 'self' https://crowdersoup-vupload.sfo3.digitaloceanspaces.com; font-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'";

async function request(mf, url, opts = {}) {
	const res = await mf.dispatchFetch(url, { redirect: "manual", ...opts });
	const raw = new Uint8Array(await res.arrayBuffer());
	const gzip = raw.length > 2 && raw[0] === 0x1f && raw[1] === 0x8b;
	const bytes = gzip ? new Uint8Array(gunzipSync(raw)) : raw;
	return { res, raw, gzip, text: new TextDecoder().decode(bytes), bytes };
}
const json = (r) => JSON.parse(r.text);

const { mf } = await start({ https: true, env: { ANDROID_APP_LINK_FINGERPRINTS: `${FP}, `, SECRET_KEY: "test-secret" } });
try {
	// Health both hosts.
	for (const host of [NEW, OLD]) {
		const r = await request(mf, `${host}/up`);
		eq(r.res.status, 200, `/up ${host}`);
		eq(r.text, "OK", `/up text ${host}`);
		eq(r.res.headers.get("x-content-type-options"), "nosniff", `nosniff ${host}`);
		eq(r.res.headers.get("referrer-policy"), "same-origin", `referrer ${host}`);
		eq(r.res.headers.get("x-frame-options"), "DENY", `frame ${host}`);
		eq(r.res.headers.get("strict-transport-security"), "max-age=31536000; includeSubDomains", `hsts ${host}`);
		eq(r.res.headers.get("content-security-policy"), CSP_EXPECT, `csp ${host}`);
		const slash = await request(mf, `${host}/up/`);
		eq(slash.res.status, 200, `/up/ ${host}`);
	}
	// Unknown host is not trusted.
	for (const p of ["/up", "/.well-known/assetlinks.json", "/.well-known/oauth-authorization-server", "/login/"]) {
		const r = await request(mf, `https://evil.test${p}`);
		eq(r.res.status, 404, `unknown host 404 ${p}`);
	}
	// Old host browser pages redirect temporarily, preserving path+query.
	for (const p of ["/", "/board/?x=1", "/settings/", "/login/", "/admin-panel/", "/waitlist/confirm/tok-1/?next=%2Fboard%2F", "/projects/7/"]) {
		const r = await request(mf, `${OLD}${p}`);
		eq(r.res.status, 302, `old page 302 ${p}`);
		eq(r.res.headers.get("location"), `${NEW}${p}`, `old page location ${p}`);
		const h = await request(mf, `${OLD}${p}`, { method: "HEAD" });
		eq(h.res.status, 302, `old page HEAD 302 ${p}`);
		eq(h.res.headers.get("location"), `${NEW}${p}`, `old page HEAD location ${p}`);
	}
	// Program endpoints answer at both with no host redirect.
	for (const p of ["/api/v1/me/", "/settings/export.ics", "/board/tasks/7/", "/board/tasks/7/update/", "/login/logout/", "/o/authorize/", "/.well-known/assetlinks.json", "/.well-known/oauth-authorization-server", "/static/app.css", "/integrations/google-calendar/callback/"]) {
		const r = await request(mf, `${OLD}${p}`);
		ok(r.res.headers.get("location")?.startsWith(NEW) !== true, `no host redirect old ${p}`);
	}
	// HTMX/partial GET at old host stays (no host redirect); a signed-out page redirects to login.
	for (const p of ["/board/", "/settings/"]) {
		const r = await request(mf, `${OLD}${p}`, { headers: { "hx-request": "true" } });
		ok(r.res.status === 302 || r.res.status === 404 || r.res.status === 200, `old hx answered locally ${p}`);
		ok(r.res.headers.get("location")?.startsWith(NEW) !== true, `old hx no host redirect ${p}`);
	}
	// Mutations at old host never host-redirect.
	const post = await request(mf, `${OLD}/waitlist/`, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body: "email=x%40example.com" });
	eq(post.res.status, 403, "old POST waitlist answers locally (CSRF refused, no host redirect)");
	// Removed legacy routes are 404 at both hosts; old main /mcp 404.
	for (const p of ["/accounts/login/", "/accounts/google/login/", "/accounts/google/login/callback/", "/accounts/social/connections/", "/accounts/oidc/foo/login/", "/accounts", "/admin/", "/admin/login/"]) {
		for (const host of [NEW, OLD]) eq((await request(mf, `${host}${p}`)).res.status, 404, `removed ${host}${p}`);
	}
	eq((await request(mf, `${OLD}/mcp`)).res.status, 404, "old main /mcp 404");
	eq((await request(mf, `${OLD}/mcp/`)).res.status, 404, "old main /mcp/ 404");
	// Old MCP host surface.
	for (const p of ["/up", "/up/"]) eq((await request(mf, `${MCP}${p}`)).res.status, 200, `old mcp health ${p}`);
	for (const p of ["/", "/board/", "/static/app.css", "/accounts/login/", "/mcp-other", "/o/token/"]) eq((await request(mf, `${MCP}${p}`)).res.status, 404, `old mcp 404 ${p}`);
	// Authorization server metadata per host (root and /o mount).
	for (const [host, want] of [[OLD, OLD], [NEW, NEW]]) {
		for (const p of ["/.well-known/oauth-authorization-server", "/o/.well-known/oauth-authorization-server", "/.well-known/oauth-authorization-server/o"]) {
			const r = await request(mf, `${host}${p}`);
			eq(r.res.status, 200, `auth meta ${host}${p}`);
			eq(r.res.headers.get("content-type"), "application/json", `auth meta ct ${host}${p}`);
			const d = json(r);
			eq(d.issuer, `${want}/o`, `issuer ${host}${p}`);
			eq(d.authorization_endpoint, `${want}/o/authorize/`, `authorize ${host}${p}`);
			eq(d.token_endpoint, `${want}/o/token/`, `token ${host}${p}`);
			ok(!("device_authorization_endpoint" in d), `no device metadata ${host}${p}`);
			eq(d.registration_endpoint, `${want}/o/register/`, `register ${host}${p}`);
			eq(d.revocation_endpoint, `${want}/o/revoke_token/`, `revoke ${host}${p}`);
			eq(d.introspection_endpoint, `${want}/o/introspect/`, `introspect ${host}${p}`);
			ok(!("userinfo_endpoint" in d), `no userinfo metadata ${host}${p}`);
			ok(!("jwks_uri" in d), `no jwks metadata ${host}${p}`);
			ok(Array.isArray(d.scopes_supported) && d.scopes_supported.includes("tasks"), `scopes ${host}${p}`);
			eq(JSON.stringify(d.response_types_supported), '["code"]', `response types ${host}${p}`);
			ok(d.grant_types_supported.includes("authorization_code") && d.grant_types_supported.includes("refresh_token") && d.grant_types_supported.includes("urn:ietf:params:oauth:grant-type:device_code"), `grants ${host}${p}`);
			ok(!d.grant_types_supported.includes("implicit") && !d.grant_types_supported.includes("password"), `no implicit/password ${host}${p}`);
			ok(d.code_challenge_methods_supported.includes("S256"), `pkce ${host}${p}`);
			eq(r.res.headers.get("content-security-policy"), CSP_EXPECT, `meta csp ${host}${p}`);
		}
		const rootD = json(await request(mf, `${host}/.well-known/oauth-authorization-server/o`));
		const prefD = json(await request(mf, `${host}/o/.well-known/oauth-authorization-server`));
		eq(JSON.stringify(rootD), JSON.stringify(prefD), `auth meta copies equal ${host}`);
		eq((await request(mf, `${host}/.well-known/oauth-authorization-server`, { method: "POST" })).res.status, 405, `auth meta POST 405 ${host}`);
	}
	// Protected-resource metadata per host.
	for (const [host, p, resource, issuer] of [
		[MCP, "/.well-known/oauth-protected-resource/mcp", `${MCP}/mcp`, `${OLD}/o`],
		[MCP, "/.well-known/oauth-protected-resource", `${MCP}/mcp`, `${OLD}/o`],
		[OLD, "/.well-known/oauth-protected-resource", `${MCP}/mcp`, `${OLD}/o`],
		[OLD, "/.well-known/oauth-protected-resource/mcp", `${MCP}/mcp`, `${OLD}/o`],
		[NEW, "/.well-known/oauth-protected-resource", `${NEW}/mcp`, `${NEW}/o`],
		[NEW, "/.well-known/oauth-protected-resource/mcp", `${NEW}/mcp`, `${NEW}/o`],
	]) {
		const r = await request(mf, `${host}${p}`);
		eq(r.res.status, 200, `pr meta ${host}${p}`);
		const d = json(r);
		eq(d.resource, resource, `pr resource ${host}${p}`);
		eq(JSON.stringify(d.authorization_servers), JSON.stringify([issuer]), `pr issuer ${host}${p}`);
		ok(d.bearer_methods_supported.includes("header"), `bearer ${host}${p}`);
		ok(d.scopes_supported.includes("tasks"), `pr scopes ${host}${p}`);
		eq((await request(mf, `${host}${p}`, { method: "POST" })).res.status, 405, `pr POST 405 ${host}${p}`);
	}
	// Assetlinks on both main hosts, uppercase, same JSON, cache, 405.
	const alNew = await request(mf, `${NEW}/.well-known/assetlinks.json`);
	const alOld = await request(mf, `${OLD}/.well-known/assetlinks.json`);
	for (const r of [alNew, alOld]) {
		eq(r.res.status, 200, "assetlinks 200");
		eq(r.res.headers.get("content-type"), "application/json", "assetlinks ct");
		eq(r.res.headers.get("cache-control"), "public, max-age=3600", "assetlinks cache");
		const d = json(r);
		eq(d.length, 1, "assetlinks len");
		eq(JSON.stringify(d[0].relation), '["delegate_permission/common.handle_all_urls"]', "assetlinks relation");
		eq(d[0].target.package_name, "com.crowdersoup.vtodo", "assetlinks package");
		eq(JSON.stringify(d[0].target.sha256_cert_fingerprints), JSON.stringify([FP_UP]), "assetlinks fp");
	}
	eq(alNew.text, alOld.text, "assetlinks same both hosts");
	eq((await request(mf, `${NEW}/.well-known/assetlinks.json`, { method: "POST" })).res.status, 405, "assetlinks POST 405");
	// Static assets: bytes, cache, HEAD, both hosts, gzip, hashed name, Range, 416, 405.
	const cssBytes = fs.readFileSync(path.join(root, "static/app.css"));
	const cssNew = await request(mf, `${NEW}/static/app.css`);
	eq(cssNew.res.status, 200, "static css 200");
	eq(cssNew.res.headers.get("content-type"), 'text/css; charset="utf-8"', "static css type");
	eq(cssNew.res.headers.get("cache-control"), "max-age=60, public", "static css cache");
	eq(cssNew.res.headers.get("accept-ranges"), "bytes", "static css range hdr");
	ok(Buffer.from(cssNew.bytes).equals(cssBytes), "static css exact bytes");
	const cssOld = await request(mf, `${OLD}/static/app.css`);
	ok(Buffer.from(cssOld.bytes).equals(cssBytes), "static css old host");
	const head = await request(mf, `${NEW}/static/app.css`, { method: "HEAD" });
	eq(head.res.status, 200, "static HEAD");
	eq(head.bytes.length, 0, "static HEAD empty");
	eq(head.res.headers.get("content-length"), String(cssBytes.length), "static HEAD length");
	eq((await request(mf, `${NEW}/static/app.css`, { method: "POST" })).res.status, 405, "static POST 405");
	eq((await request(mf, `${NEW}/static/missing.css`)).res.status, 404, "static missing 404");
	// Compression is checked over the real HTTP front below, like a browser sees it.
	// Hashed alias from tools/static.mjs.
	const video = fs.readFileSync(path.join(root, "static/landing/blocked.mp4"));
	const { staticFiles, staticData } = await import(path.join(root, "build", "static.mjs"));
	ok(!!staticData && typeof staticData === "object", "static bytes live in one shared table");
	ok(!Object.values(staticFiles).some((e) => Object.hasOwn(e, "b")), "static metadata carries no inline bytes");
	const plainVideo = staticFiles["landing/blocked.mp4"];
	const hashedVideo = Object.keys(staticFiles).find((k) => staticFiles[k].n === "landing/blocked.mp4" && staticFiles[k].i === 1);
	ok(!!plainVideo && !!hashedVideo && plainVideo.k === staticFiles[hashedVideo].k, "plain and hashed video share one stored copy");
	if (staticData && plainVideo) ok(Buffer.from(staticData[plainVideo.k], "base64").equals(video), "stored video bytes are exact");
	const bundleBytes = fs.statSync(path.join(root, "build", "static.mjs")).size;
	ok(bundleBytes < 20_000_000, `static bundle holds each file once (${bundleBytes} bytes)`);
	const hashed = Object.keys(staticFiles).find((k) => staticFiles[k].n === "app.css" && staticFiles[k].i === 1);
	if (hashed) {
		const h = await request(mf, `${NEW}/static/${hashed}`);
		eq(h.res.status, 200, `static hashed ${hashed}`);
		eq(h.res.headers.get("cache-control"), "max-age=315360000, public, immutable", "static hashed cache");
		ok(Buffer.from(h.bytes).equals(Buffer.from(staticData[staticFiles[hashed].k], "base64")), "static hashed bytes");
	}
	if (hashedVideo) {
		const hvHead = await request(mf, `${NEW}/static/${hashedVideo}`, { method: "HEAD" });
		eq(hvHead.res.status, 200, "hashed video HEAD");
		eq(hvHead.res.headers.get("content-length"), String(video.length), "hashed video HEAD length");
		eq(hvHead.res.headers.get("content-type"), "video/mp4", "hashed video type");
		eq(hvHead.res.headers.get("cache-control"), "max-age=315360000, public, immutable", "hashed video cache");
		ok(hvHead.bytes.length === 0, "hashed video HEAD has no body");
		const hvRange = await request(mf, `${NEW}/static/${hashedVideo}`, { headers: { range: "bytes=10-59" } });
		eq(hvRange.res.status, 206, "hashed video range 206");
		eq(hvRange.res.headers.get("content-range"), `bytes 10-59/${video.length}`, "hashed video content-range");
		eq(hvRange.res.headers.get("content-length"), "50", "hashed video range length");
		ok(Buffer.from(hvRange.bytes).equals(video.subarray(10, 60)), "hashed video range bytes");
	}
	eq((await request(mf, `${NEW}/static/not-a-file.js`)).res.status, 404, "static missing html 404");
	const part = await request(mf, `${NEW}/static/landing/blocked.mp4`, { headers: { range: "bytes=0-99" } });
	eq(part.res.status, 206, "video range 206");
	eq(part.res.headers.get("content-range"), `bytes 0-99/${video.length}`, "video content-range");
	eq(part.res.headers.get("content-length"), "100", "video length 100");
	ok(Buffer.from(part.bytes).equals(video.subarray(0, 100)), "video range bytes");
	const suffix = await request(mf, `${NEW}/static/landing/blocked.mp4`, { headers: { range: "bytes=-10" } });
	eq(suffix.res.status, 206, "video suffix 206");
	ok(Buffer.from(suffix.bytes).equals(video.subarray(video.length - 10)), "video suffix bytes");
	eq((await request(mf, `${NEW}/static/landing/blocked.mp4`, { headers: { range: "bytes=999999999-" } })).res.status, 416, "video range 416");
	eq((await request(mf, `${MCP}/static/app.css`)).res.status, 404, "old mcp no static");
	// CSRF: host-scoped tokens and Origin.
	const tok = "A".repeat(32);
	const csrfOldOk = await request(mf, `${OLD}/_test/t03/csrf`, { method: "POST", headers: { origin: OLD, cookie: `__Host-csrftoken=${tok}`, "x-csrftoken": tok } });
	eq(csrfOldOk.res.status, 200, "csrf old own origin ok");
	const csrfNewOk = await request(mf, `${NEW}/_test/t03/csrf`, { method: "POST", headers: { origin: NEW, cookie: `__Host-csrftoken=${tok}`, "x-csrftoken": tok } });
	eq(csrfNewOk.res.status, 200, "csrf new own origin ok");
	const csrfCross = await request(mf, `${OLD}/_test/t03/csrf`, { method: "POST", headers: { origin: NEW, cookie: `__Host-csrftoken=${tok}`, "x-csrftoken": tok } });
	eq(csrfCross.res.status, 403, "csrf cross-host origin rejected");
	const csrfNoToken = await request(mf, `${NEW}/_test/t03/csrf`, { method: "POST", headers: { origin: NEW, cookie: "__Host-csrftoken=" + "B".repeat(32), "x-csrftoken": tok } });
	eq(csrfNoToken.res.status, 403, "csrf token mismatch rejected");
	const csrfNoOrigin = await request(mf, `${NEW}/_test/t03/csrf`, { method: "POST", headers: { cookie: `__Host-csrftoken=${tok}`, "x-csrftoken": tok } });
	eq(csrfNoOrigin.res.status, 403, "csrf missing origin rejected");
	// Login shell only at new host (old GET redirected above).
	const login = await request(mf, `${NEW}/login/`);
	eq(login.res.status, 200, "new login 200");
	ok(login.text.includes("Antigen"), "login mentions Antigen");
} finally { await mf.dispose(); }

// Empty fingerprint list: assetlinks 404 on both hosts.
const empty = await start({ https: true, env: { ANDROID_APP_LINK_FINGERPRINTS: " " } });
try {
	eq((await request(empty.mf, `${NEW}/.well-known/assetlinks.json`)).res.status, 404, "assetlinks 404 empty new");
	eq((await request(empty.mf, `${OLD}/.well-known/assetlinks.json`)).res.status, 404, "assetlinks 404 empty old");
} finally { await empty.mf.dispose(); }

// Real production compression path over HTTP, with LOADER_TESTING=0, as a browser sees it:
// every compressed page, script and style is gzip exactly once (never gzip inside gzip).
function httpGet(url, { method = "GET", headers = {} } = {}) {
	return new Promise((resolve, reject) => {
		const u = new URL(url);
		const req = http.request({ hostname: u.hostname, port: u.port, path: u.pathname + u.search, method, headers }, (res) => {
			const chunks = [];
			res.on("data", (c) => chunks.push(c));
			res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, raw: Buffer.concat(chunks) }));
		});
		req.on("error", reject);
		req.end();
	});
}
const real = await start({ port: 0, testing: "0", env: { SECRET_KEY: "compression-secret-key" } });
try {
	for (const [p, type, original] of [
		["/", "text/html", null],
		["/static/app.css", "text/css", fs.readFileSync(path.join(root, "static/app.css"))],
		["/static/app.js", "text/javascript", fs.readFileSync(path.join(root, "static/app.js"))],
	]) {
		const got = await httpGet(real.url + p, { headers: { "accept-encoding": "gzip" } });
		eq(got.status, 200, `real compression ${p} status`);
		ok((got.headers["content-type"] ?? "").startsWith(type), `real compression ${p} type ${got.headers["content-type"]}`);
		eq(got.headers["content-encoding"], "gzip", `real compression ${p} content-encoding`);
		ok((got.headers["vary"] ?? "").toLowerCase().includes("accept-encoding"), `real compression ${p} vary`);
		eq(got.headers["content-length"], String(got.raw.length), `real compression ${p} length`);
		let once;
		try { once = gunzipSync(got.raw); } catch (e) { ok(false, `real compression ${p} is gzip: ${e.message}`); continue; }
		ok(!(once.length > 2 && once[0] === 0x1f && once[1] === 0x8b), `real compression ${p} is one gzip layer only`);
		if (original) ok(once.equals(original), `real compression ${p} decodes to the file bytes`);
		else ok(once.toString("utf8").includes("<html"), `real compression ${p} decodes to the page HTML`);
	}
	const gzJson = await httpGet(real.url + "/.well-known/oauth-authorization-server", { headers: { "accept-encoding": "gzip" } });
	eq(gzJson.status, 200, "real compression JSON status");
	eq(gzJson.headers["content-encoding"], "gzip", "real compression JSON content-encoding");
	const gzJsonOnce = gunzipSync(gzJson.raw);
	ok(!(gzJsonOnce.length > 2 && gzJsonOnce[0] === 0x1f && gzJsonOnce[1] === 0x8b), "real compression JSON is one gzip layer only");
	eq(JSON.parse(gzJsonOnce.toString("utf8")).issuer, `${NEW}/o`, "real compression JSON decodes");
	const plain = await httpGet(real.url + "/static/app.css", { headers: { "accept-encoding": "identity" } });
	ok(!plain.headers["content-encoding"], "identity request has no gzip");
	ok(plain.raw.equals(fs.readFileSync(path.join(root, "static/app.css"))), "identity request has the exact bytes");
} finally { await real.mf.dispose(); }

console.log(`${checks} address checks, ${failed} failed`);
if (failed) process.exit(1);
