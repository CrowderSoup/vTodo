// Compares today's Django vTodo (throwaway Postgres) with the Blood port (Miniflare)
// by sending the same HTTP requests to both and comparing status, content type, JSON
// and (for reads after writes) the stored rows. Local only: made-up data, no production.
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { spawn, spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { gunzipSync } from "node:zlib";
import { Miniflare } from "miniflare";
import { manifest, offline, refused, root, start as startLocal } from "./local.mjs";

const dev = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(root, "..");
const py = path.join(repo, ".venv", "bin", "python");
const work = fs.mkdtempSync(path.join(os.tmpdir(), "vtodo-compare-"));
const pgName = `vtodo-compare-pg-${process.pid}-${crypto.randomBytes(3).toString("hex")}`;
const seed = { done: false };
const api = {};

const log = (s) => console.log(s);

function waitMemory() {
	for (;;) {
		const text = fs.readFileSync("/proc/meminfo", "utf8");
		const m = text.match(/^MemAvailable:\s+(\d+) kB/m);
		const avail = m ? Number(m[1]) / 1048576 : 0;
		if (avail >= 3) return;
		log(`waiting for 3 GB available (currently ${avail.toFixed(1)} GB)`);
		spawnSync("sleep", ["5"]);
	}
}

function freePort() {
	return new Promise((resolve, reject) => {
		const s = net.createServer();
		s.once("error", reject);
		s.listen(0, "127.0.0.1", () => {
			const p = s.address().port;
			s.close(() => resolve(p));
		});
	});
}

function run(cmd, args, opts = {}) {
	return spawnSync(cmd, args, { encoding: "utf8", ...opts });
}

function mustRun(cmd, args, opts = {}) {
	const r = run(cmd, args, opts);
	if (r.status !== 0) {
		throw new Error(`${cmd} ${args.join(" ")} failed (${r.status})\n${r.stdout ?? ""}\n${r.stderr ?? ""}`);
	}
	return r.stdout;
}

function buildPort() {
	const r = run("npx", ["artery", "build", "--debug"], {
		cwd: root, encoding: "utf8",
		env: { ...process.env, ARTERY_WASM_OPT: "0", PATH: `${process.env.HOME}/.blood/bin:${process.env.PATH}` },
	});
	if (r.status !== 0) throw new Error(`artery build failed:\n${r.stdout}\n${r.stderr}`);
}

const baseEnv = {
	SECRET_KEY: "compare-only-secret-key-not-production",
	INTEGRATIONS_ENCRYPTION_KEY: "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=",
	DEBUG: "0",
	ALLOWED_HOSTS: "localhost,127.0.0.1,testserver,todo.crowder.cloud,vtodo.crowdersoup.com",
	VTODO_API_URL: "https://todo.crowder.cloud",
	VTODO_MCP_PUBLIC_URL: "https://todo.crowder.cloud/mcp",
	// Google sign-in is configured on both sides; its certificates are stand-ins (nothing leaves).
	GOOGLE_CLIENT_ID: "compare-google-client",
	CSRF_TRUSTED_ORIGINS: "https://todo.crowder.cloud,https://vtodo.crowdersoup.com",
	DJANGO_SETTINGS_MODULE: "compare_settings",
	PYTHONPATH: `${dev}:${repo}`,
};

let containerStarted = false;
let djangoChild = null;
let djangoAsgiChild = null;
let mf = null;
let cleanupDone = false;

async function cleanup() {
	if (cleanupDone) return;
	cleanupDone = true;
	try { if (djangoChild) { djangoChild.kill("SIGTERM"); await new Promise((r) => { djangoChild.once("exit", r); setTimeout(r, 2000); }); } } catch {}
	try { if (djangoAsgiChild) { djangoAsgiChild.kill("SIGTERM"); await new Promise((r) => { djangoAsgiChild.once("exit", r); setTimeout(r, 2000); }); } } catch {}
	try { if (mf) await mf.dispose(); } catch {}
	try { if (vup.server) await new Promise((r) => vup.server.close(r)); } catch {}
	try { if (containerStarted) { run("docker", ["rm", "-f", "-v", pgName]); containerStarted = false; } } catch {}
	try { fs.rmSync(work, { recursive: true, force: true }); } catch {}
}

for (const sig of ["SIGINT", "SIGTERM"]) {
	process.on(sig, async () => { await cleanup(); process.exit(130); });
}
process.on("exit", () => {
	try { if (djangoChild) djangoChild.kill("SIGKILL"); } catch {}
	try { if (djangoAsgiChild) djangoAsgiChild.kill("SIGKILL"); } catch {}
	try { if (containerStarted) run("docker", ["rm", "-f", "-v", pgName]); } catch {}
});

async function startPostgres(pgPort) {
	if (!fs.existsSync(py)) throw new Error(`missing ${py}`);
	const image = run("docker", ["image", "inspect", "postgres:17"]);
	if (image.status !== 0) throw new Error("docker image postgres:17 is not available locally");
	const r = run("docker", [
		"run", "-d", "--rm", "--name", pgName, "--memory=512m", "--cpus=2",
		"-e", "POSTGRES_PASSWORD=compare", "-e", "POSTGRES_DB=vtodo",
		"-p", `127.0.0.1:${pgPort}:5432`, "postgres:17",
	]);
	if (r.status !== 0) throw new Error(`could not start Postgres: ${r.stderr}`);
	containerStarted = true;
	for (let i = 0; i < 90; i++) {
		if (run("docker", ["exec", pgName, "pg_isready", "-U", "postgres"]).status === 0) return;
		spawnSync("sleep", ["1"]);
	}
	throw new Error("throwaway Postgres did not become ready");
}

async function startDjango(port, env) {
	let err = "";
	const child = spawn(py, ["manage.py", "runserver", "--noreload", `127.0.0.1:${port}`], {
		cwd: repo, env: { ...process.env, ...env }, stdio: ["ignore", "ignore", "pipe"],
	});
	djangoChild = child;
	child.stderr.on("data", (d) => { err = (err + d.toString()).slice(-12000); api.djangoErr = err; });
	for (let i = 0; i < 90; i++) {
		if (child.exitCode !== null) throw new Error(`Django exited early (${child.exitCode}):\n${err}`);
		try {
			const res = await fetch(`http://127.0.0.1:${port}/up/`);
			if (res.status === 200) { await res.text(); return child; }
		} catch {}
		await new Promise((r) => setTimeout(r, 500));
	}
	throw new Error(`Django did not become ready:\n${err}`);
}

async function startDjangoAsgi(port, env) {
	let err = "";
	const child = spawn(py, ["-m", "uvicorn", "config.asgi:application", "--host", "127.0.0.1", "--port", String(port), "--log-level", "warning"], {
		cwd: repo, env: { ...process.env, ...env }, stdio: ["ignore", "ignore", "pipe"],
	});
	djangoAsgiChild = child;
	child.stderr.on("data", (d) => { err = (err + d.toString()).slice(-12000); api.asgiErr = err; });
	for (let i = 0; i < 120; i++) {
		if (child.exitCode !== null) throw new Error(`Django ASGI exited early (${child.exitCode}):\n${err}`);
		try {
			const res = await fetch(`http://127.0.0.1:${port}/up/`, { headers: { host: "todo.crowder.cloud" } });
			if (res.status === 200) { await res.text(); return child; }
		} catch {}
		await new Promise((r) => setTimeout(r, 500));
	}
	throw new Error(`Django ASGI did not become ready:\n${err}`);
}

async function startWorker(port) {
	mf = new Miniflare({
		port,
		host: "127.0.0.1",
		workers: [{
			dev: offline,
			config: {
				name: "vtodo-blood",
				compatibilityDate: "2026-12-22",
				manifest: manifest(),
				env: {
					LOADER_TOKEN: { type: "text", value: "test-loader-secret" },
					LOADER_TESTING: { type: "text", value: "1" },
					TEST_MODE: { type: "text", value: "1" },
					SECRET_KEY: { type: "text", value: baseEnv.SECRET_KEY },
					ANDROID_APP_LINK_FINGERPRINTS: { type: "text", value: "" },
					GOOGLE_CLIENT_ID: { type: "text", value: baseEnv.GOOGLE_CLIENT_ID },
					VTODO_PUBLIC_URL: { type: "text", value: "https://todo.crowder.cloud" },
					VUPLOAD_URL: { type: "text", value: "https://vupload.internal" },
					VUPLOAD_APP_KEY: { type: "text", value: "dev-vupload-key" },
					VUPLOAD_FAKE_URL: { type: "text", value: `http://127.0.0.1:${vup.port}` },
				},
				exports: { Data: { type: "durable-object", storage: "sqlite" } },
			},
		}],
	});
	for (let i = 0; i < 60; i++) {
		try {
			const res = await fetch(`http://127.0.0.1:${port}/up`);
			if (res.status === 200) { await res.text(); return; }
		} catch {}
		await new Promise((r) => setTimeout(r, 250));
	}
	throw new Error("Miniflare worker did not become ready");
}

// ── fake vUpload HTTP service shared by Django and the Worker ───────────────
const vup = { server: null, port: 0, files: new Map(), objects: new Map(), deletedOwners: [], down: false, downMode: "", delayMs: 0, ownerLimit: 1024 * 1024 * 1024, dropDelete: new Set(), dropComplete: new Set(), calls: [] };
function vupJson(res, status, body) {
	const data = Buffer.from(JSON.stringify(body));
	res.writeHead(status, { "content-type": "application/json", "content-length": String(data.length), "cache-control": "no-store" });
	res.end(data);
}
function vupErr(res, status, code, message) { vupJson(res, status, { error: { code, message } }); }
function vupRead(req) {
	return new Promise((resolve) => { const chunks = []; req.on("data", (c) => chunks.push(c)); req.on("end", () => resolve(Buffer.concat(chunks))); });
}
async function startFakeVUpload() {
	vup.server = http.createServer(async (req, res) => {
		if (vup.downMode === "close") { req.socket.destroy(); return; }
		if (vup.delayMs > 0) await new Promise((r) => setTimeout(r, vup.delayMs));
		const u = new URL(req.url, "http://127.0.0.1");
		if (u.pathname.startsWith("/bucket/vtodo/")) {
			const id = u.pathname.slice("/bucket/vtodo/".length);
			if (req.method === "GET" || req.method === "HEAD") {
				const obj = vup.objects.get(id);
				if (!obj) { vupJson(res, 404, { error: { code: "not_found", message: "no such object" } }); return; }
				const ct = obj.content_type || "application/octet-stream";
				res.writeHead(200, { "content-type": ct, "content-length": String(obj.data.length) });
				res.end(req.method === "HEAD" ? undefined : obj.data); return;
			}
			if (req.method !== "PUT") { vupJson(res, 405, {}); return; }
			const body = await vupRead(req);
			vup.objects.set(id, { data: body, content_type: req.headers["content-type"] ?? "" });
			res.writeHead(200, { "content-length": "0" }); res.end(); return;
		}
		if (vup.down) { vupErr(res, 503, "unavailable", "vUpload is down"); return; }
		if (vup.downMode === "503") { vupErr(res, 503, "unavailable", "vUpload is down"); return; }
		const auth = req.headers.authorization ?? "";
		if (auth !== "Bearer dev-vupload-key") { vupErr(res, 401, "unauthorized", "missing app key"); return; }
		const bodyBuf = await vupRead(req);
		let body = {};
		if (bodyBuf.length && req.method !== "DELETE") { try { body = JSON.parse(bodyBuf.toString("utf8")); } catch { vupErr(res, 400, "invalid_request", "invalid JSON body"); return; } }
		vup.calls.push({ method: req.method, path: u.pathname, body });
		const cleanName = (raw) => Array.from(String(raw ?? "").trim().replace(/[\x00-\x1f\x7f\u2028\u2029\ufffd]/g, "").replace(/[/\\]/g, "_")).slice(0, 255).join("");
		const normCt = (raw) => String(raw ?? "").split(";")[0].trim().toLowerCase();
		const fileOut = (f) => ({ id: f.id, owner: f.owner, filename: f.filename, content_type: f.content_type, size: f.size, status: f.status, created_at: f.created_at, completed_at: f.completed_at });
		if (req.method === "POST" && u.pathname === "/v1/uploads") {
			const owner = String(body.owner ?? "");
			const filename = cleanName(body.filename);
			const content_type = normCt(body.content_type);
			const size = Number(body.size);
			if (!/^[A-Za-z0-9:._@-]{1,200}$/.test(owner) || !filename || filename === "." || filename === ".." || !Number.isInteger(size) || size < 0) { vupErr(res, 400, "invalid_request", "bad upload request"); return; }
			let used = 0;
			for (const f of vup.files.values()) if (f.owner === owner) used += f.size;
			if (used + size > vup.ownerLimit) { vupErr(res, 409, "quota_exceeded", "limit"); return; }
			const id = crypto.randomUUID();
			const f = { id, owner, filename, content_type, size, status: "pending", created_at: "2026-01-01T00:00:00Z", completed_at: null };
			vup.files.set(id, f);
			vupJson(res, 201, { file: fileOut(f), upload_url: `http://127.0.0.1:${vup.port}/bucket/vtodo/${id}?sig=1`, upload_method: "PUT", upload_headers: { "Content-Type": content_type }, expires_at: "2026-01-01T00:15:00Z" });
			return;
		}
		const fm = /^\/v1\/files\/([^/]+)(\/complete|\/url)?$/.exec(u.pathname);
		if (fm) {
			const id = fm[1].toLowerCase();
			const f = vup.files.get(id);
			if (!f) { vupErr(res, 404, "not_found", "no such file"); return; }
			if (fm[2] === "/complete" && req.method === "POST") {
				if (f.status === "ready") { if (vup.dropComplete.has(id)) { vup.dropComplete.delete(id); req.socket.destroy(); return; } vupJson(res, 200, fileOut(f)); return; }
				const obj = vup.objects.get(id);
				if (!obj) { vupErr(res, 409, "upload_missing", "nothing uploaded"); return; }
				if (obj.data.length !== f.size || normCt(obj.content_type) !== f.content_type || obj.data.subarray(0, 2).toString("latin1") === "MZ") {
					vup.files.delete(id); vup.objects.delete(id);
					vupErr(res, 422, "upload_rejected", "mismatch"); return;
				}
				f.status = "ready"; f.completed_at = "2026-01-01T00:00:04Z";
				if (vup.dropComplete.has(id)) { vup.dropComplete.delete(id); req.socket.destroy(); return; }
				vupJson(res, 200, fileOut(f)); return;
			}
			if (!fm[2] && req.method === "GET") { vupJson(res, 200, fileOut(f)); return; }
			if (fm[2] === "/url" && req.method === "GET") {
				if (f.status !== "ready") { vupErr(res, 409, "not_ready", "pending"); return; }
				let disp = u.searchParams.get("disposition") || "attachment";
				const inlineOk = ["image/jpeg", "image/png", "image/webp", "image/gif"].includes(f.content_type);
				if (disp !== "inline" || !inlineOk) disp = "attachment";
				vupJson(res, 200, { url: `http://127.0.0.1:${vup.port}/bucket/vtodo/${id}?get=1&disposition=${disp}`, disposition: disp, expires_at: "2026-01-01T00:05:00Z" });
				return;
			}
			if (!fm[2] && req.method === "DELETE") {
				vup.files.delete(id); vup.objects.delete(id);
				if (vup.dropDelete.has(id)) { vup.dropDelete.delete(id); req.socket.destroy(); return; }
				res.writeHead(204, { "content-length": "0" }); res.end(); return;
			}
		}
		const om = /^\/v1\/owners\/([^/]+)(?:\/usage)?$/.exec(u.pathname);
		if (om && req.method === "DELETE" && !u.pathname.endsWith("/usage")) {
			const owner = om[1];
			let n = 0;
			for (const [id, f] of [...vup.files.entries()]) if (f.owner === owner) { vup.files.delete(id); vup.objects.delete(id); n++; }
			vup.deletedOwners.push(owner);
			vupJson(res, 200, { deleted: n }); return;
		}
		if (om && req.method === "GET" && u.pathname.endsWith("/usage")) {
			const owner = om[1]; let bytes = 0, files = 0;
			for (const f of vup.files.values()) if (f.owner === owner) { bytes += f.size; if (f.status === "ready") files++; }
			vupJson(res, 200, { bytes, files, limit_bytes: vup.ownerLimit }); return;
		}
		vupErr(res, 404, "not_found", "no such endpoint");
	});
	await new Promise((resolve) => vup.server.listen(0, "127.0.0.1", resolve));
	vup.port = vup.server.address().port;
}

// ── Request/compare plumbing ────────────────────────────────────────────────
const testStart = Date.now() / 1000;
let activeNow = testStart;
const ISO_RE = /\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.(\d+))?(Z|[+-]\d\d:\d\d)/g;

function normCurTime(v) {
	if (typeof v === "string") {
		return v.replace(ISO_RE, (m, frac, suffix) => {
			const t = Date.parse(m);
			if (!Number.isFinite(t)) return m;
			const sec = t / 1000;
			if (sec >= activeNow - 300 && sec <= activeNow + 90000) {
				const delta = Math.round(sec - activeNow);
				return delta === 0 ? `<now>${suffix}` : `<now${delta > 0 ? "+" : ""}${delta}>${suffix}`;
			}
			return m;
		});
	}
	if (Array.isArray(v)) return v.map(normCurTime);
	if (v && typeof v === "object") {
		const o = {};
		for (const k of Object.keys(v)) o[k] = normCurTime(v[k]);
		return o;
	}
	return v;
}

function nowToken(s) {
	const m = /^<now(?:([+-]\d+))?>/.exec(s);
	return m ? Number(m[1] ?? 0) : null;
}

function normUuids(v) {
	if (typeof v === "string") return v.replace(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi, "<uuid>");
	if (Array.isArray(v)) return v.map(normUuids);
	if (v && typeof v === "object") { const o = {}; for (const k of Object.keys(v)) o[k] = normUuids(v[k]); return o; }
	return v;
}

const NOW_TOLERANCE_SECONDS = 3;
function collectDiffs(a, b, p, out) {
	if (out.length >= 30) return;
	if (a === b) return;
	if (typeof a === "string" && typeof b === "string") {
		const na = nowToken(a), nb = nowToken(b);
		if (na !== null && nb !== null && Math.abs(na - nb) <= NOW_TOLERANCE_SECONDS && a.slice(a.indexOf(">") + 1) === b.slice(b.indexOf(">") + 1)) return;
		// strings that embed one <now+N> token (e.g. ClaimConflict messages)
		if (a.includes("<now") && b.includes("<now")) {
			const ta = [...a.matchAll(/<now(?:([+-]\d+))?>/g)];
			const tb = [...b.matchAll(/<now(?:([+-]\d+))?>/g)];
			if (ta.length === tb.length && ta.length > 0) {
				const strip = (s) => s.replace(/<now(?:[+-]\d+)?>/g, "<now>");
				if (strip(a) === strip(b)) {
					const numsA = ta.map((m) => Number(m[1] ?? 0)), numsB = tb.map((m) => Number(m[1] ?? 0));
					if (numsA.every((n, i) => Math.abs(n - numsB[i]) <= NOW_TOLERANCE_SECONDS)) return;
				}
			}
		}
	}
	if (typeof a !== typeof b || a === null || b === null || typeof a !== "object") {
		out.push({ path: p, django: a, worker: b });
		return;
	}
	if (Array.isArray(a) !== Array.isArray(b)) {
		out.push({ path: p, django: a, worker: b });
		return;
	}
	if (Array.isArray(a)) {
		if (a.length !== b.length) out.push({ path: p + ".length", django: a.length, worker: b.length });
		for (let i = 0; i < Math.max(a.length, b.length); i++) {
			if (i >= a.length || i >= b.length) out.push({ path: `${p}[${i}]`, django: a[i], worker: b[i] });
			else collectDiffs(a[i], b[i], `${p}[${i}]`, out);
		}
		return;
	}
	const ka = Object.keys(a), kb = Object.keys(b);
	if (JSON.stringify(ka) !== JSON.stringify(kb)) {
		out.push({ path: p + ".keys", django: ka, worker: kb });
	}
	const allKeys = [...ka];
	for (const k of kb) if (!allKeys.includes(k)) allKeys.push(k);
	for (const k of allKeys) {
		if (Object.prototype.hasOwnProperty.call(a, k) && Object.prototype.hasOwnProperty.call(b, k)) collectDiffs(a[k], b[k], p ? `${p}.${k}` : k, out);
		else out.push({ path: p ? `${p}.${k}` : k, django: a[k], worker: b[k] });
	}
}

function rawHttp(base, spec, headers, bodyStr, method) {
	return new Promise((resolve, reject) => {
		const u = new URL(base + spec.path);
		const h = { ...headers };
		if (bodyStr !== undefined) h["content-length"] = String(Buffer.byteLength(bodyStr));
		const req = http.request({ hostname: u.hostname, port: u.port, path: u.pathname + u.search, method, headers: h }, (res) => {
			const chunks = [];
			res.on("data", (c) => chunks.push(c));
			res.on("end", () => {
				const hdr = new Headers();
				for (const [k, v] of Object.entries(res.headers)) {
					if (v === undefined) continue;
					if (Array.isArray(v)) for (const x of v) hdr.append(k, x);
					else hdr.set(k, v);
				}
				const buf = Buffer.concat(chunks);
				resolve({ status: res.statusCode ?? 0, headers: hdr, arrayBuffer: async () => buf });
			});
		});
		req.on("error", reject);
		if (bodyStr !== undefined) req.write(bodyStr);
		req.end();
	});
}

async function send(base, spec, side) {
	const headers = {};
	const opts = { method: spec.method ?? "GET", headers, redirect: "manual" };
	if (spec.headers) for (const [k, v] of Object.entries(spec.headers)) headers[k.toLowerCase()] = v;
	const cred = spec.auth;
	if (cred) {
		if (cred.kind === "token") headers.authorization = `Token ${cred.value}`;
		else if (cred.kind === "bearer") headers.authorization = `Bearer ${cred.value}`;
		else if (cred.kind === "session") {
			if (side === "django") {
				headers.cookie = `sessionid=${cred.django}${spec.cookie ? "; " + spec.cookie : ""}`;
				headers["x-csrftoken"] = "comparecsrftoken0123456789abcdef";
				const c = headers.cookie;
				headers.cookie = `csrftoken=comparecsrftoken0123456789abcdef; ${c}`;
				headers.origin = "https://todo.crowder.cloud";
				headers.referer = "https://todo.crowder.cloud/";
			} else {
				headers.cookie = `__Host-sessionid=${cred.port}; __Host-csrftoken=comparecsrftoken0123456789abcdef${spec.cookie ? "; " + spec.cookie : ""}`;
				headers["x-csrftoken"] = "comparecsrftoken0123456789abcdef";
				headers.origin = "https://todo.crowder.cloud";
			}
		} else if (cred.kind === "rawcookie") {
			headers.cookie = side === "django" ? cred.django : cred.port;
		}
	}
	if (side === "worker") {
		const sec = Math.floor(activeNow);
		headers["x-vtodo-now"] = String(sec);
		headers["x-vtodo-now-iso"] = new Date(sec * 1000).toISOString().replace(".000Z", "Z");
	}
	let bodyStr;
	let bodyBuf;
	if (spec.multipart !== undefined) {
		const boundary = "----vtodoCompareBoundary7MA4YWxkTrZu0gW";
		const chunks = [];
		for (const [k, v] of Object.entries(spec.multipart.fields ?? {})) {
			if (v === undefined) continue;
			chunks.push(Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="${k}"\r\n\r\n${v}\r\n`));
		}
		for (const f of spec.multipart.files ?? []) {
			chunks.push(Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="${f.name}"; filename="${f.filename}"\r\nContent-Type: ${f.contentType ?? "application/octet-stream"}\r\n\r\n`));
			chunks.push(Buffer.isBuffer(f.data) ? f.data : Buffer.from(f.data, f.encoding ?? "utf8"));
			chunks.push(Buffer.from("\r\n"));
		}
		chunks.push(Buffer.from(`--${boundary}--\r\n`));
		bodyBuf = Buffer.concat(chunks);
		headers["content-type"] = `multipart/form-data; boundary=${boundary}`;
		opts.body = bodyBuf;
	} else if (spec.form !== undefined) {
		headers["content-type"] = "application/x-www-form-urlencoded";
		bodyStr = new URLSearchParams(spec.form).toString();
		opts.body = bodyStr;
	} else if (spec.body !== undefined) {
		if (typeof spec.body === "string") {
			bodyStr = spec.body;
		} else {
			if (!headers["content-type"]) headers["content-type"] = "application/json";
			bodyStr = JSON.stringify(spec.body);
		}
		opts.body = bodyStr;
	}
	let res;
	if (side === "django") {
		headers.host = "todo.crowder.cloud";
		headers["x-forwarded-proto"] = "https";
		res = await rawHttp(base, spec, headers, bodyBuf ?? bodyStr, opts.method);
	} else {
		res = await fetch(base + spec.path, opts);
	}
	let raw = Buffer.from(await res.arrayBuffer());
	for (let i = 0; i < 3 && raw.length > 2 && raw[0] === 0x1f && raw[1] === 0x8b; i++) {
		try { raw = gunzipSync(raw); } catch { break; }
	}
	let text;
	try {
		text = raw.toString("utf8");
	} catch { text = ""; }
	let json = null;
	try { json = JSON.parse(text); } catch {}
	return {
		status: res.status,
		contentType: res.headers.get("content-type") ?? "",
		location: res.headers.get("location") ?? "",
		allow: res.headers.get("allow") ?? "",
		wwwAuth: res.headers.get("www-authenticate") ?? "",
		cacheControl: res.headers.get("cache-control") ?? "",
		pragma: res.headers.get("pragma") ?? "",
		retryAfter: res.headers.get("retry-after") ?? "",
		text,
		json,
		headers: res.headers,
	};
}

const groups = [];
// Differences that are asked for by owner decisions (RULES.md / ADDRESSES.md / port/BUGS.md).
// Every entry must match at least one real difference or the run fails.
const allowed = [];
function allow(groupName, label, reason, reasonRef) {
	allowed.push({ group: groupName, label, reason, reasonRef, used: 0 });
}
const notBuilt = [
	"web board/list/my-work/calendar/settings/workspaces/projects/admin-panel pages and HTMX partials (T19-T22)",
	"waitlist, landing, assetlinks, static files (T03/T22; separate dev/check_t03.mjs covers T03)",
	"calendar/web reschedule POST /calendar/tasks/<id>/reschedule/ and web task forms (T20)",
	"GET/POST /o/applications/* management UI (dropped by owner decision; 404 in port)",
];

function group(name) {
	const g = { name, cases: 0, diffs: 0, allowedDiffs: 0, details: [] };
	groups.push(g);
	return g;
}

function matchAllowed(groupName, label) {
	for (const a of allowed) {
		if (a.group === groupName && (a.label === label || (a.label.endsWith("*") && label.startsWith(a.label.slice(0, -1))))) {
			a.used++;
			return a;
		}
	}
	return null;
}

async function compare(g, label, spec, opts = {}) {
	const dSpec = typeof spec === "function" ? spec("django") : spec;
	const wSpec = typeof spec === "function" ? spec("worker") : spec;
	const asgi = dSpec.asgi === true || wSpec.asgi === true;
	const dBase = `http://127.0.0.1:${asgi ? api.djangoAsgiPort : api.djangoPort}`;
	const wBase = `http://127.0.0.1:${api.workerPort}`;
	activeNow = Date.now() / 1000;
	const [d, w] = await Promise.all([send(dBase, dSpec, "django"), send(wBase, wSpec, "worker")]);
	g.cases++;
	if (process.env.TRACE) log(`TRACE ${g.name} ${label}: django=${d.status} ${d.text.slice(0, 160)} | worker=${w.status} ${w.text.slice(0, 160)}`);
	if (d.status >= 500 && process.env.TRACE) log(`DJANGO STDERR tail:\n${(api.djangoErr ?? "").slice(-2500)}`);
	const diffs = [];
	if (d.status !== w.status) diffs.push({ path: "status", django: d.status, worker: w.status });
	if ((opts.checkContentType ?? true) && d.contentType !== w.contentType) diffs.push({ path: "content-type", django: d.contentType, worker: w.contentType });
	for (const h of ["location", "allow", "www-authenticate", "cache-control", "pragma", "retry-after"]) {
		const key = { location: "location", allow: "allow", "www-authenticate": "wwwAuth", "cache-control": "cacheControl", pragma: "pragma", "retry-after": "retryAfter" }[h];
		const dv = opts.norm ? opts.norm(normCurTime(d[key])) : normCurTime(d[key]);
		const wv = opts.norm ? opts.norm(normCurTime(w[key])) : normCurTime(w[key]);
		if (dv !== wv) diffs.push({ path: h, django: dv, worker: wv });
	}
	const djInput = opts.mapD ? opts.mapD(d.json) : d.json;
	const wjInput = opts.mapW ? opts.mapW(w.json) : w.json;
	const dj0 = normCurTime(opts.norm ? opts.norm(djInput) : djInput);
	const wj0 = normCurTime(opts.norm ? opts.norm(wjInput) : wjInput);
	if (dj0 !== null || wj0 !== null) {
		collectDiffs(dj0, wj0, "json", diffs);
		if ((dj0 === null) !== (wj0 === null)) diffs.push({ path: "body-preview", django: d.text.slice(0, 300), worker: w.text.slice(0, 300) });
	} else {
		const bothHtml = d.contentType.startsWith("text/html") && w.contentType.startsWith("text/html");
		if (!bothHtml || opts.checkHtml) {
			const dtInput = opts.mapDText ? opts.mapDText(d.text) : d.text;
			const wtInput = opts.mapWText ? opts.mapWText(w.text) : w.text;
			const dt0 = normCurTime(opts.norm ? opts.norm(dtInput) : dtInput);
			const wt0 = normCurTime(opts.norm ? opts.norm(wtInput) : wtInput);
			if (dt0 !== wt0) diffs.push({ path: "text", django: dt0.slice(0, 500), worker: wt0.slice(0, 500) });
		}
	}
	if (diffs.length) {
		const al = matchAllowed(g.name, label);
		if (al) {
			g.allowedDiffs++;
			if (g.allowedDiffs <= 10) log(`ALLOWED DIFF [${g.name}] ${label}: ${al.reasonRef} (${al.reason})`);
		} else {
			g.diffs++;
			g.details.push({ label, spec: { method: dSpec.method ?? "GET", path: dSpec.path }, diffs });
			if (g.diffs <= (process.env.FULL_DIFF ? 500 : 30)) {
				log(`DIFF [${g.name}] ${label} ${dSpec.method ?? "GET"} ${dSpec.path}`);
				for (const x of diffs.slice(0, 12)) log(`  ${x.path}: django=${JSON.stringify(x.django)} worker=${JSON.stringify(x.worker)}`);
			}
		}
	}
	return { d, w, dSpec, wSpec };
}

async function readAfter(g, label, spec, res, opts = {}) {
	const id = res.d?.json?.id ?? res.w?.json?.id;
	if (!id) return;
	const base = { auth: spec.auth, headers: spec.headers };
	await compare(g, `${label} -> read`, { ...base, path: `/api/v1/tasks/${id}/` });
	if (opts.activity !== false) await compare(g, `${label} -> activity`, { ...base, path: `/api/v1/tasks/${id}/activity/` });
	if (opts.list) {
		const listHeaders = { ...(spec.headers ?? {}) };
		await compare(g, `${label} -> list`, { ...base, headers: listHeaders, path: "/api/v1/tasks/" });
	}
}

async function writeAndRead(g, label, spec, opts = {}) {
	const res = await compare(g, label, spec);
	await readAfter(g, label, spec, res, opts);
	return res;
}

const TABLE_SKIP = new Set(["django_session", "request_receipts", "auth_account_links"]);
function normTableValue(v) {
	if (typeof v === "string") {
		if (v.startsWith("0 unreachable:")) return "0 unreachable:<network>";
		if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(v)) return "<uuid>";
		const ts = /^(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d+)?)(Z|[+-]\d\d:\d\d)?$/.exec(v);
		if (ts) {
			const t = Date.parse(ts[1].replace(" ", "T") + (ts[2] ?? "Z"));
			if (Number.isFinite(t)) {
				const sec = t / 1000;
				if (sec >= testStart - 600 && sec <= testStart + 86400) return "<now>";
				let base = v.replace(" ", "T").replace(/\.0+(?=(Z|[+-]\d\d:\d\d)?$)/, "");
				if (!base.endsWith("Z") && !/[+-]\d\d:\d\d$/.test(base)) base += "Z";
				return base;
			}
		}
		if ((v.startsWith("{") || v.startsWith("["))) {
			try {
				const canon = (x) => Array.isArray(x) ? x.map(canon) : (x && typeof x === "object" ? Object.fromEntries(Object.keys(x).sort().map((k) => [k, canon(x[k])])) : x);
				return JSON.stringify(canon(JSON.parse(v)));
			} catch {}
		}
		return v;
	}
	if (Array.isArray(v)) return v.map(normTableValue);
	if (v && typeof v === "object") {
		const o = {};
		for (const k of Object.keys(v).sort()) o[k] = normTableValue(v[k]);
		return o;
	}
	return v;
}
async function compareTables(label) {
	const dir = fs.mkdtempSync(path.join(work, "live-"));
	try {
		mustRun(py, [path.join(root, "move", "export.py"), "--out", dir], { cwd: repo, env: api.env, encoding: "utf8" });
		const man = JSON.parse(fs.readFileSync(path.join(dir, "manifest.json"), "utf8"));
		let diffs = 0;
		let checked = 0;
		for (const t of man.tables) {
			if (TABLE_SKIP.has(t.name)) continue;
			const file = path.join(dir, "tables", `${t.name}.jsonl`);
			const lines = fs.existsSync(file) ? fs.readFileSync(file, "utf8").split("\n").filter(Boolean) : [];
			const dRows = lines.map((line) => {
				const vals = JSON.parse(line);
				const obj = {};
				for (let i = 0; i < t.columns.length; i++) obj[t.columns[i]] = normTableValue(vals[i]);
				return JSON.stringify(obj);
			});
			let res;
			for (let attempt = 0; attempt < 4; attempt++) {
				try {
					res = await fetch(`http://127.0.0.1:${api.workerPort}/_test/domain`, {
						method: "POST",
						headers: { "x-loader-token": "test-loader-secret", "content-type": "application/json" },
						body: JSON.stringify({ op: "t01_test_dump", args: JSON.stringify({ table: t.name }) }),
					});
					break;
				} catch (err) {
					if (attempt === 3) throw new Error(`worker table dump ${t.name} fetch failed on port ${api.workerPort}: ${err.message} cause=${err.cause?.message ?? err.cause}`);
					await new Promise((r) => setTimeout(r, 100 * (attempt + 1)));
				}
			}
			if (!res.ok) throw new Error(`worker table dump ${t.name} failed: ${res.status} ${(await res.text()).slice(0, 200)}`);
			let wBuf = Buffer.from(await res.arrayBuffer());
			for (let i = 0; i < 3 && wBuf.length > 2 && wBuf[0] === 0x1f && wBuf[1] === 0x8b; i++) {
				try { wBuf = gunzipSync(wBuf); } catch { break; }
			}
			const wRaw = JSON.parse(wBuf.toString("utf8"));
			const wRows = (Array.isArray(wRaw) ? wRaw : []).map((row) => {
				const obj = {};
				for (const c of t.columns) obj[c] = normTableValue(row[c]);
				return JSON.stringify(obj);
			});
			dRows.sort();
			wRows.sort();
			checked++;
			if (JSON.stringify(dRows) !== JSON.stringify(wRows)) {
				diffs++;
				const onlyD = dRows.filter((r) => !wRows.includes(r));
				const onlyW = wRows.filter((r) => !dRows.includes(r));
				log(`TABLE DIFF [${label}] ${t.name}: django=${dRows.length} worker=${wRows.length}`);
				log(`  only django (up to 3): ${onlyD.slice(0, 3).map((x) => x.slice(0, 300)).join("\n    ")}`);
				log(`  only worker (up to 3): ${onlyW.slice(0, 3).map((x) => x.slice(0, 300)).join("\n    ")}`);
			}
		}
		if (diffs > 0) throw new Error(`${label}: ${diffs} table(s) differ`);
		log(`TABLES OK [${label}]: ${checked} tables match`);
	} finally {
		fs.rmSync(dir, { recursive: true, force: true });
	}
}

function makeAuth(user, kind = "api") {
	const u = seed.users[user];
	if (kind === "none") return undefined;
	if (kind === "session") return { kind: "session", django: u.session.django, port: u.session.port };
	if (kind === "token" || kind === "api") return { kind: "token", value: u.api };
	if (kind === "device") return { kind: "token", value: u.device };
	if (kind === "oauth") return { kind: "bearer", value: u.oauth };
	if (kind === "oauth_expired") return { kind: "bearer", value: u.oauth_expired };
	if (kind === "oauth_device") return { kind: "bearer", value: u.oauth_device };
	if (kind === "oauth_wrong_scope") return { kind: "bearer", value: u.oauth_wrong_scope };
	if (kind === "oauth_wrong_resource") return { kind: "bearer", value: u.oauth_wrong_resource };
	throw new Error(`unknown auth kind ${kind}`);
}

async function runFilters() {
	const g = group("filters");
	const owner = makeAuth("owner", "api");
	const shared = { "x-workspace-id": "14" };
	const qpath = (params) => {
		const parts = [];
		for (const [k, v] of params) parts.push(`${encodeURIComponent(k)}=${encodeURIComponent(v)}`);
		return "/api/v1/tasks/" + (parts.length ? "?" + parts.join("&") : "");
	};
	const get = (label, params, extra = {}) => compare(g, label, {
		path: qpath(params), auth: "auth" in extra ? extra.auth : owner, headers: extra.headers ?? shared,
	});
	const base = "/api/v1/tasks/";
	const cases = [
		["no filters", []],
		["empty project", [["project", ""]]],
		["project inbox", [["project", "inbox"]]],
		["project INBOX spaced", [["project", "  InBoX  "]]],
		["project 30", [["project", "30"]]],
		["project 30 spaced", [["project", " 30 "]]],
		["project 31 archived", [["project", "31"]]],
		["project 32 other ws", [["project", "32"]]],
		["project 33 other ws", [["project", "33"]]],
		["project 0", [["project", "0"]]],
		["project 9999", [["project", "9999"]]],
		["project negative", [["project", "-1"]]],
		["project text", [["project", "abc"]]],
		["project repeated", [["project", "30"], ["project", "inbox"]]],
		["assignee me", [["assignee", "me"]]],
		["assignee ME spaced", [["assignee", " Me "]]],
		["assignee none", [["assignee", "none"]]],
		["assignee 1", [["assignee", "1"]]],
		["assignee 2", [["assignee", "2"]]],
		["assignee 5 agent", [["assignee", "5"]]],
		["assignee 4 outsider", [["assignee", "4"]]],
		["assignee 9999", [["assignee", "9999"]]],
		["assignee negative", [["assignee", "-1"]]],
		["assignee text", [["assignee", "abc"]]],
		["assignee repeated", [["assignee", "me"], ["assignee", "none"]]],
		["claimable 1", [["claimable", "1"]]],
		["claimable true", [["claimable", "true"]]],
		["claimable True wrong case", [["claimable", "True"]]],
		["claimable 0", [["claimable", "0"]]],
		["claimable spaced", [["claimable", " true "]]],
		["open 1", [["open", "1"]]],
		["open true", [["open", "true"]]],
		["open True wrong case", [["open", "True"]]],
		["open 0", [["open", "0"]]],
		["open yes", [["open", "yes"]]],
		["status todo", [["status", "todo"]]],
		["status done", [["status", "done"]]],
		["status backlog", [["status", "backlog"]]],
		["status in_progress", [["status", "in_progress"]]],
		["status empty", [["status", ""]]],
		["status missing", [["status", "none"]]],
		["status case", [["status", "TODO"]]],
		["tags home", [["tags", "home"]]],
		["tags urgent", [["tags", "urgent"]]],
		["tags both", [["tags", "home"], ["tags", "urgent"]]],
		["tags comma in one", [["tags", "home,urgent"]]],
		["tags empty", [["tags", ""]]],
		["tags spaced", [["tags", " home "]]],
		["tags missing", [["tags", "nope"]]],
		["exclude_tags home", [["exclude_tags", "home"]]],
		["exclude_tags repeat", [["exclude_tags", "home"], ["exclude_tags", "held"]]],
		["exclude_tags comma", [["exclude_tags", "home,held"]]],
		["exclude_tags empty", [["exclude_tags", ""]]],
		["field Priority Critical", [["field", "Priority=Critical"]]],
		["field Priority critical", [["field", "Priority=critical"]]],
		["field Priority option id", [["field", "Priority=opt-critical"]]],
		["field Priority Normal", [["field", "Priority=Normal"]]],
		["field Priority missing", [["field", "Priority="]]],
		["field Priority bogus", [["field", "Priority=Bogus"]]],
		["field id form", [["field", "10=Critical"]]],
		["field key form", [["field", "f10=Critical"]]],
		["field Size M", [["field", "Size=M"]]],
		["field Waiting on Member", [["field", "Waiting on=Member"]]],
		["field Waiting on id", [["field", "Waiting on=2"]]],
		["field Waiting on missing", [["field", "Waiting on="]]],
		["field Score 3.5", [["field", "Score=3.5"]]],
		["field Score 3.50", [["field", "Score=3.50"]]],
		["field Score whole", [["field", "Score=3"]]],
		["field Score bad", [["field", "Score=abc"]]],
		["field Flag yes", [["field", "Flag=yes"]]],
		["field Flag no", [["field", "Flag=no"]]],
		["field Flag true", [["field", "Flag=TRUE"]]],
		["field Flag maybe", [["field", "Flag=maybe"]]],
		["field When date", [["field", "When=2026-02-01"]]],
		["field When bad", [["field", "When=2026-02-30"]]],
		["field Notes hello", [["field", "Notes=hello"]]],
		["field Notes missing", [["field", "Notes="]]],
		["field Notes equals", [["field", "Notes=a=b"]]],
		["field unknown", [["field", "NoSuch=x"]]],
		["field no equals", [["field", "Priority"]]],
		["field empty spec", [["field", ""]]],
		["field repeat AND", [["field", "Priority=Critical"], ["field", "Size=M"]]],
		["field repeat conflict", [["field", "Priority=Critical"], ["field", "Priority=Normal"]]],
		["combined project tags assignee open", [["project", "30"], ["tags", "home"], ["assignee", "me"], ["open", "true"]]],
		["combined inbox claimable open status", [["project", "inbox"], ["claimable", "1"], ["open", "1"], ["status", "todo"]]],
		["combined exclude and field", [["exclude_tags", "home"], ["field", "Priority=Normal"]]],
		["combined claimable open tags", [["claimable", "true"], ["open", "true"], ["tags", "urgent"]]],
		["combined project inbox assignee none", [["project", "inbox"], ["assignee", "none"]]],
		["search q ignored", [["q", "milk"]]],
		["search search ignored", [["search", "milk"]]],
		["ordering ignored", [["ordering", "-created_at"]]],
		["order_by ignored", [["order_by", "title"]]],
		["page ignored", [["page", "2"]]],
		["page size ignored", [["page_size", "2"]]],
		["limit offset ignored", [["limit", "2"], ["offset", "1"]]],
		["format ignored", [["format", "json"]]],
	];
	for (const [label, params] of cases) await get(label, params);

	// no query trailing slash / no slash
	await compare(g, "list query trailing slash", { path: "/api/v1/tasks/?project=30", auth: owner, headers: shared });
	await compare(g, "list no slash query", { path: "/api/v1/tasks?project=30", auth: owner, headers: shared });

	// auth matrix with a filter
	for (const [label, auth, headers] of [
		["member api", makeAuth("member", "api"), shared],
		["member session", makeAuth("member", "session"), shared],
		["viewer api", makeAuth("viewer", "api"), shared],
		["viewer session", makeAuth("viewer", "session"), shared],
		["agent api", makeAuth("owner-agent", "api"), shared],
		["agent device", makeAuth("owner-agent", "device"), shared],
		["agent session", makeAuth("owner-agent", "session"), shared],
		["owner device", makeAuth("owner", "device"), shared],
		["owner oauth", makeAuth("owner", "oauth"), shared],
		["owner device oauth", makeAuth("owner", "oauth_device"), shared],
		["outsider api", makeAuth("outsider", "api"), shared],
		["outsider session", makeAuth("outsider", "session"), shared],
		["outsider personal", makeAuth("outsider", "api"), undefined],
		["no auth", undefined, shared],
		["expired oauth", makeAuth("owner", "oauth_expired"), shared],
		["wrong scope oauth", makeAuth("owner", "oauth_wrong_scope"), shared],
		["personal default", owner, undefined],
		["owner header 10", owner, { "x-workspace-id": "10" }],
		["owner header bad", owner, { "x-workspace-id": "abc" }],
		["owner header 9999", owner, { "x-workspace-id": "9999" }],
	]) {
		await compare(g, `auth ${label}`, { path: "/api/v1/tasks/?project=inbox&open=true", auth, headers });
		await compare(g, `auth ${label} bad project`, { path: "/api/v1/tasks/?project=abc", auth, headers });
		await compare(g, `auth ${label} bad field`, { path: "/api/v1/tasks/?field=NoSuch%3Dx", auth, headers });
	}

	// accents, emoji and long values in filters: create via API first then read both sides
	const special = await compare(g, "make unicode task", {
		method: "POST", path: base, auth: owner, headers: shared,
		body: { title: "Café 🚀 " + "é".repeat(30), notes: "naïve", tags: ["café", "🚀", "x".repeat(120)], custom_fields: { Notes: "é" + "z".repeat(600) } },
	});
	if (special.d?.json?.id) {
		for (const [label, params] of [
			["unicode tags", [["tags", "café"]]],
			["emoji tags", [["tags", "🚀"]]],
			["long tag", [["tags", "x".repeat(120)]]],
			["unicode field text prefix", [["field", "Notes=é" + "z".repeat(499)]]],
			["unicode field text full", [["field", "Notes=é" + "z".repeat(600)]]],
			["unicode exclude", [["exclude_tags", "café"]]],
		]) await get(label, params);
		const id = special.d.json.id;
		await compare(g, "cleanup unicode task", { method: "DELETE", path: `${base}${id}/`, auth: owner, headers: shared });
	}
	await compareTables("filters");
}

async function runReorder() {
	const g = group("reorder");
	const owner = makeAuth("owner", "api");
	const shared = { "x-workspace-id": "14" };
	const path = "/api/v1/tasks/reorder/";
	const post = (label, body, extra = {}) => compare(g, label, {
		method: "POST", path, auth: "auth" in extra ? extra.auth : owner,
		headers: extra.headers ?? shared, body,
	});
	const list = (label) => compare(g, label, { path: "/api/v1/tasks/", auth: owner, headers: shared });
	allow("reorder", "non-int element*", "reorder validates list[int] and returns 400 instead of DB error/no-op", "port/BUGS.md #12");
	// wrong types / missing body before changing anything
	await post("missing body", undefined);
	await post("empty object", {});
	await post("order null", { order: null });
	await post("order string", { order: "100,101" });
	await post("order number", { order: 100 });
	await post("order object", { order: { "100": 0 } });
	await post("order empty list", { order: [] });
	await post("order wrong field", { ids: [100, 101] });
	await compare(g, "reorder GET", { path, auth: owner, headers: shared });
	await compare(g, "reorder PUT", { method: "PUT", path, auth: owner, headers: shared, body: { order: [100] } });
	// auth and workspace matrix
	for (const [label, auth, headers] of [
		["viewer api", makeAuth("viewer", "api"), shared],
		["viewer session", makeAuth("viewer", "session"), shared],
		["member api", makeAuth("member", "api"), shared],
		["member session", makeAuth("member", "session"), shared],
		["agent api", makeAuth("owner-agent", "api"), shared],
		["owner session", makeAuth("owner", "session"), shared],
		["owner oauth", makeAuth("owner", "oauth"), shared],
		["owner device oauth", makeAuth("owner", "oauth_device"), shared],
		["outsider api", makeAuth("outsider", "api"), shared],
		["outsider session", makeAuth("outsider", "session"), shared],
		["no auth", undefined, shared],
		["expired oauth", makeAuth("owner", "oauth_expired"), shared],
		["wrong scope", makeAuth("owner", "oauth_wrong_scope"), shared],
		["bad workspace", owner, { "x-workspace-id": "abc" }],
		["missing workspace", owner, { "x-workspace-id": "9999" }],
		["other workspace", owner, { "x-workspace-id": "10" }],
	]) {
		await post(`auth ${label}`, { order: [100] }, { auth, headers });
	}
	// valid reorder: subset, duplicates, invisible tasks and cross-workspace ids ignored
	await post("reorder subset", { order: [103, 100, 102, 108, 999999] });
	await list("list after subset");
	await compare(g, "task 100 after reorder", { path: "/api/v1/tasks/100/", auth: owner, headers: shared });
	await compare(g, "task 103 after reorder", { path: "/api/v1/tasks/103/", auth: owner, headers: shared });
	await post("reorder duplicate", { order: [101, 100, 101] });
	await list("list after duplicate");
	await post("reorder restore", { order: [100, 101, 102, 103, 104, 105, 106, 107] });
	await list("list after restore");
	// acentos/emoji unaffected: reorder still 204
	await post("non-int element unicode string", { order: ["Café 🚀"] });
	await post("non-int element numeric strings", { order: ["100", "103"] });
	await list("list after numeric strings");
	await post("restore after numeric strings", { order: [100, 101, 102, 103, 104, 105, 106, 107] });
	await list("list final");
	// non-integer elements (BUGS #12: port validates 400)
	for (const [label, order] of [
		["non-int element abc", [100, "abc"]],
		["non-int element float", [100.5, 101]],
		["non-int element bool", [true, false]],
		["non-int element null", [100, null]],
		["non-int element object", [100, {}]],
	]) await post(label, { order });
	await list("list after invalid elements");
	await compareTables("reorder");
}


function tzWallParts(epochSec, zone) {
	const dt = new Date(Math.floor(epochSec) * 1000);
	const parts = new Intl.DateTimeFormat("en-CA", {
		timeZone: zone, hour12: false, year: "numeric", month: "2-digit", day: "2-digit",
		hour: "2-digit", minute: "2-digit", second: "2-digit",
	}).formatToParts(dt);
	const get = (t) => Number(parts.find((p) => p.type === t).value);
	let hour = get("hour"); if (hour === 24) hour = 0;
	return { y: get("year"), mo: get("month"), d: get("day"), h: hour, mi: get("minute"), s: get("second") };
}
function wallToUtcEpoch(zone, y, mo, d, h, mi, s) {
	const target = Date.UTC(y, mo - 1, d, h, mi, s) / 1000;
	let guess = target;
	for (let i = 0; i < 4; i++) {
		const p = tzWallParts(guess, zone);
		const asUtc = Date.UTC(p.y, p.mo - 1, p.d, p.h, p.mi, p.s) / 1000;
		guess += target - asUtc;
	}
	return guess;
}
const pad2 = (n) => String(n).padStart(2, "0");
function fmtIcsUtc(epochSec) {
	const d = new Date(Math.floor(epochSec) * 1000);
	return `${d.getUTCFullYear()}${pad2(d.getUTCMonth() + 1)}${pad2(d.getUTCDate())}T${pad2(d.getUTCHours())}${pad2(d.getUTCMinutes())}${pad2(d.getUTCSeconds())}Z`;
}
function mapJsonTimesToLocal(j, zone) {
	if (Array.isArray(j)) return j.map((x) => mapJsonTimesToLocal(x, zone));
	if (j && typeof j === "object") {
		const o = {};
		for (const [k, v] of Object.entries(j)) o[k] = mapJsonTimesToLocal(v, zone);
		if (typeof o.due_date === "string" && typeof o.due_time === "string" && o.due_time.length >= 8) {
			const [y, mo, d] = o.due_date.split("-").map(Number);
			const [h, mi, s] = o.due_time.slice(0, 8).split(":").map(Number);
			const f = /\.(\d+)/.exec(o.due_time)?.[1] ?? "";
			const epoch = wallToUtcEpoch("UTC", y, mo, d, h, mi, s);
			const p = tzWallParts(epoch, zone);
			o.due_date = `${p.y}-${pad2(p.mo)}-${pad2(p.d)}`;
			o.due_time = `${pad2(p.h)}:${pad2(p.mi)}:${pad2(p.s)}${f ? "." + f : ""}`;
		}
		return o;
	}
	return j;
}
function normIcsNow(text) {
	if (typeof text !== "string") return text;
	return text.replace(/(DTSTAMP|COMPLETED|CREATED):(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z/g, (m, name, y, mo, d, h, mi, s) => {
		const sec = Date.UTC(+y, +mo - 1, +d, +h, +mi, +s) / 1000;
		if (sec >= activeNow - 300 && sec <= activeNow + 90000) return `${name}:<now>Z`;
		return m;
	});
}
function normIcsRandomUids(text) {
	if (typeof text !== "string") return text;
	return text.replace(/(^|\r\n)UID:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?=\r\n)/g, "$1UID:<uuid>");
}
function normIcsTimed(text) {
	if (typeof text !== "string") return text;
	const unfolded = text.replace(/\r\n /g, "");
	const lines = unfolded.split(/\r\n|\n/).map((line) => {
		let m = /^(DUE|DTSTART)(;TZID=[^:]+)?(:(\d{8}T\d{6}Z?))$/.exec(line);
		if (m) return `${m[1]}:<timed>`;
		m = /^(DTSTAMP|COMPLETED):(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z$/.exec(line);
		if (m) {
			const sec = Date.UTC(+m[2], +m[3] - 1, +m[4], +m[5], +m[6], +m[7]) / 1000;
			if (sec >= activeNow - 300 && sec <= activeNow + 90000) return `${m[1]}:<now>Z`;
		}
		return line;
	});
	return lines.join("\n");
}
function makeIcs(...todos) {
	return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//EN\r\n" +
		todos.map((t) => `BEGIN:VTODO\r\n${t}\r\nEND:VTODO\r\n`).join("") + "END:VCALENDAR\r\n";
}

async function runExport() {
	const g = group("export");
	allow("export", "raw timed shared*", "timed DUE/DTSTART use TZID in the caller's zone (local due_time)", "RULES.md: vTodo time of day is the person's local time everywhere");
	const owner = makeAuth("owner", "api");
	const shared = { "x-workspace-id": "14" };
	const optsTimed = { norm: normIcsTimed };
	const optsNow = { norm: normIcsNow };
	// exact byte-for-byte exports without due_time tasks
	await compare(g, "owner personal", { path: "/api/v1/tasks/export/", auth: owner }, optsNow);
	await compare(g, "member personal", { path: "/api/v1/tasks/export/", auth: makeAuth("member", "api") }, optsNow);
	await compare(g, "viewer personal", { path: "/api/v1/tasks/export/", auth: makeAuth("viewer", "api") }, optsNow);
	await compare(g, "outsider personal", { path: "/api/v1/tasks/export/", auth: makeAuth("outsider", "api") }, optsNow);
	// shared workspace has timed tasks: normalize intentional local TZID lines to UTC
	const ownerExport = await compare(g, "shared owner token", { path: "/api/v1/tasks/export/", auth: owner, headers: shared }, optsTimed);
	if (ownerExport.w?.text && !ownerExport.w.text.includes("DUE;TZID=America/Denver:20260115T091530")) throw new Error("owner export lacks Denver TZID wall due time");
	if (ownerExport.w?.text && !ownerExport.w.text.includes("DTSTART;TZID=America/Denver:20260105T080000")) throw new Error("owner export lacks Denver TZID DTSTART");
	const memberExport = await compare(g, "shared member token", { path: "/api/v1/tasks/export/", auth: makeAuth("member", "api"), headers: shared }, optsTimed);
	if (memberExport.w?.text && !memberExport.w.text.includes("DUE;TZID=Europe/Berlin:20260115T091530")) throw new Error("member export lacks Berlin TZID wall due time");
	await compare(g, "shared viewer token", { path: "/api/v1/tasks/export/", auth: makeAuth("viewer", "api"), headers: shared }, optsTimed);
	await compare(g, "shared owner session", { path: "/api/v1/tasks/export/", auth: makeAuth("owner", "session"), headers: shared }, optsTimed);
	await compare(g, "shared member session", { path: "/api/v1/tasks/export/", auth: makeAuth("member", "session"), headers: shared }, optsTimed);
	await compare(g, "shared viewer session", { path: "/api/v1/tasks/export/", auth: makeAuth("viewer", "session"), headers: shared }, optsTimed);
	await compare(g, "shared agent api", { path: "/api/v1/tasks/export/", auth: makeAuth("owner-agent", "api"), headers: shared }, optsTimed);
	await compare(g, "shared owner oauth", { path: "/api/v1/tasks/export/", auth: makeAuth("owner", "oauth"), headers: shared }, optsTimed);
	await compare(g, "shared device oauth", { path: "/api/v1/tasks/export/", auth: makeAuth("owner", "oauth_device"), headers: shared }, optsTimed);
	await compare(g, "shared owner device token", { path: "/api/v1/tasks/export/", auth: makeAuth("owner", "device"), headers: shared }, optsTimed);
	// raw timed export (intentional difference: port emits TZID local wall, Django UTC)
	await compare(g, "raw timed shared owner", { path: "/api/v1/tasks/export/", auth: owner, headers: shared });
	// errors and auth matrix
	for (const [label, auth, headers] of [
		["outsider shared", makeAuth("outsider", "api"), shared],
		["outsider session shared", makeAuth("outsider", "session"), shared],
		["no auth", undefined, shared],
		["bad workspace", owner, { "x-workspace-id": "abc" }],
		["missing workspace", owner, { "x-workspace-id": "9999" }],
		["expired oauth", makeAuth("owner", "oauth_expired"), shared],
		["wrong scope", makeAuth("owner", "oauth_wrong_scope"), shared],
		["wrong resource", makeAuth("owner", "oauth_wrong_resource"), shared],
		["other personal", owner, { "x-workspace-id": "10" }],
	]) {
		await compare(g, `auth ${label}`, { path: "/api/v1/tasks/export/", auth, headers }, optsTimed);
	}
	await compare(g, "export POST", { method: "POST", path: "/api/v1/tasks/export/", auth: owner, headers: shared });
	await compare(g, "export PUT", { method: "PUT", path: "/api/v1/tasks/export/", auth: owner, headers: shared });
	await compare(g, "export no slash", { path: "/api/v1/tasks/export", auth: owner, headers: shared });
	await compareTables("export");
}

async function runImport() {
	const g = group("import");
	allow("import", "raw local list*", "imported timed tasks store importer local wall due_date/due_time", "RULES.md: vTodo time of day is the person's local time everywhere");
	const owner = makeAuth("owner", "api");
	const viewer = makeAuth("viewer", "api");
	const member = makeAuth("member", "api");
	const shared = { "x-workspace-id": "14" };
	const imp = "/api/v1/tasks/import/";
	const postJson = (label, body, extra = {}, opts = {}) => compare(g, label, {
		method: "POST", path: imp, auth: "auth" in extra ? extra.auth : viewer,
		headers: "headers" in extra ? extra.headers : undefined, body,
	}, opts);
	const postMulti = (label, multipart, extra = {}, opts = {}) => compare(g, label, {
		method: "POST", path: imp, auth: "auth" in extra ? extra.auth : viewer,
		headers: "headers" in extra ? extra.headers : undefined, multipart,
	}, opts);
	const listOwnerPersonal = (label, extra = {}) => compare(g, label, {
		path: "/api/v1/tasks/", auth: owner, ...extra,
	});
	const listViewerPersonal = (label) => compare(g, label, { path: "/api/v1/tasks/", auth: viewer });

	// auth / workspace / method matrix (dry_run true so nothing writes on shared)
	const tiny = makeIcs("UID:auth-test\r\nSUMMARY:Auth");
	for (const [label, auth, headers] of [
		["member shared dry", member, shared],
		["agent shared dry", makeAuth("owner-agent", "api"), shared],
		["owner session shared dry", makeAuth("owner", "session"), shared],
		["owner oauth shared dry", makeAuth("owner", "oauth"), shared],
		["owner device oauth shared dry", makeAuth("owner", "oauth_device"), shared],
		["owner device token shared dry", makeAuth("owner", "device"), shared],
		["viewer session shared dry", makeAuth("viewer", "session"), shared],
		["viewer shared", makeAuth("viewer", "api"), shared],
		["viewer session shared", makeAuth("viewer", "session"), shared],
		["outsider shared", makeAuth("outsider", "api"), shared],
		["outsider session shared", makeAuth("outsider", "session"), shared],
		["no auth", undefined, shared],
		["expired oauth", makeAuth("owner", "oauth_expired"), shared],
		["wrong scope", makeAuth("owner", "oauth_wrong_scope"), shared],
		["bad workspace", owner, { "x-workspace-id": "abc" }],
		["missing workspace", owner, { "x-workspace-id": "9999" }],
	]) {
		await postJson(`auth ${label}`, { ics: tiny, dry_run: true }, { auth, headers });
	}
	// permissions run before body errors
	await postJson("viewer shared missing body", {}, { auth: makeAuth("viewer", "api"), headers: shared });
	await postJson("outsider shared missing body", {}, { auth: makeAuth("outsider", "api"), headers: shared });
	await postJson("no auth missing body", {}, { auth: undefined, headers: shared });
	await compare(g, "import GET", { path: imp, auth: viewer });
	await compare(g, "import PUT", { method: "PUT", path: imp, auth: viewer, body: { ics: tiny } });

	// bad bodies
	await postJson("missing body", {});
	await postJson("empty ics", { ics: "" });
	await postJson("blank ics", { ics: "   \n" });
	await postJson("null ics", { ics: null });
	await postJson("number ics", { ics: 123 });
	await postJson("list ics", { ics: [] });
	await postJson("object ics", { ics: {} });
	await postJson("bool ics", { ics: true });
	await postJson("not calendar", { ics: "hello" });
	await postJson("calendar no todos", { ics: "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n" });
	await postJson("calendar events only", { ics: "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:x\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n" });
	await postJson("malformed json", "{", { headers: { "content-type": "application/json" } });
	await compare(g, "import text plain", {
		method: "POST", path: imp, auth: viewer,
		headers: { "content-type": "text/plain" }, body: tiny,
	});
	await listViewerPersonal("viewer personal unchanged after bad bodies");

	// dry run then apply a varied file in viewer's UTC personal workspace (timezone exact)
	const varied = makeIcs(
		"UID:imp-1\r\nSUMMARY:Imported plain\r\nDESCRIPTION:One\\nTwo\r\nCATEGORIES:home,errands\r\nDUE;VALUE=DATE:20261120\r\nSTATUS:NEEDS-ACTION",
		"UID:imp-2\r\nSUMMARY:Timed task\r\nDUE:20261121T143000Z\r\nX-VTODO-DURATION:PT1H30M\r\nX-VTODO-ARCHIVED:TRUE",
		"UID:imp-3\r\nSUMMARY:Recurring due\r\nDTSTART;VALUE=DATE:20261122\r\nDUE;VALUE=DATE:20261122\r\nRRULE:FREQ=WEEKLY;INTERVAL=2",
		"UID:imp-4\r\nSUMMARY:Recurring completion\r\nDUE:20261123T090000Z\r\nRRULE:FREQ=DAILY;INTERVAL=3\r\nX-VTODO-RECUR-FROM:COMPLETION",
		"UID:imp-5\r\nSUMMARY:Completed imported\r\nSTATUS:COMPLETED\r\nCOMPLETED:20261110T081500Z\r\nRRULE:FREQ=DAILY",
		"UID:imp-6\r\nSUMMARY:Unsupported rule\r\nRRULE:FREQ=WEEKLY;BYDAY=MO,WE",
		"UID:imp-7\r\nSUMMARY:Count rule\r\nRRULE:FREQ=DAILY;COUNT=5",
		"SUMMARY:No uid task\r\nCATEGORIES:a,b,a",
		"UID:imp-dup\r\nSUMMARY:First dup",
		"UID:imp-dup\r\nSUMMARY:Second dup",
		"UID:imp-8\r\nRECURRENCE-ID:20261120T090000Z\r\nSUMMARY:Override",
		"UID:imp-9\r\nSUMMARY:\r\nSTATUS:CANCELLED",
		"UID:imp-10\r\nSUMMARY:" + "y".repeat(600) + "\r\nDUE;TZID=America/New_York:20261120T090000",
		"UID:imp-11\r\nSUMMARY:Bad due\r\nDUE:20261340T999999Z\r\nCREATED:20261101T020304Z",
		"UID:imp-12\r\nSUMMARY:Escapes\r\nDESCRIPTION:a\\,b\\;c\\\\d\\ne",
		"UID:imp-13\r\nSUMMARY:Unknown zone\r\nDUE;TZID=Nowhere/Land:20261120T090000",
		"UID:imp-14\r\nSUMMARY:Fixed offset style\r\nDUE;TZID=/mozilla.org/20050126_1/America/New_York:20261120T090000",
	);
	const expectTitles = ["Imported plain", "Timed task"];
	await postJson("varied dry run", { ics: varied, dry_run: true });
	await listViewerPersonal("viewer list after dry run");
	await postJson("varied apply", { ics: varied });
	const listAfter = await compare(g, "viewer list after apply", { path: "/api/v1/tasks/", auth: viewer });
	const allAfter = listAfter.d?.json ?? [];
	for (const title of expectTitles) {
		const t = allAfter.find((x) => x.title === title);
		if (t) {
			await compare(g, `detail ${title}`, { path: `/api/v1/tasks/${t.id}/`, auth: viewer });
			await compare(g, `activity ${title}`, { path: `/api/v1/tasks/${t.id}/activity/`, auth: viewer });
		}
	}
	const found = (title) => allAfter.find((x) => x.title === title);
	for (const title of ["Timed task", "Recurring due", "Recurring completion", "Completed imported", "Unsupported rule", "Count rule", "No uid task", "First dup", "Override", "Untitled task", "Escapes", "Unknown zone", "Fixed offset style"]) {
		const t = allAfter.find((x) => x.title === title || (title === "Untitled task" && x.title === "Untitled task"));
		if (t) await compare(g, `activity ${title}`, { path: `/api/v1/tasks/${t.id}/activity/`, auth: viewer });
	}
	// reimport same file changes nothing
	await postJson("varied reimport", { ics: varied });
	await listViewerPersonal("viewer list after reimport");

	// updates: title, tags, dates, duration, archive, completion/reopen, recurrence
	const imp1 = found("Imported plain");
	const imp2 = found("Timed task");
	const imp3 = found("Recurring due");
	const imp5 = found("Completed imported");
	if (imp1 && imp2 && imp3 && imp5) {
		const upd = makeIcs(
			"UID:imp-1\r\nSUMMARY:Imported plain v2\r\nDESCRIPTION:changed\\nline\r\nCATEGORIES:work\r\nDUE;VALUE=DATE:20261201\r\nSTATUS:NEEDS-ACTION",
			"UID:imp-2\r\nSUMMARY:Timed task\r\nDUE:20261121T150000Z\r\nX-VTODO-DURATION:PT45M\r\nSTATUS:NEEDS-ACTION",
			"UID:imp-3\r\nSUMMARY:Recurring due\r\nDUE;VALUE=DATE:20261122\r\nRRULE:FREQ=WEEKLY;INTERVAL=4",
			"UID:imp-5\r\nSUMMARY:Completed imported\r\nSTATUS:NEEDS-ACTION",
		);
		await postJson("update dry run", { ics: upd, dry_run: "true" });
		await postJson("update apply", { ics: upd });
		await listViewerPersonal("viewer list after updates");
		for (const [label, t] of [["imp1", imp1], ["imp2", imp2], ["imp3", imp3], ["imp5", imp5]]) {
			await compare(g, `update ${label} detail`, { path: `/api/v1/tasks/${t.id}/`, auth: viewer });
			await compare(g, `update ${label} activity`, { path: `/api/v1/tasks/${t.id}/activity/`, auth: viewer });
		}
		// complete / reopen imported tasks
		const comp = makeIcs(
			"UID:imp-1\r\nSUMMARY:Imported plain v2\r\nDESCRIPTION:changed\\nline\r\nCATEGORIES:work\r\nDUE;VALUE=DATE:20261201\r\nSTATUS:COMPLETED\r\nCOMPLETED:20261202T101112Z",
			"UID:imp-5\r\nSUMMARY:Completed imported\r\nSTATUS:COMPLETED\r\nCOMPLETED:20261111T000000Z",
		);
		await postJson("complete apply", { ics: comp });
		for (const [label, t] of [["imp1", imp1], ["imp5", imp5]]) {
			await compare(g, `complete ${label} detail`, { path: `/api/v1/tasks/${t.id}/`, auth: viewer });
			await compare(g, `complete ${label} activity`, { path: `/api/v1/tasks/${t.id}/activity/`, auth: viewer });
		}
		// roundtrip export of viewer personal workspace (exact for UTC)
		await compare(g, "viewer export after import", { path: "/api/v1/tasks/export/", auth: viewer }, { norm: (t) => normIcsRandomUids(normIcsNow(t)) });
	}

	// multipart upload with BOM and unicode filename
	const bom = "\uFEFF" + makeIcs("UID:multi-1\r\nSUMMARY:Multipart task\r\nDUE;VALUE=DATE:20261225");
	await postMulti("multipart dry run", { fields: { dry_run: "true" }, files: [{ name: "file", filename: "tâches 🚀.ics", contentType: "text/calendar", data: bom }] });
	await postMulti("multipart apply", { fields: {}, files: [{ name: "file", filename: "tâches 🚀.ics", contentType: "text/calendar", data: bom }] });
	await postMulti("multipart form ics dry", { fields: { ics: tiny, dry_run: "1" }, files: [] });
	await postMulti("multipart missing file", { fields: { dry_run: "true" }, files: [] });
	// broken multipart uploads
	const tooBig = "BEGIN:VCALENDAR\r\n" + "x".repeat(2 * 1024 * 1024) + "\r\nEND:VCALENDAR\r\n";
	await postMulti("multipart too big", { fields: {}, files: [{ name: "file", filename: "big.ics", contentType: "text/calendar", data: tooBig }] });
	await postMulti("multipart invalid utf8", { fields: {}, files: [{ name: "file", filename: "bad.ics", contentType: "text/calendar", data: Buffer.from([0x42, 0x45, 0x47, 0x49, 0x4e, 0x3a, 0xff, 0xfe]) }] });
	await postMulti("multipart non calendar", { fields: {}, files: [{ name: "file", filename: "notes.txt", contentType: "text/plain", data: "hello" }] });
	await postJson("ics too big json", { ics: "BEGIN:VCALENDAR\r\n" + "x".repeat(2 * 1024 * 1024) + "\r\nEND:VCALENDAR\r\n" });
	await listViewerPersonal("viewer list after broken multipart");

	// owner local conversion (America/Denver), including roundtrip export normalized to UTC
	const localIcs = makeIcs(
		"UID:loc-1\r\nSUMMARY:Local TZID\r\nDUE;TZID=America/Denver:20261120T090000",
		"UID:loc-2\r\nSUMMARY:Local UTC input\r\nDUE:20261120T160000Z",
		"UID:loc-3\r\nSUMMARY:Local floating\r\nDUE:20261120T090000",
		"UID:loc-4\r\nSUMMARY:Local New York TZID\r\nDUE;TZID=America/New_York:20261120T090000",
		"UID:loc-5\r\nSUMMARY:Local summer\r\nDUE;TZID=America/Denver:20260715T090000",
	);
	await postJson("local owner dry run", { ics: localIcs, dry_run: true }, { auth: owner, headers: {} });
	await postJson("local owner apply", { ics: localIcs }, { auth: owner, headers: {} });
	await compare(g, "raw local list owner", { path: "/api/v1/tasks/", auth: owner });
	const listLocal = await compare(g, "local list owner mapped", { path: "/api/v1/tasks/", auth: owner }, { mapD: (j) => mapJsonTimesToLocal(j, "America/Denver") });
	const localTasks = listLocal.d?.json ?? [];
	for (const t of localTasks.filter((x) => x.title.startsWith("Local "))) {
		await compare(g, `local detail ${t.title}`, { path: `/api/v1/tasks/${t.id}/`, auth: owner }, { mapD: (j) => mapJsonTimesToLocal(j, "America/Denver") });
		await compare(g, `local activity ${t.title}`, { path: `/api/v1/tasks/${t.id}/activity/`, auth: owner });
	}
	await compare(g, "local owner export roundtrip", { path: "/api/v1/tasks/export/", auth: owner }, { norm: normIcsTimed });
	for (const t of localTasks.filter((x) => x.title.startsWith("Local "))) {
		await compare(g, `cleanup ${t.title}`, { method: "DELETE", path: `/api/v1/tasks/${t.id}/`, auth: owner });
	}

	// same UID in another workspace creates separately and is matched within that workspace
	const cross = makeIcs("UID:imp-1\r\nSUMMARY:Cross workspace copy\r\nDUE;VALUE=DATE:20261203");
	await postJson("cross workspace dry", { ics: cross, dry_run: true }, { auth: owner, headers: {} });
	await postJson("cross workspace apply", { ics: cross }, { auth: owner, headers: {} });
	await compare(g, "owner personal list after cross", { path: "/api/v1/tasks/", auth: owner }, { mapD: (j) => mapJsonTimesToLocal(j, "America/Denver") });
	await postJson("cross workspace update", { ics: makeIcs("UID:imp-1\r\nSUMMARY:Cross workspace changed\r\nDUE;VALUE=DATE:20261204") }, { auth: owner, headers: {} });
	const ownerCross = await compare(g, "owner personal list after cross update", { path: "/api/v1/tasks/", auth: owner }, { mapD: (j) => mapJsonTimesToLocal(j, "America/Denver") });
	const crossTask = (ownerCross.d?.json ?? []).find((x) => x.title === "Cross workspace changed");
	if (crossTask) await compare(g, "cleanup cross workspace task", { method: "DELETE", path: `/api/v1/tasks/${crossTask.id}/`, auth: owner });
	await listViewerPersonal("viewer list unchanged by cross workspace");

	// large file dry run and apply a subset
	const many = [];
	for (let i = 0; i < 1500; i++) {
		many.push(`UID:bulk-${i}\r\nSUMMARY:Bulk task ${i}\r\nDUE;VALUE=DATE:202701${pad2((i % 28) + 1)}`);
	}
	await postJson("large dry run", { ics: makeIcs(...many), dry_run: true });
	await postJson("large apply", { ics: makeIcs(...many.slice(0, 100)) });
	const bigList = await listViewerPersonal("viewer list after large apply");
	const bulk = (bigList.d?.json ?? []).filter((x) => x.title.startsWith("Bulk task "));
	if (bulk.length > 0) {
		await compare(g, "bulk last detail", { path: `/api/v1/tasks/${bulk[bulk.length - 1].id}/`, auth: viewer });
	}
	// half-valid: valid prefix then broken calendar -> nothing imported
	await postJson("half valid no end", { ics: "BEGIN:VCALENDAR\r\nBEGIN:VTODO\r\nUID:broken\r\nSUMMARY:Broken" });
	await listViewerPersonal("viewer list unchanged after half valid");
	await compareTables("import");
}

async function runComments() {
	const g = group("comments");
	const owner = makeAuth("owner", "api");
	const member = makeAuth("member", "api");
	const viewer = makeAuth("viewer", "api");
	const shared = { "x-workspace-id": "14" };
	// read seeded comment on task 100
	const readCases = [
		["seeded owner", owner, shared, "/api/v1/tasks/100/comments/"],
		["seeded member", member, shared, "/api/v1/tasks/100/comments/"],
		["seeded viewer", viewer, shared, "/api/v1/tasks/100/comments/"],
		["seeded agent", makeAuth("owner-agent", "api"), shared, "/api/v1/tasks/100/comments/"],
		["seeded owner session", makeAuth("owner", "session"), shared, "/api/v1/tasks/100/comments/"],
		["seeded member session", makeAuth("member", "session"), shared, "/api/v1/tasks/100/comments/"],
		["seeded owner oauth", makeAuth("owner", "oauth"), shared, "/api/v1/tasks/100/comments/"],
		["seeded device oauth", makeAuth("owner", "oauth_device"), shared, "/api/v1/tasks/100/comments/"],
		["seeded owner device token", makeAuth("owner", "device"), shared, "/api/v1/tasks/100/comments/"],
		["seeded outsider", makeAuth("outsider", "api"), shared, "/api/v1/tasks/100/comments/"],
		["seeded no auth", undefined, shared, "/api/v1/tasks/100/comments/"],
		["seeded expired oauth", makeAuth("owner", "oauth_expired"), shared, "/api/v1/tasks/100/comments/"],
		["seeded wrong scope", makeAuth("owner", "oauth_wrong_scope"), shared, "/api/v1/tasks/100/comments/"],
		["seeded bad workspace", owner, { "x-workspace-id": "abc" }, "/api/v1/tasks/100/comments/"],
		["seeded missing workspace", owner, { "x-workspace-id": "9999" }, "/api/v1/tasks/100/comments/"],
		["seeded personal", owner, {}, "/api/v1/tasks/100/comments/"],
		["empty comments", owner, shared, "/api/v1/tasks/101/comments/"],
		["missing task", owner, shared, "/api/v1/tasks/999999/comments/"],
		["non numeric task", owner, shared, "/api/v1/tasks/abc/comments/"],
	];
	for (const [label, auth, headers, path] of readCases) await compare(g, label, { path, auth, headers });
	for (const m of ["PUT", "PATCH", "DELETE"]) {
		await compare(g, `comments ${m}`, { method: m, path: "/api/v1/tasks/100/comments/", auth: owner, headers: shared });
	}
	// dedicated task in shared workspace
	const made = await compare(g, "make task", { method: "POST", path: "/api/v1/tasks/", auth: owner, headers: shared, body: { title: "Comment task" } });
	const tid = made.d?.json?.id ?? made.w?.json?.id;
	const cpath = `/api/v1/tasks/${tid}/comments/`;
	const post = (label, spec) => compare(g, label, {
		method: "POST", path: spec.path ?? cpath,
		auth: "auth" in spec ? spec.auth : owner, headers: spec.headers ?? shared,
		...(spec.body !== undefined ? { body: spec.body } : {}),
		...(spec.form !== undefined ? { form: spec.form } : {}),
		...(spec.multipart !== undefined ? { multipart: spec.multipart } : {}),
		...(spec.raw !== undefined ? { body: spec.raw } : {}),
		...(spec.ctype ? { headers: { ...(spec.headers ?? shared), "content-type": spec.ctype } } : {}),
	});
	const readTask = async (label) => {
		await compare(g, `${label} list`, { path: cpath, auth: owner, headers: shared });
		await compare(g, `${label} activity`, { path: `/api/v1/tasks/${tid}/activity/`, auth: owner, headers: shared });
	};
	await post("create owner", { body: { body: "Hello comment" } });
	await readTask("after owner create");
	await post("create member", { auth: member, body: { body: "Member says 👋 café" } });
	await readTask("after member create");
	// auth and roles for create
	for (const [label, auth, headers] of [
		["viewer create", viewer, shared],
		["viewer session create", makeAuth("viewer", "session"), shared],
		["outsider create", makeAuth("outsider", "api"), shared],
		["no auth create", undefined, shared],
		["expired create", makeAuth("owner", "oauth_expired"), shared],
		["wrong scope create", makeAuth("owner", "oauth_wrong_scope"), shared],
		["agent create", makeAuth("owner-agent", "api"), shared],
		["owner session create", makeAuth("owner", "session"), shared],
		["owner oauth create", makeAuth("owner", "oauth"), shared],
		["device oauth create", makeAuth("owner", "oauth_device"), shared],
		["owner device create", makeAuth("owner", "device"), shared],
	]) {
		await post(`create ${label}`, { auth, headers, body: { body: `Role ${label}` } });
	}
	// bad bodies and wrong types
	for (const [label, body] of [
		["missing body", {}],
		["empty body", { body: "" }],
		["blank body", { body: "   \n\t " }],
		["null body", { body: null }],
		["number zero", { body: 0 }],
		["number one", { body: 1 }],
		["float body", { body: 1.5 }],
		["bool false", { body: false }],
		["bool true", { body: true }],
		["empty list", { body: [] }],
		["list body", { body: ["x"] }],
		["empty object", { body: {} }],
		["object body", { body: { a: 1 } }],
		["author ignored", { body: "Author test", author: 2 }],
		["task ignored", { body: "Task test", task: 999 }],
		["extra ignored", { body: "Extra test", whatever: 1 }],
		["padded body", { body: "  padded comment  " }],
		["newlines", { body: "line1\r\nline2\nline3" }],
		["long unicode", { body: "é🚀" + " x".repeat(2000) }],
	]) await post(`body ${label}`, { body });
	await readTask("after body tests");
	// form and multipart bodies
	await compare(g, "form body", { method: "POST", path: cpath, auth: owner, headers: shared, form: { body: "Form comment" } });
	await post("multipart body field", { multipart: { fields: { body: "Multipart field comment" }, files: [] } });
	await post("multipart file attachments off", { multipart: { fields: { body: "with file" }, files: [{ name: "files", filename: "a.txt", contentType: "text/plain", data: "hi" }] } });
	await post("multipart file no body", { multipart: { fields: {}, files: [{ name: "files", filename: "a.txt", contentType: "text/plain", data: "hi" }] } });
	await post("multipart other file ignored", { multipart: { fields: { body: "other file" }, files: [{ name: "other", filename: "a.txt", contentType: "text/plain", data: "hi" }] } });
	for (const [label, body] of [
		["file_ids empty list", { body: "f1", file_ids: [] }],
		["file_ids empty strings", { body: "f2", file_ids: ["", " , "] }],
		["file_ids one", { body: "f3", file_ids: ["abc"] }],
		["file_ids string", { body: "f4", file_ids: "a,b" }],
		["file_ids comma string", { body: "f5", file_ids: "a,b" }],
		["file_ids many", { body: "f6", file_ids: ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k"] }],
		["file_ids only no body", { file_ids: ["abc"] }],
		["file_ids null", { body: "f7", file_ids: null }],
		["file_ids blank string", { body: "f8", file_ids: " , " }],
	]) await post(`body ${label}`, { body });
	await compare(g, "form file_ids", { method: "POST", path: cpath, auth: owner, headers: shared, form: { body: "ff", file_ids: "a,b" } });
	await compare(g, "form file_ids empty", { method: "POST", path: cpath, auth: owner, headers: shared, form: { body: "ff2", file_ids: "" } });
	await readTask("after form body tests");
	await compare(g, "comments root GET", { path: "/api/v1/comments/", auth: owner, headers: shared });
	await compare(g, "comments root DELETE", { method: "DELETE", path: "/api/v1/comments/", auth: owner, headers: shared });
	// detail comment methods and errors
	const commentList = await compare(g, "comment list before deletes", { path: cpath, auth: owner, headers: shared });
	const comments = commentList.d?.json ?? [];
	for (const m of ["GET", "POST", "PUT", "PATCH"]) {
		if (comments[0]) await compare(g, `comment detail ${m}`, { method: m, path: `/api/v1/comments/${comments[0].id}/`, auth: owner, headers: shared });
	}
	for (const [label, auth, headers, id] of [
		["owner delete member comment", owner, shared, comments.find((c) => c.author === 2)?.id],
		["member delete owner comment forbidden", member, shared, comments.find((c) => c.author === 1)?.id],
		["viewer delete forbidden", viewer, shared, comments[0]?.id],
		["viewer session delete forbidden", makeAuth("viewer", "session"), shared, comments[0]?.id],
		["outsider delete", makeAuth("outsider", "api"), shared, comments[0]?.id],
		["no auth delete", undefined, shared, comments[0]?.id],
		["expired delete", makeAuth("owner", "oauth_expired"), shared, comments[0]?.id],
		["wrong scope delete", makeAuth("owner", "oauth_wrong_scope"), shared, comments[0]?.id],
		["missing comment", owner, shared, 999999],
		["non numeric comment", owner, shared, "abc"],
		["zero comment", owner, shared, 0],
		["wrong workspace comment", owner, { "x-workspace-id": "10" }, comments[0]?.id],
	]) {
		if (id === undefined) continue;
		await compare(g, label, { method: "DELETE", path: `/api/v1/comments/${id}/`, auth, headers });
	}
	await readTask("after delete tests");
	// member deletes own comment; agent deletes own; agent cannot delete parent's
	const ownMember = await post("member own for delete", { auth: member, body: { body: "delete me member" } });
	const ownAgent = await post("agent own for delete", { auth: makeAuth("owner-agent", "api"), body: { body: "delete me agent" } });
	const list2 = await compare(g, "comment list before own deletes", { path: cpath, auth: owner, headers: shared });
	const all2 = list2.d?.json ?? [];
	const cMember = all2.find((c) => c.body === "delete me member");
	const cAgent = all2.find((c) => c.body === "delete me agent");
	const cParent = all2.find((c) => c.body === "Hello comment");
	if (cMember) await compare(g, "member deletes own", { method: "DELETE", path: `/api/v1/comments/${cMember.id}/`, auth: member, headers: shared });
	if (cAgent) await compare(g, "agent deletes own", { method: "DELETE", path: `/api/v1/comments/${cAgent.id}/`, auth: makeAuth("owner-agent", "api"), headers: shared });
	if (cParent) await compare(g, "agent cannot delete parent", { method: "DELETE", path: `/api/v1/comments/${cParent.id}/`, auth: makeAuth("owner-agent", "api"), headers: shared });
	// owner session deletes; device/oauth sources
	const cSess = await post("session comment for delete", { auth: makeAuth("owner", "session"), body: { body: "delete me session" } });
	const list3 = await compare(g, "comment list before session delete", { path: cpath, auth: owner, headers: shared });
	const cSessRow = (list3.d?.json ?? []).find((c) => c.body === "delete me session");
	if (cSessRow) await compare(g, "owner session deletes own", { method: "DELETE", path: `/api/v1/comments/${cSessRow.id}/`, auth: makeAuth("owner", "session"), headers: shared });
	const cOauth = await post("oauth comment for delete", { auth: makeAuth("owner", "oauth"), body: { body: "delete me oauth" } });
	const list4 = await compare(g, "comment list before oauth delete", { path: cpath, auth: owner, headers: shared });
	const cOauthRow = (list4.d?.json ?? []).find((c) => c.body === "delete me oauth");
	if (cOauthRow) await compare(g, "owner oauth deletes own", { method: "DELETE", path: `/api/v1/comments/${cOauthRow.id}/`, auth: makeAuth("owner", "oauth"), headers: shared });
	await readTask("final comments activity");
	await compareTables("comments");
}

async function runCatalogs() {
	const g = group("catalogs");
	allow("catalogs", "status patch color *", "status PATCH validates colour as empty or #RRGGBB (400) instead of storing arbitrary strings", "port/BUGS.md #3");
	const owner = makeAuth("owner", "api");
	const member = makeAuth("member", "api");
	const viewer = makeAuth("viewer", "api");
	const shared = { "x-workspace-id": "14" };
	// Workspaces catalog
	const authSets = [
		["owner api", owner, shared], ["member api", member, shared], ["viewer api", viewer, shared],
		["outsider api", makeAuth("outsider", "api"), {}], ["agent api", makeAuth("owner-agent", "api"), {}],
		["owner session", makeAuth("owner", "session"), {}], ["member session", makeAuth("member", "session"), shared],
		["viewer session", makeAuth("viewer", "session"), shared], ["agent device", makeAuth("owner-agent", "device"), {}],
		["owner oauth", makeAuth("owner", "oauth"), {}], ["device oauth", makeAuth("owner", "oauth_device"), {}],
		["owner device token", makeAuth("owner", "device"), {}], ["no auth", undefined, {}],
		["expired oauth", makeAuth("owner", "oauth_expired"), {}], ["wrong scope", makeAuth("owner", "oauth_wrong_scope"), {}],
		["bad workspace", owner, { "x-workspace-id": "abc" }], ["missing workspace", owner, { "x-workspace-id": "9999" }],
	];
	for (const [label, auth, headers] of authSets) {
		await compare(g, `workspaces ${label}`, { path: "/api/v1/workspaces/", auth, headers });
	}
	await compare(g, "workspaces act-as agent owner", { path: "/api/v1/workspaces/", auth: owner, headers: { "x-vtodo-act-as": "5" } });
	await compare(g, "workspaces act-as agent session ignored", { path: "/api/v1/workspaces/", auth: makeAuth("owner", "session"), headers: { "x-vtodo-act-as": "5" } });
	await compare(g, "workspaces act-as agent agent", { path: "/api/v1/workspaces/", auth: makeAuth("owner-agent", "api"), headers: { "x-vtodo-act-as": "5" } });
	await compare(g, "workspaces act-as bad", { path: "/api/v1/workspaces/", auth: owner, headers: { "x-vtodo-act-as": "abc" } });
	for (const m of ["POST", "PUT", "PATCH", "DELETE"]) {
		await compare(g, `workspaces ${m}`, { method: m, path: "/api/v1/workspaces/", auth: owner, body: { name: "Nope" } });
	}
	await compare(g, "workspaces detail root", { path: "/api/v1/workspaces/14/", auth: owner });
	await compare(g, "workspaces no slash", { path: "/api/v1/workspaces", auth: owner });

	// Projects list/read
	for (const [label, auth, headers] of authSets) {
		await compare(g, `projects list ${label}`, { path: "/api/v1/projects/", auth, headers });
	}
	for (const [label, params] of [
		["archived 1", "?archived=1"], ["archived true", "?archived=true"], ["archived True wrong", "?archived=True"],
		["archived yes", "?archived=yes"], ["archived 0", "?archived=0"], ["archived empty", "?archived="],
		["archived repeated", "?archived=0&archived=1"],
	]) await compare(g, `projects shared ${label}`, { path: `/api/v1/projects/${params}`, auth: owner, headers: shared });
	for (const [label, auth, headers] of [
		["member personal", member, {}], ["owner personal", owner, {}], ["viewer personal", viewer, {}],
		["member shared", member, shared], ["viewer shared", viewer, shared], ["agent shared", makeAuth("owner-agent", "api"), shared],
	]) await compare(g, `projects ${label}`, { path: "/api/v1/projects/", auth, headers });
	for (const id of [30, 31, 32]) {
		await compare(g, `project ${id} shared owner`, { path: `/api/v1/projects/${id}/`, auth: owner, headers: shared });
		await compare(g, `project ${id} shared viewer`, { path: `/api/v1/projects/${id}/`, auth: viewer, headers: shared });
	}
	await compare(g, "project 32 wrong ws", { path: "/api/v1/projects/32/", auth: owner, headers: shared });
	await compare(g, "project 30 personal", { path: "/api/v1/projects/30/", auth: owner });
	await compare(g, "project missing", { path: "/api/v1/projects/999999/", auth: owner, headers: shared });
	await compare(g, "project nonnumeric", { path: "/api/v1/projects/abc/", auth: owner, headers: shared });
	for (const m of ["PUT"]) {
		await compare(g, `project detail ${m}`, { method: m, path: "/api/v1/projects/30/", auth: owner, headers: shared, body: { name: "X" } });
	}
	await compare(g, "project root PATCH", { method: "PATCH", path: "/api/v1/projects/", auth: owner, headers: shared, body: {} });
	await compare(g, "project root DELETE", { method: "DELETE", path: "/api/v1/projects/", auth: owner, headers: shared });

	// Project create errors
	const pbase = "/api/v1/projects/";
	const pcreate = (label, body, extra = {}) => compare(g, label, {
		method: "POST", path: pbase, auth: "auth" in extra ? extra.auth : owner,
		headers: extra.headers ?? shared, body,
	});
	for (const [label, body, extra] of [
		["missing name", {}],
		["null name", { name: null }],
		["blank name", { name: "   " }],
		["long name", { name: "x".repeat(101) }],
		["number name", { name: 123 }],
		["list name", { name: ["a"] }],
		["bool name", { name: true }],
		["object name", { name: {} }],
		["duplicate chores case", { name: " chores " }],
		["duplicate unicode", { name: "CHORES" }],
		["bad color neon", { name: "Neon", color: "neon" }],
		["bad color number", { name: "Num", color: 3 }],
		["bad color null", { name: "Null color", color: null }],
		["color uppercase", { name: "Upper color", color: "TEAL" }],
		["color empty", { name: "Empty color", color: "" }],
		["viewer create", { name: "Viewer proj" }, { auth: viewer }],
		["viewer session create", { name: "Viewer sess" }, { auth: makeAuth("viewer", "session") }],
		["outsider create", { name: "Outsider proj" }, { auth: makeAuth("outsider", "api") }],
		["no auth create", { name: "No auth" }, { auth: undefined }],
		["expired create", { name: "Expired" }, { auth: makeAuth("owner", "oauth_expired") }],
		["wrong scope create", { name: "Wrong scope" }, { auth: makeAuth("owner", "oauth_wrong_scope") }],
		["bad ws create", { name: "Bad ws" }, { headers: { "x-workspace-id": "abc" } }],
		["missing ws create", { name: "Missing ws" }, { headers: { "x-workspace-id": "9999" } }],
		["other ws create", { name: "Chores" }, { headers: { "x-workspace-id": "10" } }],
	]) await pcreate(`project create ${label}`, body, extra);
	// valid create for owner/member/agent/session/oauth/device and unicode
	await pcreate("project create valid", { name: "  API   Project  ", color: "rose" });
	const createdProjRes = await pcreate("project create second", { name: "Équipe 🚀", color: "teal" });
	const pid = createdProjRes.d?.json?.id ?? createdProjRes.w?.json?.id;
	await pcreate("project create member", { name: "Member made" }, { auth: member });
	await pcreate("project create agent", { name: "Agent made" }, { auth: makeAuth("owner-agent", "api") });
	await pcreate("project create session", { name: "Session made" }, { auth: makeAuth("owner", "session") });
	await pcreate("project create oauth", { name: "OAuth made" }, { auth: makeAuth("owner", "oauth") });
	await pcreate("project create device oauth", { name: "Device OAuth made" }, { auth: makeAuth("owner", "oauth_device") });
	await compare(g, "projects list after creates", { path: pbase, auth: owner, headers: shared });
	await compare(g, "projects list archived after creates", { path: pbase + "?archived=1", auth: owner, headers: shared });
	if (pid) {
		// Project update
		const pupdate = (label, body, extra = {}) => compare(g, label, {
			method: "PATCH", path: `${pbase}${pid}/`, auth: "auth" in extra ? extra.auth : owner,
			headers: extra.headers ?? shared, body,
		});
		await pupdate("project patch name", { name: "  Renamed   Project " });
		await pupdate("project patch color", { color: "sky" });
		await pupdate("project patch both", { name: "Renamed again", color: "sage" });
		await pupdate("project patch ignore extra", { name: "Ignore extra", unknown: 1, open_tasks: 99, created_at: "2000-01-01T00:00:00Z" });
		await pupdate("project patch blank name", { name: "   " });
		await pupdate("project patch null name", { name: null });
		await pupdate("project patch long name", { name: "y".repeat(101) });
		await pupdate("project patch bad color", { color: "neon" });
		await pupdate("project patch bad color upper", { color: "ROSE" });
		await pupdate("project patch empty color", { color: "" });
		await pupdate("project patch null color", { color: null });
		await pupdate("project patch is_archived true", { is_archived: true });
		await compare(g, "projects active after archive", { path: pbase, auth: owner, headers: shared });
		await compare(g, "projects archived after archive", { path: pbase + "?archived=1", auth: owner, headers: shared });
		await pupdate("project patch is_archived false", { is_archived: false });
		await pupdate("project patch is_archived string", { is_archived: "true" });
		await pupdate("project patch is_archived 1", { is_archived: 1 });
		await pupdate("project patch is_archived 0", { is_archived: 0 });
		await pupdate("project patch is_archived bad", { is_archived: "maybe" });
		await pupdate("project patch duplicate chores", { name: "Chores" });
		await pupdate("project patch duplicate unicode", { name: "équipe 🚀" });
		for (const [label, extra] of [
			["viewer", { auth: viewer }], ["viewer session", { auth: makeAuth("viewer", "session") }],
			["member", { auth: member }], ["agent", { auth: makeAuth("owner-agent", "api") }],
			["outsider", { auth: makeAuth("outsider", "api") }], ["no auth", { auth: undefined }],
			["expired", { auth: makeAuth("owner", "oauth_expired") }],
			["wrong scope", { auth: makeAuth("owner", "oauth_wrong_scope") }],
			["wrong ws", { headers: { "x-workspace-id": "10" } }],
			["missing ws", { headers: { "x-workspace-id": "9999" } }],
		]) await pupdate(`project patch ${label}`, { name: "Denied" }, extra);
		await pupdate("project patch restore", { is_archived: false });
		await compare(g, "project detail after patches", { path: `${pbase}${pid}/`, auth: owner, headers: shared });
		await compare(g, "project patch missing", { method: "PATCH", path: "/api/v1/projects/999999/", auth: owner, headers: shared, body: { name: "X" } });
	}
	// restore conflict using seeded archived project 31 and a new active project with same name
	const conflictProj = await pcreate("project create restore conflict", { name: "Old Project" });
	await compare(g, "project restore conflict", { method: "PATCH", path: "/api/v1/projects/31/", auth: owner, headers: shared, body: { is_archived: false } });
	// delete projects; delete with task moves to inbox
	const delProj = await pcreate("project create for delete", { name: "To Delete" });
	const dpid = delProj.d?.json?.id ?? delProj.w?.json?.id;
	if (dpid) {
		await compare(g, "project delete viewer", { method: "DELETE", path: `${pbase}${dpid}/`, auth: viewer, headers: shared });
		await compare(g, "project delete outsider", { method: "DELETE", path: `${pbase}${dpid}/`, auth: makeAuth("outsider", "api"), headers: shared });
		await compare(g, "project delete member", { method: "DELETE", path: `${pbase}${dpid}/`, auth: member, headers: shared });
		await compare(g, "project delete missing", { method: "DELETE", path: "/api/v1/projects/999999/", auth: owner, headers: shared });
	}
	if (conflictProj.d?.json?.id) await compare(g, "cleanup conflict project", { method: "DELETE", path: `${pbase}${conflictProj.d.json.id}/`, auth: owner, headers: shared });
	await compare(g, "projects list final", { path: pbase, auth: owner, headers: shared });

	// Statuses
	const sbase = "/api/v1/statuses/";
	for (const [label, auth, headers] of authSets) {
		await compare(g, `statuses list ${label}`, { path: sbase, auth, headers });
	}
	for (const slug of ["backlog", "todo", "in_progress", "done", "missing", "TODO"]) {
		await compare(g, `status ${slug} owner`, { path: `${sbase}${slug}/`, auth: owner, headers: shared });
		await compare(g, `status ${slug} viewer`, { path: `${sbase}${slug}/`, auth: viewer, headers: shared });
	}
	await compare(g, "status todo personal", { path: `${sbase}todo/`, auth: owner });
	await compare(g, "status todo wrong ws", { path: `${sbase}todo/`, auth: owner, headers: { "x-workspace-id": "10" } });
	await compare(g, "status todo missing ws", { path: `${sbase}todo/`, auth: owner, headers: { "x-workspace-id": "9999" } });
	await compare(g, "statuses POST", { method: "POST", path: sbase, auth: owner, headers: shared, body: { name: "Blocked" } });
	await compare(g, "statuses DELETE", { method: "DELETE", path: sbase, auth: owner, headers: shared });
	await compare(g, "statuses PUT", { method: "PUT", path: `${sbase}todo/`, auth: owner, headers: shared, body: { color: "#111111" } });
	await compare(g, "statuses DELETE detail", { method: "DELETE", path: `${sbase}todo/`, auth: owner, headers: shared });
	await compare(g, "statuses DELETE detail member", { method: "DELETE", path: `${sbase}todo/`, auth: member, headers: shared });
	await compare(g, "statuses POST detail", { method: "POST", path: `${sbase}todo/`, auth: owner, headers: shared });
	const spatch = (label, slug, body, extra = {}) => compare(g, label, {
		method: "PATCH", path: `${sbase}${slug}/`, auth: "auth" in extra ? extra.auth : owner,
		headers: extra.headers ?? shared, body,
	});
	await spatch("status patch color valid", "todo", { color: "#ff0000" });
	await spatch("status patch ignore read only", "todo", { name: "Next", is_done: true, order: 9, color: "#0a0B0c" });
	await spatch("status patch color empty", "todo", { color: "" });
	await spatch("status patch color white", "in_progress", { color: "#FFFFFF" });
	await spatch("status patch color lower long", "in_progress", { color: "#abcdef" });
	await spatch("status patch color red", "todo", { color: "red" });
	await spatch("status patch color missing hash", "todo", { color: "112233" });
	await spatch("status patch color short", "todo", { color: "#123" });
	await spatch("status patch color 8", "todo", { color: "#12345678" });
	await spatch("status patch color too long", "todo", { color: "x".repeat(80) });
	await spatch("status patch color null", "todo", { color: null });
	await spatch("status patch color number", "todo", { color: 123 });
	await spatch("status patch member", "todo", { color: "#111111" }, { auth: member });
	await spatch("status patch viewer", "todo", { color: "#111111" }, { auth: viewer });
	await spatch("status patch viewer session", "todo", { color: "#111111" }, { auth: makeAuth("viewer", "session") });
	await spatch("status patch agent", "todo", { color: "#111111" }, { auth: makeAuth("owner-agent", "api") });
	await spatch("status patch outsider", "todo", { color: "#111111" }, { auth: makeAuth("outsider", "api") });
	await spatch("status patch no auth", "todo", { color: "#111111" }, { auth: undefined });
	await spatch("status patch expired", "todo", { color: "#111111" }, { auth: makeAuth("owner", "oauth_expired") });
	await spatch("status patch wrong scope", "todo", { color: "#111111" }, { auth: makeAuth("owner", "oauth_wrong_scope") });
	await spatch("status patch bad ws", "todo", { color: "#111111" }, { headers: { "x-workspace-id": "abc" } });
	await spatch("status patch missing slug", "nope", { color: "#111111" });
	await spatch("status patch owner session", "todo", { color: "#00ff00" }, { auth: makeAuth("owner", "session") });
	await spatch("status patch owner oauth", "todo", { color: "#0000ff" }, { auth: makeAuth("owner", "oauth") });
	await spatch("status patch reset color", "todo", { color: "" });
	await compare(g, "statuses list after patches", { path: sbase, auth: owner, headers: shared });

	// Fields and assignees catalogs
	for (const [label, auth, headers] of authSets) {
		await compare(g, `fields ${label}`, { path: "/api/v1/fields/", auth, headers });
		await compare(g, `assignees ${label}`, { path: "/api/v1/assignees/", auth, headers });
	}
	for (const [label, auth, headers] of [
		["owner personal", owner, {}], ["member personal", member, {}], ["viewer personal", viewer, {}],
		["member shared", member, shared], ["viewer shared", viewer, shared], ["agent shared", makeAuth("owner-agent", "api"), shared],
		["owner session shared", makeAuth("owner", "session"), shared], ["owner oauth shared", makeAuth("owner", "oauth"), shared],
	]) {
		await compare(g, `fields ${label}`, { path: "/api/v1/fields/", auth, headers });
		await compare(g, `assignees ${label}`, { path: "/api/v1/assignees/", auth, headers });
	}
	await compare(g, "fields POST", { method: "POST", path: "/api/v1/fields/", auth: owner, headers: shared, body: { name: "New", kind: "text" } });
	await compare(g, "fields detail", { path: "/api/v1/fields/10/", auth: owner, headers: shared });
	await compare(g, "assignees POST", { method: "POST", path: "/api/v1/assignees/", auth: owner, headers: shared, body: {} });
	await compare(g, "assignees detail", { path: "/api/v1/assignees/1/", auth: owner, headers: shared });
	await compare(g, "fields no slash", { path: "/api/v1/fields", auth: owner, headers: shared });
	// cleanup created projects from ws14
	if (pid) await compare(g, "cleanup created project", { method: "DELETE", path: `${pbase}${pid}/`, auth: owner, headers: shared });
	await compareTables("catalogs");
}

async function runRootDocs() {
	const g = group("root and schema");
	const owner = makeAuth("owner", "api");
	const member = makeAuth("member", "api");
	const viewer = makeAuth("viewer", "api");
	const shared = { "x-workspace-id": "14" };
	// API root
	for (const [label, auth, headers] of [
		["owner api", owner, shared], ["member api", member, shared], ["viewer api", viewer, shared],
		["outsider api", makeAuth("outsider", "api"), {}], ["agent api", makeAuth("owner-agent", "api"), shared],
		["owner session", makeAuth("owner", "session"), shared], ["member session", makeAuth("member", "session"), {}],
		["owner oauth", makeAuth("owner", "oauth"), shared], ["device oauth", makeAuth("owner", "oauth_device"), shared],
		["owner device", makeAuth("owner", "device"), shared], ["no auth", undefined, shared],
		["bad token", { kind: "token", value: "nope" }, shared],
		["expired oauth", makeAuth("owner", "oauth_expired"), shared],
		["wrong scope", makeAuth("owner", "oauth_wrong_scope"), shared],
		["wrong resource", makeAuth("owner", "oauth_wrong_resource"), shared],
		["bad workspace", owner, { "x-workspace-id": "abc" }],
		["missing workspace", owner, { "x-workspace-id": "9999" }],
		["act-as agent", owner, { ...shared, "x-vtodo-act-as": "5" }],
		["act-as bad", owner, { "x-vtodo-act-as": "abc" }],
		["act-as other human", owner, { "x-vtodo-act-as": "2" }],
		["act-as outsider", owner, { "x-vtodo-act-as": "4" }],
	]) {
		await compare(g, `root ${label}`, { path: "/api/v1/", auth, headers });
	}
	for (const m of ["POST", "PUT", "PATCH", "DELETE"]) {
		await compare(g, `root ${m}`, { method: m, path: "/api/v1/", auth: owner, body: {} });
	}
	for (const [label, path] of [
		["root json suffix", "/api/v1/.json"], ["root json suffix slash", "/api/v1/.json/"],
		["root api suffix", "/api/v1/.api"], ["root api suffix slash", "/api/v1/.api/"],
		["root xml suffix", "/api/v1/.xml"], ["root bogus suffix", "/api/v1/.bogus"],
		["root uppercase suffix", "/api/v1/.JSON"],
		["root query format json", "/api/v1/?format=json"], ["root query format api", "/api/v1/?format=api"],
		["root query format xml", "/api/v1/?format=xml"],
	]) await compare(g, label, { path, auth: owner, headers: shared });
	// select suffix routes (list/detail/catalog/status/comments standard)
	for (const [label, path] of [
		["tasks json", "/api/v1/tasks.json"], ["tasks json slash", "/api/v1/tasks.json/"],
		["tasks json filter", "/api/v1/tasks.json?project=30&open=true"],
		["tasks api", "/api/v1/tasks.api"], ["tasks xml", "/api/v1/tasks.xml"],
		["task detail json", "/api/v1/tasks/100.json"], ["task detail json slash", "/api/v1/tasks/100.json/"],
		["task detail api", "/api/v1/tasks/100.api"], ["task detail xml", "/api/v1/tasks/100.xml"],
		["task detail missing json", "/api/v1/tasks/999999.json"],
		["task detail nonnumeric json", "/api/v1/tasks/abc.json"],
		["task detail nonexistent dotted", "/api/v1/tasks/1.2.json"],
		["task query format json", "/api/v1/tasks/?format=json"],
		["task query format api", "/api/v1/tasks/?format=api"],
		["task query format xml", "/api/v1/tasks/?format=xml"],
		["me json unknown route", "/api/v1/me.json"],
		["workspaces json", "/api/v1/workspaces.json"], ["workspaces api", "/api/v1/workspaces.api"],
		["workspaces detail json", "/api/v1/workspaces/14.json"],
		["projects json", "/api/v1/projects.json"], ["projects archived json", "/api/v1/projects.json?archived=1"],
		["project detail json", "/api/v1/projects/30.json"], ["project detail api", "/api/v1/projects/30.api"],
		["statuses json", "/api/v1/statuses.json"], ["status detail json", "/api/v1/statuses/todo.json"],
		["status detail api", "/api/v1/statuses/todo.api"],
		["fields json", "/api/v1/fields.json"], ["assignees json", "/api/v1/assignees.json"],
		["agents json", "/api/v1/agents.json"],
		["comment detail json", "/api/v1/comments/300.json"],
		["comment detail api", "/api/v1/comments/300.api"],
		["comments root json", "/api/v1/comments.json"],
	]) await compare(g, label, { path, auth: owner, headers: shared });
	for (const path of ["/api/v1/tasks.json", "/api/v1/tasks.api", "/api/v1/tasks.xml", "/api/v1/tasks/100.json", "/api/v1/.json", "/api/v1/.api"]) {
		await compare(g, `suffix no auth ${path}`, { path });
		await compare(g, `suffix viewer ${path}`, { path, auth: viewer, headers: shared });
	}
	// WRITE suffix: create via .json, patch via .json, comment action suffix behavior, delete via .json
	const made = await compare(g, "suffix create task json", { method: "POST", path: "/api/v1/tasks.json", auth: owner, headers: shared, body: { title: "Suffix task" } });
	const sid = made.d?.json?.id ?? made.w?.json?.id;
	if (sid) {
		await compare(g, "suffix detail of created", { path: `/api/v1/tasks/${sid}.json`, auth: owner, headers: shared });
		await compare(g, "suffix patch task json", { method: "PATCH", path: `/api/v1/tasks/${sid}.json`, auth: owner, headers: shared, body: { title: "Suffix updated" } });
		await compare(g, "suffix detail after patch", { path: `/api/v1/tasks/${sid}/`, auth: owner, headers: shared });
		await compare(g, "suffix activity action json", { path: `/api/v1/tasks/${sid}/activity.json`, auth: owner, headers: shared });
		await compare(g, "suffix comments action json", { path: `/api/v1/tasks/${sid}/comments.json`, auth: owner, headers: shared });
		await compare(g, "suffix claim action json", { method: "POST", path: `/api/v1/tasks/${sid}/claim.json`, auth: owner, headers: shared, body: {} });
		await compare(g, "suffix delete task json", { method: "DELETE", path: `/api/v1/tasks/${sid}.json`, auth: owner, headers: shared });
		await compare(g, "suffix deleted read", { path: `/api/v1/tasks/${sid}/`, auth: owner, headers: shared });
	}
	// schema
	for (const [label, spec] of [
		["schema default", { path: "/api/schema/" }],
		["schema head", { method: "HEAD", path: "/api/schema/" }],
		["schema json query", { path: "/api/schema/?format=json" }],
		["schema yaml query", { path: "/api/schema/?format=yaml" }],
		["schema openapi query", { path: "/api/schema/?format=openapi" }],
		["schema bogus query", { path: "/api/schema/?format=bogus" }],
		["schema uppercase query", { path: "/api/schema/?format=JSON" }],
		["schema repeat query", { path: "/api/schema/?format=bogus&format=json" }],
		["schema accept json", { path: "/api/schema/", headers: { accept: "application/json" } }],
		["schema accept oai json", { path: "/api/schema/", headers: { accept: "application/vnd.oai.openapi+json" } }],
		["schema accept yaml", { path: "/api/schema/", headers: { accept: "application/yaml" } }],
		["schema accept oai yaml", { path: "/api/schema/", headers: { accept: "application/vnd.oai.openapi" } }],
		["schema accept html", { path: "/api/schema/", headers: { accept: "text/html" } }],
		["schema accept any", { path: "/api/schema/", headers: { accept: "*/*" } }],
		["schema no slash", { path: "/api/schema" }],
		["schema suffixed unknown", { path: "/api/schema.json" }],
	]) await compare(g, label, spec);
	for (const m of ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"]) {
		await compare(g, `schema ${m}`, { method: m, path: "/api/schema/", body: m === "OPTIONS" ? undefined : {} });
	}
	// docs
	for (const [label, spec] of [
		["docs get", { path: "/api/docs/" }],
		["docs head", { method: "HEAD", path: "/api/docs/" }],
		["docs no slash", { path: "/api/docs" }],
		["docs suffix unknown", { path: "/api/docs/.json" }],
		["redoc get", { path: "/api/redoc/" }],
		["redoc head", { method: "HEAD", path: "/api/redoc/" }],
		["redoc options", { method: "OPTIONS", path: "/api/redoc/" }],
	]) await compare(g, label, spec);
	for (const m of ["POST", "PUT", "PATCH", "DELETE"]) {
		await compare(g, `docs ${m}`, { method: m, path: "/api/docs/", body: {} });
		await compare(g, `redoc ${m}`, { method: m, path: "/api/redoc/", body: {} });
	}
	await compare(g, "docs options", { method: "OPTIONS", path: "/api/docs/" });
	await compareTables("rootdocs");
}

async function runCreate() {
	const g = group("create");
	allow("create", "time without date*", "due_time without due_date is ignored", "port/BUGS.md #1");
	const owner = makeAuth("owner", "api");
	const shared = { "x-workspace-id": "14" };
	const post = (body, extra = {}) => ({ method: "POST", path: "/api/v1/tasks/", auth: "auth" in extra ? extra.auth : owner, headers: extra.headers ?? shared, body });
	await writeAndRead(g, "minimal", post({ title: "Create minimal" }), { list: true });
	await writeAndRead(g, "full fields", post({
		title: "Create full", notes: "note\r\nline", status: "in_progress",
		due_date: "2026-03-04", due_time: "09:15:30.123456", duration_minutes: 25,
		tags: ["a", "b"], project: 30, assignee: 2, recurrence_days: 3,
		recurrence_from: "due_date", is_archived: false,
		custom_fields: { Priority: "Normal", Score: 2.5, Flag: true, When: "2026-04-01", Notes: "hello" },
	}), { list: true });
	await writeAndRead(g, "waiting on with reason", post({
		title: "Create waiting", custom_fields: { "Waiting on": 2 }, field_reasons: { "Waiting on": "need help" },
	}), { list: true });
	await writeAndRead(g, "waiting on missing reason", post({
		title: "Create no reason", custom_fields: { "Waiting on": 2 },
	}));
	await writeAndRead(g, "status done", post({ title: "Created done", status: "done" }));
	await writeAndRead(g, "status done with due", post({ title: "Created done due", status: "done", due_date: "2026-05-06" }));
	const timeOnly = await writeAndRead(g, "time without date", post({ title: "Time only", due_time: "09:15" }));
	if (timeOnly.d?.json?.id) {
		await compare(g, "cleanup time only", { method: "DELETE", path: `/api/v1/tasks/${timeOnly.d.json.id}/`, auth: owner, headers: shared });
	}
	await writeAndRead(g, "micro due time", post({ title: "Micro time", due_date: "2026-06-07", due_time: "01:02:03.000004" }));
	await writeAndRead(g, "tags string", post({ title: "Tags string", tags: "a,b" }));
	await writeAndRead(g, "tags bad", post({ title: "Tags bad", tags: [1, null] }));
	await writeAndRead(g, "archived create", post({ title: "Archived create", is_archived: true }));
	await writeAndRead(g, "agent assignee", post({ title: "Assigned agent", assignee: 5 }));
	await writeAndRead(g, "unknown field ignored", post({ title: "Unknown ignored", whatever: 123 }));
	await writeAndRead(g, "project archived", post({ title: "Archived project", project: 31 }));
	await writeAndRead(g, "project other workspace", post({ title: "Other project", project: 33 }));
	await writeAndRead(g, "project nonexistent", post({ title: "Missing project", project: 9999 }));
	await writeAndRead(g, "assignee viewer", post({ title: "Viewer assignee", assignee: 3 }));
	await writeAndRead(g, "assignee outsider", post({ title: "Outsider assignee", assignee: 4 }));
	await writeAndRead(g, "assignee nonexistent", post({ title: "Missing assignee", assignee: 9999 }));

	// validation errors
	const bads = [
		["missing title", {}],
		["blank title", { title: "   " }],
		["null title", { title: null }],
		["long title", { title: "x".repeat(501) }],
		["bad due date", { title: "Bad date", due_date: "2026-02-30" }],
		["bad due time", { title: "Bad time", due_date: "2026-01-01", due_time: "25:00" }],
		["bad due time text", { title: "Bad time 2", due_date: "2026-01-01", due_time: "nope" }],
		["negative duration", { title: "Neg dur", duration_minutes: -1 }],
		["big duration", { title: "Big dur", duration_minutes: 32768 }],
		["bad duration type", { title: "Bad dur", duration_minutes: "abc" }],
		["negative recurrence", { title: "Neg rec", recurrence_days: -1 }],
		["big recurrence", { title: "Big rec", recurrence_days: 32768 }],
		["bad recurrence from", { title: "Bad rec from", recurrence_from: "weekly" }],
		["bad custom unknown", { title: "Bad field", custom_fields: { NoSuch: "x" } }],
		["bad custom select", { title: "Bad select", custom_fields: { Priority: "Bogus" } }],
		["bad custom number", { title: "Bad number", custom_fields: { Score: "abc" } }],
		["bad custom date", { title: "Bad date field", custom_fields: { When: "2026-02-30" } }],
		["bad custom checkbox", { title: "Bad checkbox", custom_fields: { Flag: "maybe" } }],
		["bad custom person", { title: "Bad person", custom_fields: { "Waiting on": "Nobody" }, field_reasons: { "Waiting on": "x" } }],
		["bad reason field", { title: "Bad reason", field_reasons: { NoSuch: "x" } }],
	];
	for (const [label, body] of bads) await compare(g, label, post(body));

	// auth and workspace matrix
	for (const [label, extra] of [
		["member shared", { auth: makeAuth("member", "api") }],
		["viewer shared", { auth: makeAuth("viewer", "api") }],
		["outsider shared", { auth: makeAuth("outsider", "api") }],
		["outsider own personal", { auth: makeAuth("outsider", "api"), headers: {} }],
		["agent shared", { auth: makeAuth("owner-agent", "api") }],
		["agent device token", { auth: makeAuth("owner-agent", "device") }],
		["owner session", { auth: makeAuth("owner", "session") }],
		["owner oauth", { auth: makeAuth("owner", "oauth") }],
		["owner device oauth", { auth: makeAuth("owner", "oauth_device") }],
		["owner api client mcp", { auth: makeAuth("owner", "api"), headers: { ...shared, "x-vtodo-client": "mcp" } }],
		["owner expired oauth", { auth: makeAuth("owner", "oauth_expired") }],
		["owner wrong scope", { auth: makeAuth("owner", "oauth_wrong_scope") }],
		["no auth", { auth: undefined }],
		["owner personal default", { headers: {} }],
		["owner header nonexistent", { headers: { "x-workspace-id": "9999" } }],
		["owner header garbage", { headers: { "x-workspace-id": "abc" } }],
		["owner header other personal", { headers: { "x-workspace-id": "11" } }],
	]) {
		await writeAndRead(g, `create ${label}`, post({ title: `Auth ${label}` }, extra));
	}
}

async function runUpdate() {
	const g = group("update");
	const owner = makeAuth("owner", "api");
	const shared = { "x-workspace-id": "14" };
	const mk = async (label, body = {}) => {
		const res = await compare(g, `make ${label}`, { method: "POST", path: "/api/v1/tasks/", auth: owner, headers: shared, body: { title: `Update ${label}`, ...body } });
		return res.d?.json?.id ?? res.w?.json?.id;
	};
	const patch = (id, body, extra = {}) => ({ method: "PATCH", path: `/api/v1/tasks/${id}/`, auth: "auth" in extra ? extra.auth : owner, headers: extra.headers ?? shared, body });
	const wpatch = async (label, id, body, extra = {}, opts = {}) => writeAndRead(g, label, patch(id, body, extra), opts);
	const base = await mk("base");
	await wpatch("title", base, { title: "Renamed task" }, {}, { list: true });
	await wpatch("notes", base, { notes: "new notes\r\nsecond line" });
	await wpatch("notes spaces", base, { notes: "  padded  " });
	await wpatch("unknown field", base, { title: "Unknown ignored", no_such_field: 1 });
	await wpatch("title absent leaves", base, { notes: "kept title" });

	// validation errors on update
	for (const [label, body] of [
		["title blank", { title: "   " }],
		["title null", { title: null }],
		["title long", { title: "y".repeat(501) }],
		["bad due date", { due_date: "2026-02-30" }],
		["bad due time", { due_date: "2026-01-01", due_time: "25:00" }],
		["negative duration", { duration_minutes: -1 }],
		["big duration", { duration_minutes: 32768 }],
		["duration type", { duration_minutes: "abc" }],
		["negative recurrence", { recurrence_days: -1 }],
		["big recurrence", { recurrence_days: 32768 }],
		["bad recurrence from", { recurrence_from: "weekly" }],
		["project archived", { project: 31 }],
		["project other workspace", { project: 33 }],
		["project missing", { project: 9999 }],
		["assignee viewer", { assignee: 3 }],
		["assignee missing", { assignee: 9999 }],
		["invalid status", { status: "nope" }],
		["fields error", { title: "Should rollback", custom_fields: { Priority: "Bogus" } }],
	]) {
		await compare(g, label, patch(base, body));
	}
	await compare(g, "base read after errors", { path: `/api/v1/tasks/${base}/`, auth: owner, headers: shared });
	await compare(g, "base activity after errors", { path: `/api/v1/tasks/${base}/activity/`, auth: owner, headers: shared });

	// dates, times and reschedule
	const dates = await mk("dates", { due_date: "2026-01-02", due_time: "09:00" });
	await wpatch("due date", dates, { due_date: "2026-02-03" });
	await wpatch("due time micro", dates, { due_time: "10:11:12.000034" });
	await wpatch("due time clear", dates, { due_time: null });
	await wpatch("due date and time", dates, { due_date: "2026-03-04", due_time: "07:08" });
	await wpatch("due time alone", dates, { due_time: "06:07:08" });

	const statusT = await mk("status");
	await wpatch("status in progress", statusT, { status: "in_progress" });
	await wpatch("status same", statusT, { status: "in_progress" });
	await wpatch("status done", statusT, { status: "done" });
	await wpatch("status reopen", statusT, { status: "todo" });
	await wpatch("status done again", statusT, { status: "done" });

	const rec = await mk("recurring", { status: "todo", recurrence_days: 2, recurrence_from: "completion", due_date: "2026-06-01", due_time: "08:30", tags: ["r"] });
	await wpatch("recurring complete", rec, { status: "done" }, {}, { list: true });
	const recDue = await mk("recurring due", { status: "todo", recurrence_days: 3, recurrence_from: "due_date", due_date: "2026-06-10" });
	await wpatch("recurring due complete", recDue, { status: "done" }, {}, { list: true });

	// tags, archive, recurrence edits, project and assignee
	const misc = await mk("misc");
	await wpatch("tags list", misc, { tags: ["a", "b c"] });
	await wpatch("tags string", misc, { tags: "x,y" });
	await wpatch("tags numbers", misc, { tags: [1, null, true] });
	await wpatch("recurrence days", misc, { recurrence_days: 5 });
	await wpatch("recurrence from", misc, { recurrence_from: "due_date" });
	await wpatch("duration", misc, { duration_minutes: 15 });
	await wpatch("project set", misc, { project: 30 });
	await wpatch("assignee set", misc, { assignee: 2 });
	await wpatch("assignee agent", misc, { assignee: 5 });
	await wpatch("assignee null", misc, { assignee: null });
	await wpatch("project null", misc, { project: null });
	await wpatch("archive", misc, { is_archived: true });
	await wpatch("unarchive", misc, { is_archived: false });
	await wpatch("archive string", misc, { is_archived: "true" });

	// custom fields
	const fields = await mk("fields", { project: 30 });
	await wpatch("fields set", fields, { custom_fields: { Priority: "Normal", Score: 4.5, Flag: true, When: "2026-09-10", Notes: "field note" } }, {}, { list: true });
	await wpatch("fields reason set", fields, { custom_fields: { "Waiting on": 2 }, field_reasons: { "Waiting on": "need member" } });
	await wpatch("fields reason only", fields, { field_reasons: { "Waiting on": "still waiting" } });
	await wpatch("fields same value reason", fields, { custom_fields: { "Waiting on": 2 }, field_reasons: { "Waiting on": "third reason" } });
	await wpatch("fields clear waiting", fields, { custom_fields: { "Waiting on": null } });
	await wpatch("fields checkbox false", fields, { custom_fields: { Flag: false } });
	await wpatch("fields clear score", fields, { custom_fields: { Score: null } });
	await wpatch("fields text clear", fields, { custom_fields: { Notes: "" } });
	for (const [label, body] of [
		["fields unknown", { custom_fields: { NoSuch: "x" } }],
		["fields bad select", { custom_fields: { Priority: "Bogus" } }],
		["fields missing reason", { custom_fields: { "Waiting on": 2 } }],
		["fields bad number", { custom_fields: { Score: "abc" } }],
		["fields bad date", { custom_fields: { When: "2026-02-30" } }],
		["fields bad checkbox", { custom_fields: { Flag: "maybe" } }],
		["fields bad person", { custom_fields: { "Waiting on": "Nobody" }, field_reasons: { "Waiting on": "x" } }],
		["fields bad reason field", { field_reasons: { NoSuch: "x" } }],
	]) {
		await compare(g, label, patch(fields, body));
	}
	await compare(g, "fields read after errors", { path: `/api/v1/tasks/${fields}/`, auth: owner, headers: shared });
	await compare(g, "fields activity after errors", { path: `/api/v1/tasks/${fields}/activity/`, auth: owner, headers: shared });

	// auth, workspace and role
	const roles = await mk("roles");
	await wpatch("member updates", roles, { title: "Member edit" }, { auth: makeAuth("member", "api") });
	await wpatch("agent updates", roles, { title: "Agent edit" }, { auth: makeAuth("owner-agent", "api") });
	await wpatch("session updates", roles, { title: "Session edit" }, { auth: makeAuth("owner", "session") });
	await wpatch("oauth updates", roles, { title: "OAuth edit" }, { auth: makeAuth("owner", "oauth") });
	await wpatch("device oauth updates", roles, { title: "Device OAuth edit" }, { auth: makeAuth("owner", "oauth_device") });
	for (const [label, extra] of [
		["viewer", { auth: makeAuth("viewer", "api") }],
		["outsider", { auth: makeAuth("outsider", "api") }],
		["expired oauth", { auth: makeAuth("owner", "oauth_expired") }],
		["no auth", { auth: undefined }],
		["wrong scope", { auth: makeAuth("owner", "oauth_wrong_scope") }],
		["wrong workspace header", { headers: { "x-workspace-id": "10" } }],
		["nonexistent workspace header", { headers: { "x-workspace-id": "9999" } }],
		["garbage workspace header", { headers: { "x-workspace-id": "abc" } }],
	]) {
		await compare(g, `auth ${label}`, patch(roles, { title: "Should fail" }, extra));
	}
	for (const [label, method, path] of [
		["put", "PUT", `/api/v1/tasks/${roles}/`],
		["missing", "PATCH", "/api/v1/tasks/999999/"],
		["non numeric", "PATCH", "/api/v1/tasks/abc/"],
	]) {
		await compare(g, `method ${label}`, { method, path, auth: owner, headers: shared, body: { title: "x" } });
	}
}

async function runDelete() {
	const g = group("delete");
	const owner = makeAuth("owner", "api");
	const shared = { "x-workspace-id": "14" };
	const mk = async (label, extra = {}) => {
		const res = await compare(g, `make ${label}`, { method: "POST", path: "/api/v1/tasks/", auth: extra.auth ?? owner, headers: extra.headers ?? shared, body: { title: `Delete ${label}` } });
		return res.d?.json?.id ?? res.w?.json?.id;
	};
	const del = (id, extra = {}) => ({ method: "DELETE", path: `/api/v1/tasks/${id}/`, auth: "auth" in extra ? extra.auth : owner, headers: extra.headers ?? shared });

	const one = await mk("one");
	const res = await compare(g, "owner deletes", del(one));
	await compare(g, "deleted read", { path: `/api/v1/tasks/${one}/`, auth: owner, headers: shared });
	await compare(g, "deleted activity shared", { path: `/api/v1/tasks/${one}/activity/`, auth: owner, headers: shared });
	await compare(g, "deleted activity default", { path: `/api/v1/tasks/${one}/activity/`, auth: owner });
	await compare(g, "list after delete", { path: "/api/v1/tasks/", auth: owner, headers: shared });

	const personal = await mk("personal", { headers: {} });
	await compare(g, "delete personal", del(personal, { headers: {} }));
	await compare(g, "personal deleted activity", { path: `/api/v1/tasks/${personal}/activity/`, auth: owner });
	await compare(g, "personal deleted read", { path: `/api/v1/tasks/${personal}/`, auth: owner });

	const memberT = await mk("member");
	await compare(g, "member deletes", del(memberT, { auth: makeAuth("member", "api") }));
	const agentT = await mk("agent");
	await compare(g, "agent deletes", del(agentT, { auth: makeAuth("owner-agent", "api") }));
	const sessT = await mk("session");
	await compare(g, "session deletes", del(sessT, { auth: makeAuth("owner", "session") }));
	const oauthT = await mk("oauth");
	await compare(g, "oauth deletes", del(oauthT, { auth: makeAuth("owner", "oauth") }));
	const devOauthT = await mk("device oauth");
	await compare(g, "device oauth deletes", del(devOauthT, { auth: makeAuth("owner", "oauth_device") }));

	const roles = await mk("roles");
	await compare(g, "roles read shared", { path: `/api/v1/tasks/${roles}/`, auth: owner, headers: shared });
	await compare(g, "roles read nonexistent workspace", { path: `/api/v1/tasks/${roles}/`, auth: owner, headers: { "x-workspace-id": "9999" } });
	for (const [label, extra] of [
		["viewer", { auth: makeAuth("viewer", "api") }],
		["outsider", { auth: makeAuth("outsider", "api") }],
		["expired oauth", { auth: makeAuth("owner", "oauth_expired") }],
		["wrong scope", { auth: makeAuth("owner", "oauth_wrong_scope") }],
		["no auth", { auth: undefined }],
		["wrong workspace header", { headers: { "x-workspace-id": "10" } }],
		["nonexistent workspace header", { headers: { "x-workspace-id": "9999" } }],
		["garbage workspace header", { headers: { "x-workspace-id": "abc" } }],
	]) {
		await compare(g, `delete ${label}`, del(roles, extra));
	}
	await compare(g, "roles still there", { path: `/api/v1/tasks/${roles}/`, auth: owner, headers: shared });
	await compare(g, "delete missing", del(999999));
	await compare(g, "delete non numeric", del("abc"));
}

async function runMove() {
	const g = group("move and reschedule");
	const owner = makeAuth("owner", "api");
	const shared = { "x-workspace-id": "14" };
	const mk = async (label, body = {}, extra = {}) => {
		const res = await compare(g, `make ${label}`, {
			method: "POST", path: "/api/v1/tasks/", auth: "auth" in extra ? extra.auth : owner,
			headers: extra.headers ?? shared, body: { title: `Move ${label}`, ...body },
		});
		return res.d?.json?.id ?? res.w?.json?.id;
	};
	const move = (id, body, extra = {}) => ({
		method: "POST", path: `/api/v1/tasks/${id}/move/`,
		auth: "auth" in extra ? extra.auth : owner, headers: extra.headers ?? shared, body,
	});

	const t = await mk("basic");
	await writeAndRead(g, "move in progress", move(t, { new_status: "in_progress" }), { list: true });
	await writeAndRead(g, "move done", move(t, { new_status: "done" }));
	await writeAndRead(g, "move done same", move(t, { new_status: "done" }));
	await writeAndRead(g, "move reopen", move(t, { new_status: "todo" }));
	await writeAndRead(g, "move done again", move(t, { new_status: "done" }));
	await compare(g, "move status key ignored", move(t, { status: "in_progress" }));
	for (const [label, body] of [
		["invalid status", { new_status: "nope" }],
		["missing status", {}],
		["null status", { new_status: null }],
		["empty status", { new_status: "" }],
	]) await compare(g, `move ${label}`, move(t, body));
	await compare(g, "move GET method", { method: "GET", path: `/api/v1/tasks/${t}/move/`, auth: owner, headers: shared });
	await compare(g, "move missing task", move(999999, { new_status: "done" }));
	await compare(g, "move non numeric", move("abc", { new_status: "done" }));

	// completing clears a claim
	const claimed = await mk("claimed");
	await compare(g, "claim before move", { method: "POST", path: `/api/v1/tasks/${claimed}/claim/`, auth: owner, headers: shared, body: { lease_seconds: 60 } });
	await writeAndRead(g, "move claimed done", move(claimed, { new_status: "done" }));

	// recurrence from completion / due_date and open-sibling guard
	const recC = await mk("rec completion", { recurrence_days: 2, recurrence_from: "completion", due_date: "2026-07-01", due_time: "08:15" });
	await writeAndRead(g, "recurring completion move", move(recC, { new_status: "done" }), { list: true });
	const recD = await mk("rec due", { recurrence_days: 3, recurrence_from: "due_date", due_date: "2026-07-10" });
	await writeAndRead(g, "recurring due move", move(recD, { new_status: "done" }), { list: true });
	const twin = await mk("twin", { recurrence_days: 5, recurrence_from: "completion" }, { headers: shared });
	const twin2 = await mk("twin second", { recurrence_days: 5, recurrence_from: "completion" });
	await compare(g, "rename twin same", patchTask(twin, { title: "Same twin" }));
	await compare(g, "rename twin2 same", patchTask(twin2, { title: "Same twin" }));
	await writeAndRead(g, "twin complete no sibling spawn", move(twin2, { new_status: "done" }), { list: true });

	// reschedule via PATCH keeps due_time, clears due_time when date null (Django 2nd part in known bugs group)
	const rs = await mk("reschedule", { due_date: "2026-01-02", due_time: "09:00" });
	await writeAndRead(g, "reschedule date", patchTask(rs, { due_date: "2026-02-03" }));
	await writeAndRead(g, "reschedule date and time", patchTask(rs, { due_date: "2026-03-04", due_time: "05:06:07.000008" }));

	// auth and roles
	const roles = await mk("roles");
	for (const [label, extra] of [
		["member", { auth: makeAuth("member", "api") }],
		["viewer", { auth: makeAuth("viewer", "api") }],
		["outsider", { auth: makeAuth("outsider", "api") }],
		["agent", { auth: makeAuth("owner-agent", "api") }],
		["session", { auth: makeAuth("owner", "session") }],
		["oauth", { auth: makeAuth("owner", "oauth") }],
		["expired", { auth: makeAuth("owner", "oauth_expired") }],
		["wrong scope", { auth: makeAuth("owner", "oauth_wrong_scope") }],
		["no auth", { auth: undefined }],
		["wrong workspace", { headers: { "x-workspace-id": "10" } }],
		["nonexistent workspace", { headers: { "x-workspace-id": "9999" } }],
	]) {
		await compare(g, `move role ${label}`, move(roles, { new_status: "done" }, extra));
	}
	await compare(g, "roles after failures", { path: `/api/v1/tasks/${roles}/`, auth: owner, headers: shared });
}

function patchTask(id, body, extra = {}) {
	return {
		method: "PATCH", path: `/api/v1/tasks/${id}/`,
		auth: "auth" in extra ? extra.auth : makeAuth("owner", "api"),
		headers: extra.headers ?? { "x-workspace-id": "14" }, body,
	};
}

async function runClaims() {
	const g = group("claim, release, claim-next");
	const owner = makeAuth("owner", "api");
	const member = makeAuth("member", "api");
	const shared = { "x-workspace-id": "14" };
	const mk = async (label, body = {}, extra = {}) => {
		const res = await compare(g, `make ${label}`, {
			method: "POST", path: "/api/v1/tasks/", auth: "auth" in extra ? extra.auth : owner,
			headers: extra.headers ?? shared, body: { title: `Claim ${label}`, ...body },
		});
		return res.d?.json?.id ?? res.w?.json?.id;
	};
	const claim = (id, body = {}, extra = {}) => ({
		method: "POST", path: `/api/v1/tasks/${id}/claim/`,
		auth: "auth" in extra ? extra.auth : owner, headers: extra.headers ?? shared, body,
	});
	const release = (id, body = {}, extra = {}) => ({
		method: "POST", path: `/api/v1/tasks/${id}/release/`,
		auth: "auth" in extra ? extra.auth : owner, headers: extra.headers ?? shared, body,
	});

	const c = await mk("basic");
	await writeAndRead(g, "claim default lease", claim(c, {}), { list: true });
	await writeAndRead(g, "renew lease 60", claim(c, { lease_seconds: 60 }));
	await compare(g, "member claim conflict", claim(c, {}, { auth: member }), {});
	await writeAndRead(g, "release own", release(c));
	await writeAndRead(g, "claim again", claim(c, { lease_seconds: 120 }));
	await writeAndRead(g, "member releases other person", release(c, {}, { auth: member }));
	await writeAndRead(g, "claim for agent release", claim(c, { lease_seconds: 120 }));

	const agent = await mk("agent release", {}, { auth: owner });
	await compare(g, "owner claims agent task", claim(agent, { lease_seconds: 120 }));
	await writeAndRead(g, "agent release conflict", release(agent, {}, { auth: makeAuth("owner-agent", "api") }));

	// leases
	const leases = await mk("leases");
	for (const [label, val] of [
		["one second", 1], ["thirty", 30], ["sixty string", "60"], ["empty", ""],
		["null", null], ["max", 86400], ["huge", 100000], ["zero", 0],
	]) {
		await writeAndRead(g, `lease ${label}`, claim(leases, { lease_seconds: val }));
		await compare(g, `lease ${label} read`, { path: `/api/v1/tasks/${leases}/`, auth: owner, headers: shared });
	}
	for (const [label, val] of [["float", 1.5], ["true", true], ["text", "abc"], ["list", []], ["object", {}]]) {
		await compare(g, `lease bad ${label}`, claim(leases, { lease_seconds: val }));
	}

	// lapsed claim on seeded task 103
	await compare(g, "lapsed read before", { path: "/api/v1/tasks/103/", auth: member, headers: shared });
	await writeAndRead(g, "claim lapsed task", claim(103, { lease_seconds: 60 }, { auth: member }));
	await writeAndRead(g, "release lapsed task after claim", release(103, {}, { auth: member }));

	// role and workspace errors
	const roles = await mk("roles");
	for (const [label, extra] of [
		["viewer claim", { auth: makeAuth("viewer", "api") }],
		["viewer release", { auth: makeAuth("viewer", "api") }],
		["outsider claim", { auth: makeAuth("outsider", "api") }],
		["outsider release", { auth: makeAuth("outsider", "api") }],
		["expired claim", { auth: makeAuth("owner", "oauth_expired") }],
		["no auth claim", { auth: undefined }],
		["wrong scope claim", { auth: makeAuth("owner", "oauth_wrong_scope") }],
		["wrong workspace claim", { headers: { "x-workspace-id": "10" } }],
		["nonexistent workspace claim", { headers: { "x-workspace-id": "9999" } }],
		["garbage workspace claim", { headers: { "x-workspace-id": "abc" } }],
	]) {
		await compare(g, label, claim(roles, {}, extra));
		if (label !== "viewer claim") await compare(g, label.replace("claim", "release"), release(roles, {}, extra));
	}
	await compare(g, "claim missing", claim(999999));
	await compare(g, "release missing", release(999999));
	await compare(g, "claim non numeric", claim("abc"));
	await compare(g, "claim GET", { method: "GET", path: `/api/v1/tasks/${roles}/claim/`, auth: owner, headers: shared });
	await compare(g, "release GET", { method: "GET", path: `/api/v1/tasks/${roles}/release/`, auth: owner, headers: shared });

	// claim-next in member personal workspace
	const pA = await mk("personal A", { assignee: 2 }, { auth: member, headers: {} });
	const pB = await mk("personal B", { assignee: 2 }, { auth: member, headers: {} });
	const cn = (extra = {}) => ({
		method: "POST", path: "/api/v1/tasks/claim-next/",
		auth: "auth" in extra ? extra.auth : member, headers: extra.headers ?? {}, body: extra.body ?? {},
	});
	await writeAndRead(g, "claim-next first", cn({ body: { lease_seconds: 60 } }));
	await writeAndRead(g, "claim-next second", cn({ body: { lease_seconds: 60 } }));
	await compare(g, "claim-next empty", cn());
	const pC = await mk("personal C", { assignee: 2 }, { auth: member, headers: {} });
	await compare(g, "claim personal C manually", { method: "POST", path: `/api/v1/tasks/${pC}/claim/`, auth: member, headers: {}, body: { lease_seconds: 60 } });
	const pD = await mk("personal D", { assignee: 2 }, { auth: member, headers: {} });
	await writeAndRead(g, "claim-next skips held", cn({ body: { lease_seconds: 45 } }));
	for (const [label, body] of [["true", { lease_seconds: true }], ["float", { lease_seconds: 1.5 }], ["text", { lease_seconds: "abc" }]]) {
		await compare(g, `claim-next bad lease ${label}`, cn({ body }));
	}
	await compare(g, "claim-next viewer", cn({ auth: makeAuth("viewer", "api"), headers: shared }));
	await compare(g, "claim-next outsider", cn({ auth: makeAuth("outsider", "api"), headers: shared }));
	await compare(g, "claim-next no auth", cn({ auth: undefined, headers: shared }));
	await compare(g, "claim-next expired", cn({ auth: makeAuth("owner", "oauth_expired"), headers: shared }));
	await compare(g, "claim-next wrong workspace", cn({ headers: { "x-workspace-id": "9999" } }));
	await compare(g, "claim-next device oauth", {
		method: "POST", path: "/api/v1/tasks/claim-next/", auth: makeAuth("owner", "oauth_device"),
		headers: shared, body: { lease_seconds: 30 },
	});
	// agent claim-next in owner personal workspace
	const agTask = await mk("for agent next", { assignee: 5 }, { headers: {} });
	await writeAndRead(g, "agent claim-next", cn({ auth: makeAuth("owner-agent", "api"), headers: {}, body: { lease_seconds: 30 } }));
	await compare(g, "claim-next method GET", { method: "GET", path: "/api/v1/tasks/claim-next/", auth: member, headers: {} });
}

async function runDeps() {
	const g = group("dependencies");
	const owner = makeAuth("owner", "api");
	const member = makeAuth("member", "api");
	const shared = { "x-workspace-id": "14" };
	const mk = async (label, extra = {}) => {
		const res = await compare(g, `make ${label}`, {
			method: "POST", path: "/api/v1/tasks/", auth: "auth" in extra ? extra.auth : owner,
			headers: extra.headers ?? shared, body: { title: `Dep ${label}` },
		});
		return res.d?.json?.id ?? res.w?.json?.id;
	};
	const postDep = (id, dir, body, extra = {}) => ({
		method: "POST", path: `/api/v1/tasks/${id}/${dir}/`,
		auth: "auth" in extra ? extra.auth : owner, headers: extra.headers ?? shared, body,
	});
	const delDep = (id, dir, other, extra = {}) => ({
		method: "DELETE", path: `/api/v1/tasks/${id}/${dir}/${other}/`,
		auth: "auth" in extra ? extra.auth : owner, headers: extra.headers ?? shared,
	});
	const A = await mk("A");
	const B = await mk("B");
	const C = await mk("C");
	const D = await mk("D");
	await compare(g, "A blocked-by empty", { path: `/api/v1/tasks/${A}/blocked-by/`, auth: owner, headers: shared });
	await compare(g, "A blocks empty", { path: `/api/v1/tasks/${A}/blocks/`, auth: owner, headers: shared });
	await compare(g, "A blocked-by viewer", { path: `/api/v1/tasks/${A}/blocked-by/`, auth: makeAuth("viewer", "api"), headers: shared });
	await compare(g, "A blocks session", { path: `/api/v1/tasks/${A}/blocks/`, auth: makeAuth("owner", "session"), headers: shared });

	const r1 = await compare(g, "B blocks A", postDep(A, "blocked-by", { task: B }));
	await readAfter(g, "B blocks A", postDep(A, "blocked-by", { task: B }), r1);
	await compare(g, "B read after blocks", { path: `/api/v1/tasks/${B}/`, auth: owner, headers: shared });
	await compare(g, "B activity after blocks", { path: `/api/v1/tasks/${B}/activity/`, auth: owner, headers: shared });
	await compare(g, "A blocked-by list", { path: `/api/v1/tasks/${A}/blocked-by/`, auth: owner, headers: shared });
	await compare(g, "B blocks list", { path: `/api/v1/tasks/${B}/blocks/`, auth: owner, headers: shared });
	await compare(g, "duplicate link", postDep(A, "blocked-by", { task: B }));
	await compare(g, "self link", postDep(A, "blocked-by", { task: A }));
	await compare(g, "A blocks C", postDep(A, "blocks", { task: C }));
	await compare(g, "cycle C blocks B", postDep(C, "blocks", { task: B }));
	// string references
	await compare(g, "D blocks A hash string", postDep(A, "blocked-by", { task: `#${D}` }));
	await compare(g, "D blocks A plain string", postDep(A, "blocked-by", { task: `${D}` }));
	const E = await mk("E");
	const F = await mk("F");
	await compare(g, "F blocks E hash string", postDep(E, "blocked-by", { task: `#${F}` }));
	await compare(g, "E blocks D plain string", postDep(E, "blocked-by", { task: `${D}` }));
	// bad task refs
	for (const [label, body] of [
		["missing", {}], ["null", { task: null }], ["text", { task: "abc" }],
		["hash only", { task: "#" }], ["negative string", { task: "-1" }],
		["zero", { task: 0 }], ["negative num", { task: -1 }],
		["float", { task: 1.5 }], ["bool", { task: true }], ["list", { task: [1] }],
		["object", { task: { id: 1 } }], ["missing task id", { task: 999999 }],
	]) await compare(g, `bad ref ${label}`, postDep(A, "blocked-by", body));
	const otherWs = await mk("other ws", { headers: {} });
	await compare(g, "other workspace ref", postDep(A, "blocked-by", { task: otherWs }));

	// workspace/auth errors on link write
	for (const [label, extra] of [
		["viewer", { auth: makeAuth("viewer", "api") }],
		["outsider", { auth: makeAuth("outsider", "api") }],
		["agent", { auth: makeAuth("owner-agent", "api") }],
		["session", { auth: makeAuth("owner", "session") }],
		["oauth", { auth: makeAuth("owner", "oauth") }],
		["expired", { auth: makeAuth("owner", "oauth_expired") }],
		["wrong scope", { auth: makeAuth("owner", "oauth_wrong_scope") }],
		["no auth", { auth: undefined }],
		["wrong workspace", { headers: { "x-workspace-id": "10" } }],
		["nonexistent workspace", { headers: { "x-workspace-id": "9999" } }],
		["garbage workspace", { headers: { "x-workspace-id": "abc" } }],
	]) await compare(g, `link role ${label}`, postDep(A, "blocked-by", { task: otherWs }, extra));
	const G = await mk("G");
	const H = await mk("H");
	await compare(g, "member links", postDep(G, "blocked-by", { task: H }, { auth: member }));
	const I = await mk("I");
	const J = await mk("J");
	await compare(g, "session links", postDep(I, "blocked-by", { task: J }, { auth: makeAuth("owner", "session") }));

	// deletes
	const r2 = await compare(g, "unlink B from A", delDep(A, "blocked-by", B));
	await readAfter(g, "unlink B from A", delDep(A, "blocked-by", B), r2);
	await compare(g, "B read after unlink", { path: `/api/v1/tasks/${B}/`, auth: owner, headers: shared });
	await compare(g, "B activity after unlink", { path: `/api/v1/tasks/${B}/activity/`, auth: owner, headers: shared });
	await compare(g, "unlink again", delDep(A, "blocked-by", B));
	await compare(g, "unlink blocks C", delDep(A, "blocks", C));
	await compare(g, "unlink missing other", delDep(A, "blocked-by", 999999));
	await compare(g, "unlink zero other", delDep(A, "blocked-by", 0));
	await compare(g, "unlink non numeric other", delDep(A, "blocked-by", "abc"));
	await compare(g, "unlink viewer", delDep(A, "blocked-by", D, { auth: makeAuth("viewer", "api") }));
	await compare(g, "unlink outsider", delDep(A, "blocked-by", D, { auth: makeAuth("outsider", "api") }));
	await compare(g, "unlink no auth", delDep(A, "blocked-by", D, { auth: undefined }));
	await compare(g, "link GET method", { method: "GET", path: `/api/v1/tasks/${A}/blocked-by/`, auth: owner, headers: shared });
	await compare(g, "link PUT method", { method: "PUT", path: `/api/v1/tasks/${A}/blocked-by/`, auth: owner, headers: shared, body: { task: B } });
	await compare(g, "unlink POST method", { method: "POST", path: `/api/v1/tasks/${A}/blocked-by/${D}/`, auth: owner, headers: shared });
}

async function runMoveWs() {
	const g = group("move-workspace");
	const owner = makeAuth("owner", "api");
	const member = makeAuth("member", "api");
	const shared = { "x-workspace-id": "14" };
	const personal = { "x-workspace-id": "10" };
	const mk = async (label, body = {}, extra = {}) => {
		const res = await compare(g, `make ${label}`, {
			method: "POST", path: "/api/v1/tasks/", auth: "auth" in extra ? extra.auth : owner,
			headers: extra.headers ?? shared, body: { title: `MW ${label}`, ...body },
		});
		return res.d?.json?.id ?? res.w?.json?.id;
	};
	const mv = (body, extra = {}) => ({
		method: "POST", path: "/api/v1/tasks/move-workspace/",
		auth: "auth" in extra ? extra.auth : owner, headers: extra.headers ?? shared, body,
	});
	const readTask = (g2, label, id, auth, headers) => compare(g2, label, { path: `/api/v1/tasks/${id}/`, auth, headers });
	const readAct = (g2, label, id, auth, headers) => compare(g2, label, { path: `/api/v1/tasks/${id}/activity/`, auth, headers });

	// main move with fields, claim, assignee dropped, cross-workspace deps
	const T = await mk("main", {
		project: 30, assignee: 2, status: "in_progress", notes: "move me",
		tags: ["keep"], due_date: "2026-08-01", due_time: "09:30", recurrence_days: 4,
		custom_fields: { Priority: "Normal", Size: "M", "Waiting on": 2, Notes: "x" },
		field_reasons: { "Waiting on": "waiting" },
	});
	const U = await mk("blocker stays");
	const V = await mk("blocked stays");
	const W = await mk("moves too", { project: 30, assignee: 2 });
	await compare(g, "U blocks T", { method: "POST", path: `/api/v1/tasks/${T}/blocked-by/`, auth: owner, headers: shared, body: { task: U } });
	await compare(g, "T blocks V", { method: "POST", path: `/api/v1/tasks/${T}/blocks/`, auth: owner, headers: shared, body: { task: V } });
	await compare(g, "T blocks W", { method: "POST", path: `/api/v1/tasks/${T}/blocks/`, auth: owner, headers: shared, body: { task: W } });
	await compare(g, "owner claims T", { method: "POST", path: `/api/v1/tasks/${T}/claim/`, auth: owner, headers: shared, body: { lease_seconds: 120 } });
	const moved = await compare(g, "move T to owner personal", mv({ ids: [T], workspace: 10 }));
	await readTask(g, "T read in personal", T, owner, personal);
	await readAct(g, "T activity in personal", T, owner, personal);
	await readTask(g, "U read after T moved", U, owner, shared);
	await readAct(g, "U activity after T moved", U, owner, shared);
	await readTask(g, "V read after T moved", V, owner, shared);
	await readAct(g, "V activity after T moved", V, owner, shared);
	await compare(g, "T old workspace gone", { path: `/api/v1/tasks/${T}/`, auth: owner, headers: shared });
	await compare(g, "list personal", { path: "/api/v1/tasks/", auth: owner, headers: personal });

	// move T and W together? W still shared; move W to personal same project as T? T now personal
	const moved2 = await compare(g, "move W to personal", mv({ ids: [W], workspace: 10 }));
	await readTask(g, "W read personal", W, owner, personal);
	await readAct(g, "W activity personal", W, owner, personal);
	await readTask(g, "T read after W move", T, owner, personal);
	await readAct(g, "T activity after W move", T, owner, personal);

	// same workspace refile to project / inbox / same project
	const R = await mk("refile", { project: 30 });
	await compare(g, "refile R to inbox", mv({ ids: [R], workspace: 14 }));
	await compare(g, "R read after inbox", { path: `/api/v1/tasks/${R}/`, auth: owner, headers: shared });
	await compare(g, "R activity after inbox", { path: `/api/v1/tasks/${R}/activity/`, auth: owner, headers: shared });
	await compare(g, "refile R to project", mv({ ids: [R], project: 30 }));
	await compare(g, "refile R same project", mv({ ids: [R], project: 30 }));
	await compare(g, "R read after same", { path: `/api/v1/tasks/${R}/`, auth: owner, headers: shared });
	await compare(g, "R activity after same", { path: `/api/v1/tasks/${R}/activity/`, auth: owner, headers: shared });

	// to project in another workspace, assignee kept, archived/missing project
	const P = await mk("to project", { assignee: 1 });
	await writeAndRead(g, "move P to owner project", mv({ ids: [P], project: 32 }), { list: true });
	await readTask(g, "P read personal", P, owner, personal);
	await readAct(g, "P activity personal", P, owner, personal);
	const Q = await mk("query project");
	for (const [label, bodyFn] of [
		["archived project", (id) => ({ ids: [id], project: 31 })],
		["missing project", (id) => ({ ids: [id], project: 9999 })],
		["project zero", (id) => ({ ids: [id], project: 0 })],
		["project string", (id) => ({ ids: [id], project: "30" })],
		["project float", (id) => ({ ids: [id], project: 1.5 })],
		["project bool", (id) => ({ ids: [id], project: true })],
		["workspace string", (id) => ({ ids: [id], workspace: "10" })],
		["workspace float", (id) => ({ ids: [id], workspace: 1.5 })],
		["workspace bool", (id) => ({ ids: [id], workspace: true })],
		["workspace nonexistent", (id) => ({ ids: [id], workspace: 9999 })],
		["workspace other personal", (id) => ({ ids: [id], workspace: 11 })],
		["workspace zero", (id) => ({ ids: [id], workspace: 0 })],
		["workspace negative", (id) => ({ ids: [id], workspace: -1 })],
		["workspace public shared target", (id) => ({ ids: [id], workspace: 14 })],
	]) {
		const q = await mk(`dest ${label}`, {}, { headers: shared });
		await compare(g, `dest ${label}`, mv(bodyFn(q)));
	}

	// ids validation
	for (const [label, body] of [
		["missing ids", {}], ["ids null", { ids: null, workspace: 10 }],
		["ids empty", { ids: [], workspace: 10 }], ["ids string", { ids: "1", workspace: 10 }],
		["ids mixed", { ids: [Q, "1"], workspace: 10 }],
		["ids float", { ids: [1.5], workspace: 10 }], ["ids bool", { ids: [true], workspace: 10 }],
		["ids missing task", { ids: [Q, 999999], workspace: 10 }],
		["ids other workspace task", { ids: [Q, 108], workspace: 10 }],
		["both dest missing", { ids: [Q] }],
		["project null and workspace null", { ids: [Q], project: null }],
		["project null and workspace", { ids: [Q], project: null, workspace: 10 }],
		["project and workspace both", { ids: [Q], project: 32, workspace: 14 }],
	]) await compare(g, `ids ${label}`, mv(body));
	await readTask(g, "Q untouched", Q, owner, shared);

	// member moves between shared and member personal target; viewer target forbidden; viewer source forbidden
	const M = await mk("member move", { assignee: 2, custom_fields: { Priority: "Low" }, project: 30 });
	await compare(g, "member move to own personal", mv({ ids: [M], workspace: 11 }, { auth: member }));
	await readTask(g, "M read member personal", M, member, { "x-workspace-id": "11" });
	await readAct(g, "M activity member personal", M, member, { "x-workspace-id": "11" });
	const V1 = await mk("viewer source", {});
	await compare(g, "viewer cannot move from shared", mv({ ids: [V1], workspace: 12 }, { auth: makeAuth("viewer", "api") }));
	const V2 = await mk("viewer target", {}, { auth: makeAuth("viewer", "api"), headers: { "x-workspace-id": "12" } });
	await compare(g, "viewer cannot move to shared", mv({ ids: [V2], workspace: 14 }, { auth: makeAuth("viewer", "api"), headers: { "x-workspace-id": "12" } }));
	await readTask(g, "V2 still personal", V2, makeAuth("viewer", "api"), { "x-workspace-id": "12" });

	// outsider and auth errors
	for (const [label, extra] of [
		["outsider", { auth: makeAuth("outsider", "api") }],
		["expired", { auth: makeAuth("owner", "oauth_expired") }],
		["no auth", { auth: undefined }],
		["wrong scope", { auth: makeAuth("owner", "oauth_wrong_scope") }],
		["wrong workspace header", { headers: { "x-workspace-id": "10" } }],
		["nonexistent workspace header", { headers: { "x-workspace-id": "9999" } }],
		["garbage workspace header", { headers: { "x-workspace-id": "abc" } }],
	]) await compare(g, `auth ${label}`, mv({ ids: [Q], workspace: 10 }, extra));
	await compare(g, "member move via session", mv({ ids: [V1], workspace: 11 }, { auth: makeAuth("member", "session") }));
	await compare(g, "member move via oauth", mv({ ids: [V1], workspace: 11 }, { auth: makeAuth("owner", "oauth") }));
	await compare(g, "move method GET", { method: "GET", path: "/api/v1/tasks/move-workspace/", auth: owner, headers: shared });
}

async function runActivity() {
	const g = group("activity");
	const owner = makeAuth("owner", "api");
	const shared = { "x-workspace-id": "14" };
	const mk = async (label, body = {}, extra = {}) => {
		const res = await compare(g, `make ${label}`, {
			method: "POST", path: "/api/v1/tasks/", auth: "auth" in extra ? extra.auth : owner,
			headers: extra.headers ?? shared, body: { title: `Act ${label}`, ...body },
		});
		return res.d?.json?.id ?? res.w?.json?.id;
	};
	// seeded task activity, custom field label, empty activity
	await compare(g, "seed 100 activity", { path: "/api/v1/tasks/100/activity/", auth: owner, headers: shared });
	await compare(g, "seed 100 activity session", { path: "/api/v1/tasks/100/activity/", auth: makeAuth("owner", "session"), headers: shared });
	await compare(g, "seed 103 empty activity", { path: "/api/v1/tasks/103/activity/", auth: owner, headers: shared });
	await compare(g, "seed 108 personal empty", { path: "/api/v1/tasks/108/activity/", auth: owner });
	await compare(g, "seed 100 activity viewer", { path: "/api/v1/tasks/100/activity/", auth: makeAuth("viewer", "api"), headers: shared });
	await compare(g, "seed 100 activity wrong ws", { path: "/api/v1/tasks/100/activity/", auth: owner });

	// deleted task still answers with right workspace
	const D = await mk("deleted");
	await compare(g, "delete D", { method: "DELETE", path: `/api/v1/tasks/${D}/`, auth: owner, headers: shared });
	await compare(g, "deleted D activity shared", { path: `/api/v1/tasks/${D}/activity/`, auth: owner, headers: shared });
	await compare(g, "deleted D activity default", { path: `/api/v1/tasks/${D}/activity/`, auth: owner });
	await compare(g, "deleted D activity session", { path: `/api/v1/tasks/${D}/activity/`, auth: makeAuth("owner", "session"), headers: shared });

	// activity from writes and long unicode truncation
	const T = await mk("long title", { title: "é".repeat(300) });
	await compare(g, "long title activity", { path: `/api/v1/tasks/${T}/activity/`, auth: owner, headers: shared });
	await compare(g, "long title update", { method: "PATCH", path: `/api/v1/tasks/${T}/`, auth: owner, headers: shared, body: { title: "✨".repeat(300) } });
	await compare(g, "long title update activity", { path: `/api/v1/tasks/${T}/activity/`, auth: owner, headers: shared });

	// recurrence spawn system activity
	const rec = await mk("recurring", { recurrence_days: 2, recurrence_from: "completion", custom_fields: { "Waiting on": 2 }, field_reasons: { "Waiting on": "once" } });
	await compare(g, "complete recurring", { method: "PATCH", path: `/api/v1/tasks/${rec}/`, auth: owner, headers: shared, body: { status: "done" } });
	const listRes = await compare(g, "list after recurring", { path: "/api/v1/tasks/", auth: owner, headers: shared });
	const arr = listRes.d?.json ?? [];
	const spawned = arr.find((t) => t.title === "Act recurring" && t.status === "backlog" && t.id !== rec);
	if (spawned) {
		await compare(g, "spawned read", { path: `/api/v1/tasks/${spawned.id}/`, auth: owner, headers: shared });
		await compare(g, "spawned activity", { path: `/api/v1/tasks/${spawned.id}/activity/`, auth: owner, headers: shared });
	}

	// auth and ids
	for (const [label, extra] of [
		["viewer", { auth: makeAuth("viewer", "api") }],
		["outsider", { auth: makeAuth("outsider", "api") }],
		["agent", { auth: makeAuth("owner-agent", "api") }],
		["session", { auth: makeAuth("owner", "session") }],
		["oauth", { auth: makeAuth("owner", "oauth") }],
		["expired", { auth: makeAuth("owner", "oauth_expired") }],
		["wrong scope", { auth: makeAuth("owner", "oauth_wrong_scope") }],
		["no auth", { auth: undefined }],
		["wrong workspace", { headers: { "x-workspace-id": "10" } }],
		["nonexistent workspace", { headers: { "x-workspace-id": "9999" } }],
		["garbage workspace", { headers: { "x-workspace-id": "abc" } }],
	]) await compare(g, `activity ${label}`, { path: `/api/v1/tasks/${T}/activity/`, auth: "auth" in extra ? extra.auth : owner, headers: extra.headers ?? shared });
	for (const id of ["999999", "abc", "0", "-1"]) {
		await compare(g, `activity id ${id}`, { path: `/api/v1/tasks/${id}/activity/`, auth: owner, headers: shared });
	}
	for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
		await compare(g, `activity ${method}`, { method, path: `/api/v1/tasks/${T}/activity/`, auth: owner, headers: shared, body: {} });
	}
}

async function runOAuthMeta() {
	const g = group("oauth meta");
	allow("oauth meta", "oauthapps *", "/o/applications/* is removed in the port", "RULES.md Decided 2026-12-26: vJournal's /o/applications/* goes (same for vTodo)");
	allow("oauth meta", "GET /.well-known/oauth-authorization-server", "issuer is this host + /o for metadata per host", "ADDRESSES.md section 2 (issuer per host is <origin>/o)");
	allow("oauth meta", "GET /o/.well-known/oauth-authorization-server/o", "issuer is this host + /o for metadata per host", "ADDRESSES.md section 2 (issuer per host is <origin>/o)");
	allow("oauth meta", "GET /.well-known/oauth-protected-resource", "root protected-resource metadata names this host's MCP resource", "ADDRESSES.md section 2 (MCP resource <new>/mcp)");
	allow("oauth meta", "POST /.well-known/oauth-authorization-server", "metadata is GET only in the port (405); Django CSRF rejects before the view", "CONTRACT section 4 / dev/check_t03.mjs metadata GET only");
	allow("oauth meta", "POST /.well-known/oauth-protected-resource", "metadata is GET only in the port (405); Django CSRF rejects before the view", "CONTRACT section 4 / dev/check_t03.mjs metadata GET only");
	allow("oauth meta", "GET /.well-known/oauth-protected-resource/mcp", "MCP metadata sets Cache-Control public,max-age=3600 like FastMCP does on the ASGI MCP host; the WSGI comparison server omits it", "CONTRACT / Django FastMCP metadata cache header");
	for (const p of [
		"/.well-known/oauth-authorization-server",
		"/o/.well-known/oauth-authorization-server",
		"/.well-known/oauth-authorization-server/o",
		"/o/.well-known/oauth-authorization-server/o",
		"/.well-known/oauth-protected-resource",
		"/o/.well-known/oauth-protected-resource",
		"/.well-known/oauth-protected-resource/mcp",
		"/o/.well-known/oauth-protected-resource/mcp",
		"/o/.well-known/openid-configuration",
		"/o/.well-known/openid-configuration/",
		"/o/.well-known/jwks.json",
		"/o/userinfo/",
		"/o/logout/",
		"/o/authorized_tokens/",
	]) {
		await compare(g, `GET ${p}`, { path: p });
	}
	for (const p of ["/.well-known/oauth-authorization-server", "/.well-known/oauth-protected-resource", "/o/authorize/", "/o/token/", "/o/device-authorization/", "/o/device/", "/o/register/", "/o/revoke_token/", "/o/introspect/"]) {
		await compare(g, `POST ${p}`, { method: "POST", path: p, form: {} });
	}
	for (const [method, p] of [
		["GET", "/o/applications/"],
		["POST", "/o/applications/"],
		["GET", "/o/applications/register/"],
		["POST", "/o/applications/register/"],
		["GET", "/o/applications/999999/"],
		["POST", "/o/applications/999999/"],
		["DELETE", "/o/applications/999999/"],
		["POST", "/o/applications/999999/delete/"],
		["POST", "/o/applications/999999/update/"],
	]) {
		await compare(g, `oauthapps ${method} ${p}`, { method, path: p, auth: makeAuth("owner", "session") });
	}
	// OIDC/OAuth routes with methods/login
	await compare(g, "authorize GET no params", { path: "/o/authorize/" });
	await compare(g, "authorize GET login redirect", { path: "/o/authorize/?client_id=conf-app&response_type=code", auth: makeAuth("owner", "session") });
	await compare(g, "device GET login redirect", { path: "/o/device/" });
	await compare(g, "device GET empty login", { path: "/o/device/", auth: makeAuth("owner", "session") });
	await compare(g, "device-confirm 404", { path: "/o/device-confirm/vchat/ABCD-EFGH" });
	await compare(g, "device-grant-status 404", { path: "/o/device-grant-status/vchat/ABCD-EFGH" });
}

function normOAuth(v) {
	if (Array.isArray(v)) return v.map(normOAuth);
	if (v && typeof v === "object") {
		const o = {};
		for (const k of Object.keys(v)) {
			if (["access_token", "refresh_token", "device_code", "user_code", "client_secret", "registration_access_token"].includes(k)) o[k] = `<${k}>`;
			else if (k === "client_id") o[k] = v[k] === "vchat" ? "vchat" : "<client_id>";
			else if (k === "client_id_issued_at") o[k] = "<now_epoch>";
			else if (k === "expires_in" && typeof v[k] === "number") {
				// Access/refresh lifetimes are wall-clock seconds; the two servers
				// truncate at slightly different instants, so allow a few seconds.
				o[k] = `<expires_in:${Math.round(v[k] / 10) * 10}>`;
			}
			else if (["exp", "iat"].includes(k) && typeof v[k] === "number") {
				const delta = Math.round(v[k] - activeNow);
				o[k] = delta >= -300 && delta <= 90000 ? `<now${delta >= 0 ? "+" : ""}${delta}>` : v[k];
			} else o[k] = normOAuth(v[k]);
		}
		return o;
	}
	if (typeof v === "string") {
		return v
			.replace(/(\/o\/register\/)[^/]+\//g, "$1<client_id>/")
			.replace(/([?&]code=)[^&]+/g, "$1<code>")
			.replace(/([?&]user_code=)[^&]+/g, "$1<user_code>")
			.replace(/\/o\/device\/\?user_code=[A-Z0-9-]+/g, "/o/device/?user_code=<user_code>");
	}
	return v;
}

function base64url(b) {
	return Buffer.from(b).toString("base64url");
}
async function pkcePair(verifier) {
	const digest = crypto.createHash("sha256").update(verifier).digest();
	return { verifier, challenge: base64url(digest) };
}

async function runOAuthDcr() {
	const g = group("oauth dcr");
	const opts = { norm: normOAuth };
	const regBody = { client_name: "Compare DCR", redirect_uris: ["https://client.example/cb"], grant_types: ["authorization_code", "refresh_token"], response_types: ["code"], token_endpoint_auth_method: "none", scope: "tasks" };
	const reg = await compare(g, "register public", { method: "POST", path: "/o/register/", body: regBody }, opts);
	const dcr = { d: reg.d.json, w: reg.w.json };
	await compare(g, "register device rejected", {
		method: "POST", path: "/o/register/", body: { client_name: "Bad", grant_types: ["urn:ietf:params:oauth:grant-type:device_code"], token_endpoint_auth_method: "none" },
	}, opts);
	await compare(g, "register device mixed rejected", {
		method: "POST", path: "/o/register/", body: { client_name: "Bad2", grant_types: ["authorization_code", "urn:ietf:params:oauth:grant-type:device_code"], token_endpoint_auth_method: "none" },
	}, opts);
	await compare(g, "register malformed JSON", { method: "POST", path: "/o/register/", body: "{bad", headers: { "content-type": "application/json" } }, opts);
	await compare(g, "register array body", { method: "POST", path: "/o/register/", body: [], headers: { "content-type": "application/json" } }, opts);
	await compare(g, "register null body", { method: "POST", path: "/o/register/", body: "null", headers: { "content-type": "application/json" } }, opts);
	await compare(g, "register missing redirect", {
		method: "POST", path: "/o/register/", body: { client_name: "NoRedirect", token_endpoint_auth_method: "none" },
	}, opts);
	await compare(g, "register bad auth method", {
		method: "POST", path: "/o/register/", body: { client_name: "BadAuth", redirect_uris: ["https://client.example/cb"], token_endpoint_auth_method: "weird" },
	}, opts);
	await compare(g, "register GET", { path: "/o/register/" }, opts);
	await compare(g, "register PUT", { method: "PUT", path: "/o/register/", body: regBody }, opts);
	const conf = await compare(g, "register confidential", {
		method: "POST", path: "/o/register/",
		body: { client_name: "Compare Secret", redirect_uris: ["https://client.example/cb"], grant_types: ["authorization_code", "refresh_token"], response_types: ["code"], token_endpoint_auth_method: "client_secret_basic", scope: "tasks" },
	}, opts);
	// management PUT with each side's registration access token
	const putSpec = (side) => ({
		method: "PUT", path: `/o/register/${side === "django" ? dcr.d.client_id : dcr.w.client_id}/`,
		headers: { authorization: `Bearer ${side === "django" ? dcr.d.registration_access_token : dcr.w.registration_access_token}`, "content-type": "application/json" },
		body: { client_name: "Renamed DCR", redirect_uris: ["https://client.example/cb", "https://client.example/cb2"], grant_types: ["authorization_code", "refresh_token"], response_types: ["code"], token_endpoint_auth_method: "none", scope: "tasks" },
	});
	const putRes = await compare(g, "manage PUT", putSpec, opts);
	if (putRes.d?.json?.registration_access_token) {
		dcr.d.registration_access_token = putRes.d.json.registration_access_token;
		dcr.w.registration_access_token = putRes.w.json.registration_access_token;
	}
	const putSpec2 = (side) => ({
		...putSpec(side),
		headers: { authorization: `Bearer ${side === "django" ? dcr.d.registration_access_token : dcr.w.registration_access_token}`, "content-type": "application/json" },
	});
	await compare(g, "manage PUT device rejected", (side) => ({
		...putSpec2(side), body: { ...putSpec2(side).body, grant_types: ["urn:ietf:params:oauth:grant-type:device_code"] },
	}), opts);
	await compare(g, "manage PUT bad token", { method: "PUT", path: `/o/register/${dcr.d.client_id}/`, headers: { authorization: "Bearer wrong", "content-type": "application/json" }, body: putSpec("django").body }, opts);
	await compare(g, "manage PUT missing token", { method: "PUT", path: `/o/register/${dcr.d.client_id}/`, headers: { "content-type": "application/json" }, body: putSpec("django").body }, opts);
	await compare(g, "manage GET", (side) => ({ path: `/o/register/${side === "django" ? dcr.d.client_id : dcr.w.client_id}/`, headers: { authorization: `Bearer ${side === "django" ? dcr.d.registration_access_token : dcr.w.registration_access_token}` } }), opts);
	await compare(g, "manage PUT unknown client", (side) => ({
		method: "PUT", path: "/o/register/no-such-client/",
		headers: { authorization: `Bearer ${side === "django" ? dcr.d.registration_access_token : dcr.w.registration_access_token}`, "content-type": "application/json" },
		body: putSpec(side).body,
	}), opts);
	// make the confidential registration available to token/authorize tests
	api.oauthDcr = { d: dcr.d, w: dcr.w, conf: { d: conf.d.json, w: conf.w.json } };
}

const PKCE_VERIFIER = "compare-verifier-0123456789abcdefghijklmnopqrstuvwxyzABCDEFG";
const PKCE_CHALLENGE = base64url(crypto.createHash("sha256").update(PKCE_VERIFIER).digest());

function codeFromLocation(loc) {
	try { return new URL(loc, "https://todo.crowder.cloud").searchParams.get("code"); } catch { return null; }
}

function authorizeQuery(overrides = {}) {
	const o = {
		client_id: "conf-app",
		redirect_uri: "https://client.example.test/cb",
		response_type: "code",
		scope: "tasks",
		state: "st8",
		code_challenge: PKCE_CHALLENGE,
		code_challenge_method: "S256",
		...overrides,
	};
	const p = new URLSearchParams();
	for (const [k, v] of Object.entries(o)) if (v !== null && v !== undefined) p.set(k, v);
	return `/o/authorize/?${p.toString()}`;
}

function authorizeForm(overrides = {}) {
	const o = {
		allow: "Authorize",
		client_id: "conf-app",
		redirect_uri: "https://client.example.test/cb",
		response_type: "code",
		scope: "tasks",
		state: "st8",
		code_challenge: PKCE_CHALLENGE,
		code_challenge_method: "S256",
		nonce: "",
		resource: "",
		...overrides,
	};
	return Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined && v !== null));
}

async function authorizeCode(g, label, formOverrides = {}, extra = {}) {
	const auth = extra.auth ?? makeAuth("owner", "session");
	const res = await compare(g, label, {
		method: "POST", path: "/o/authorize/", auth, form: authorizeForm(formOverrides),
	}, { norm: normOAuth });
	const code = { d: codeFromLocation(res.d.location), w: codeFromLocation(res.w.location) };
	return { res, code };
}

async function runOAuthAuthorize() {
	const g = group("oauth authorize");
	allow("oauth authorize", "POST bad client", "unknown client POST is a Django 500; the port returns the 400 error page", "port/BUGS.md #13");
	const opts = { norm: normOAuth };
	const ses = makeAuth("owner", "session");
	const get = async (label, path, extra = {}) => compare(g, label, { path, auth: "auth" in extra ? extra.auth : ses }, opts);
	// RFC 8252 loopback redirect URIs: http://127.0.0.1 and http://[::1] allow any port,
	// while hostname, path, query, scheme and all other addresses still must match exactly.
	const loopReg = await compare(g, "POST register loopback app", {
		method: "POST", path: "/o/register/",
		body: {
			client_name: "Loopback App",
			redirect_uris: [
				"http://127.0.0.1:5000/cb",
				"http://[::1]:5000/cb",
				"http://localhost:5000/loc",
				"https://127.0.0.1:5000/tls",
				"http://127.0.0.1.evil.com:5000/evil",
				"http://127.0.0.1:5000/q?x=1",
			],
			grant_types: ["authorization_code", "refresh_token"],
			response_types: ["code"],
			token_endpoint_auth_method: "none",
			scope: "tasks",
		},
	}, opts);
	const loopId = { django: loopReg.d?.json?.client_id, worker: loopReg.w?.json?.client_id };
	const getLoop = async (label, uri) => {
		await compare(g, label, (side) => ({
			path: authorizeQuery({ client_id: loopId[side], redirect_uri: uri }), auth: ses,
		}), opts);
	};
	for (const [label, uri] of [
		["loopback 127 other port", "http://127.0.0.1:5001/cb"],
		["loopback 127 no port", "http://127.0.0.1/cb"],
		["loopback 127 max port", "http://127.0.0.1:65535/cb"],
		["loopback 127 other path", "http://127.0.0.1:5000/other"],
		["loopback 127 trailing slash", "http://127.0.0.1:5000/cb/"],
		["loopback 127 evil suffix", "http://127.0.0.1.evil.com:5000/cb"],
		["loopback 127 userinfo", "http://user@127.0.0.1:5000/cb"],
		["loopback 127 fragment", "http://127.0.0.1:5000/cb#frag"],
		["loopback 127 query mismatch", "http://127.0.0.1:5000/cb?x=2"],
		["loopback 127 empty query", "http://127.0.0.1:5000/cb?"],
		["loopback 127 query exact", "http://127.0.0.1:5000/q?x=1"],
		["loopback 127 query other port", "http://127.0.0.1:5001/q?x=1"],
		["loopback ipv6 other port", "http://[::1]:5001/cb"],
		["loopback ipv6 no port", "http://[::1]/cb"],
		["loopback ipv6 other host", "http://[::2]:5000/cb"],
		["localhost other port", "http://localhost:5001/loc"],
		["localhost exact", "http://localhost:5000/loc"],
		["https 127 other port", "https://127.0.0.1:5001/tls"],
		["https 127 exact", "https://127.0.0.1:5000/tls"],
		["http cannot match https", "http://127.0.0.1:5000/tls"],
		["evil host other port", "http://127.0.0.1.evil.com:5001/evil"],
		["evil host exact", "http://127.0.0.1.evil.com:5000/evil"],
	]) await getLoop(`GET ${label}`, uri);
	await get("GET consent conf", authorizeQuery());
	await get("GET consent public", authorizeQuery({
		client_id: "public-app", redirect_uri: "https://public.example.test/cb",
	}));
	await get("GET no auth", authorizeQuery(), { auth: undefined });
	await get("GET no auth bad client", authorizeQuery({ client_id: "nope" }), { auth: undefined });
	await get("GET no auth prompt none", `${authorizeQuery()}&prompt=none`, { auth: undefined });
	await get("GET prompt none valid", `${authorizeQuery()}&prompt=none`);
	await get("GET prompt login no auth", `${authorizeQuery()}&prompt=login`, { auth: undefined });
	await get("GET prompt create auth", `${authorizeQuery()}&prompt=create`);
	await get("GET unknown client", authorizeQuery({ client_id: "nope" }));
	await get("GET missing client_id", authorizeQuery({ client_id: null }));
	await get("GET missing redirect_uri", authorizeQuery({ redirect_uri: null }));
	await get("GET bad redirect host", authorizeQuery({ redirect_uri: "https://evil.example/cb" }));
	await get("GET extra path redirect", authorizeQuery({ redirect_uri: "https://client.example.test/cb?x=1" }));
	await get("GET bad response_type", authorizeQuery({ response_type: "token" }));
	await get("GET missing response_type", authorizeQuery({ response_type: null }));
	await get("GET bad scope", authorizeQuery({ scope: "admin" }));
	await get("GET mixed scope", authorizeQuery({ scope: "tasks admin" }));
	await get("GET read scope", authorizeQuery({ scope: "read" }));
	await get("GET empty scope", authorizeQuery({ scope: "" }));
	await get("GET missing scope", authorizeQuery({ scope: null }));
	await get("GET missing pkce", authorizeQuery({ code_challenge: null, code_challenge_method: null }));
	await get("GET pkce plain", authorizeQuery({ code_challenge_method: "plain" }));
	await get("GET pkce bad method", authorizeQuery({ code_challenge_method: "foo" }));
	await get("GET pkce method no challenge", authorizeQuery({ code_challenge: null }));
	await get("GET valid resource", authorizeQuery({ resource: "https://todo.crowder.cloud/mcp" }));
	await get("GET second resource", authorizeQuery({ resource: "https://other.example/mcp" }));
	await get("GET invalid resource", authorizeQuery({ resource: "not-a-url" }));
	await get("GET invalid resource with hash", authorizeQuery({ resource: "https://todo.crowder.cloud/mcp#x" }));
	await get("GET device client authorize", authorizeQuery({
		client_id: "vchat", redirect_uri: "https://client.example.test/cb",
	}));
	await get("GET approval prompt auto", `${authorizeQuery()}&approval_prompt=auto`);
	await get("GET approval prompt auto public", `${authorizeQuery({
		client_id: "public-app", redirect_uri: "https://public.example.test/cb",
	})}&approval_prompt=auto`);
	// Repeated resource query parameters.
	await get("GET repeated resources", `/o/authorize/?${new URLSearchParams({
		client_id: "conf-app", redirect_uri: "https://client.example.test/cb",
		response_type: "code", scope: "tasks", state: "st8",
		code_challenge: PKCE_CHALLENGE, code_challenge_method: "S256",
	}).toString()}&resource=${encodeURIComponent("https://todo.crowder.cloud/mcp")}&resource=${encodeURIComponent("https://other.example/mcp")}`);

	const approveConf = await authorizeCode(g, "POST approve conf");
	const approvePublic = await authorizeCode(g, "POST approve public", {
		client_id: "public-app", redirect_uri: "https://public.example.test/cb",
	});
	await authorizeCode(g, "POST approve with state query", {}, {});
	await compare(g, "POST deny", { method: "POST", path: "/o/authorize/", auth: ses, form: authorizeForm({ allow: undefined }) }, opts);
	await compare(g, "POST allow false", { method: "POST", path: "/o/authorize/", auth: ses, form: authorizeForm({ allow: "false" }) }, opts);
	await compare(g, "POST allow 0", { method: "POST", path: "/o/authorize/", auth: ses, form: authorizeForm({ allow: "0" }) }, opts);
	await compare(g, "POST bad client", { method: "POST", path: "/o/authorize/", auth: ses, form: authorizeForm({ client_id: "nope" }) }, opts);
	await compare(g, "POST bad redirect", { method: "POST", path: "/o/authorize/", auth: ses, form: authorizeForm({ redirect_uri: "https://evil.example/cb" }) }, opts);
	await compare(g, "POST missing pkce", { method: "POST", path: "/o/authorize/", auth: ses, form: authorizeForm({ code_challenge: "", code_challenge_method: "" }) }, opts);
	await compare(g, "POST pkce plain", { method: "POST", path: "/o/authorize/", auth: ses, form: authorizeForm({ code_challenge_method: "plain" }) }, opts);
	await compare(g, "POST bad scope", { method: "POST", path: "/o/authorize/", auth: ses, form: authorizeForm({ scope: "admin" }) }, opts);
	await compare(g, "POST invalid resource", { method: "POST", path: "/o/authorize/", auth: ses, form: authorizeForm({ resource: "not-a-url" }) }, opts);
	await compare(g, "POST valid resource", { method: "POST", path: "/o/authorize/", auth: ses, form: authorizeForm({ resource: "https://todo.crowder.cloud/mcp" }) }, opts);
	await compare(g, "POST no auth", { method: "POST", path: "/o/authorize/", form: authorizeForm() }, opts);
	// Missing CSRF: session cookie without token/origin.
	await compare(g, "POST missing csrf", {
		method: "POST", path: "/o/authorize/",
		auth: { kind: "rawcookie", django: `sessionid=${seed.users.owner.session.django}`, port: `__Host-sessionid=${seed.users.owner.session.port}` },
		form: authorizeForm(),
	}, opts);
	api.oauthAuthorize = { approveConf, approvePublic };
}

async function runOAuthToken() {
	const g = group("oauth token");
	const opts = { norm: normOAuth };
	const basic = `Basic ${Buffer.from("conf-app:compare-secret").toString("base64")}`;
	const badBasic = `Basic ${Buffer.from("conf-app:wrong-secret").toString("base64")}`;
	const unknownBasic = `Basic ${Buffer.from("nope:whatever").toString("base64")}`;
	const tokenCall = (label, formFn, headers) => compare(g, label, (side) => ({
		method: "POST", path: "/o/token/",
		form: typeof formFn === "function" ? formFn(side) : formFn,
		...(headers ? { headers: typeof headers === "function" ? headers(side) : headers } : {}),
	}), opts);
	const mint = async (label, overrides = {}) => {
		const r = await authorizeCode(g, label, overrides);
		return r.code;
	};
	const pubMint = { client_id: "public-app", redirect_uri: "https://public.example.test/cb" };
	const sideCode = (c, side) => (side === "django" ? c.d : c.w);

	const pubCode = await mint("mint public", pubMint);
	const pub = await tokenCall("exchange public", (side) => ({
		grant_type: "authorization_code", code: sideCode(pubCode, side),
		redirect_uri: "https://public.example.test/cb", client_id: "public-app",
		code_verifier: PKCE_VERIFIER,
	}));
	await tokenCall("reuse public code", (side) => ({
		grant_type: "authorization_code", code: sideCode(pubCode, side),
		redirect_uri: "https://public.example.test/cb", client_id: "public-app",
		code_verifier: PKCE_VERIFIER,
	}));
	const confCode = await mint("mint conf");
	const conf = await tokenCall("exchange conf basic", (side) => ({
		grant_type: "authorization_code", code: sideCode(confCode, side),
		redirect_uri: "https://client.example.test/cb", code_verifier: PKCE_VERIFIER,
	}), { authorization: basic });
	const confBodyCode = await mint("mint conf body auth");
	await tokenCall("exchange conf body auth", (side) => ({
		grant_type: "authorization_code", code: sideCode(confBodyCode, side),
		redirect_uri: "https://client.example.test/cb", code_verifier: PKCE_VERIFIER,
		client_id: "conf-app", client_secret: "compare-secret",
	}));

	// authorization_code error cases, each with a fresh grant where needed
	const confMint = {};
	const badVerifierCode = await mint("mint bad verifier");
	await tokenCall("bad verifier", (side) => ({
		grant_type: "authorization_code", code: sideCode(badVerifierCode, side),
		redirect_uri: "https://public.example.test/cb", client_id: "public-app",
		code_verifier: "wrong-verifier-0123456789abcdefghijklmnopqrstuvwxyz",
	}), {});
	const missingVerifierCode = await mint("mint missing verifier", pubMint);
	await tokenCall("missing verifier", (side) => ({
		grant_type: "authorization_code", code: sideCode(missingVerifierCode, side),
		redirect_uri: "https://public.example.test/cb", client_id: "public-app",
	}));
	const wrongRedirectCode = await mint("mint wrong redirect");
	await tokenCall("wrong redirect", (side) => ({
		grant_type: "authorization_code", code: sideCode(wrongRedirectCode, side),
		redirect_uri: "https://client.example.test/other", code_verifier: PKCE_VERIFIER,
	}), { authorization: basic });
	const wrongClientCode = await mint("mint wrong client code", pubMint);
	await tokenCall("wrong client for code", (side) => ({
		grant_type: "authorization_code", code: sideCode(wrongClientCode, side),
		redirect_uri: "https://public.example.test/cb", code_verifier: PKCE_VERIFIER,
	}), { authorization: basic });
	await tokenCall("missing code", {
		grant_type: "authorization_code", redirect_uri: "https://public.example.test/cb",
		client_id: "public-app", code_verifier: PKCE_VERIFIER,
	});
	await tokenCall("unknown code", {
		grant_type: "authorization_code", code: "no-such-code",
		redirect_uri: "https://public.example.test/cb", client_id: "public-app",
		code_verifier: PKCE_VERIFIER,
	});
	await tokenCall("missing redirect in token", (side) => ({
		grant_type: "authorization_code", code: sideCode(missingVerifierCode, side),
		client_id: "public-app", code_verifier: PKCE_VERIFIER,
	}));
	const noClientCode = await mint("mint no client", pubMint);
	await tokenCall("missing client", (side) => ({
		grant_type: "authorization_code", code: sideCode(noClientCode, side),
		redirect_uri: "https://public.example.test/cb", code_verifier: PKCE_VERIFIER,
	}));
	await tokenCall("unknown client", {
		grant_type: "authorization_code", code: "irrelevant",
		redirect_uri: "https://public.example.test/cb", client_id: "nope",
		code_verifier: PKCE_VERIFIER,
	});
	await tokenCall("conf wrong secret", (side) => ({
		grant_type: "authorization_code", code: sideCode(noClientCode, side),
		redirect_uri: "https://public.example.test/cb", code_verifier: PKCE_VERIFIER,
	}), { authorization: badBasic });
	await tokenCall("conf missing secret", (side) => ({
		grant_type: "authorization_code", code: sideCode(noClientCode, side),
		redirect_uri: "https://public.example.test/cb", code_verifier: PKCE_VERIFIER,
		client_id: "conf-app",
	}));
	await tokenCall("unsupported grant", { grant_type: "client_credentials" }, { authorization: basic });
	await tokenCall("unknown grant", { grant_type: "nonsense" });
	await tokenCall("missing grant type", {});
	await tokenCall("password grant", { grant_type: "password", username: "owner", password: "x" });
	await compare(g, "token GET", { path: "/o/token/" }, opts);
	await compare(g, "token PUT", { method: "PUT", path: "/o/token/", form: {} }, opts);

	// resource indicators on the token exchange
	const resCode = await mint("mint resource", { resource: "https://todo.crowder.cloud/mcp" });
	await tokenCall("resource same", (side) => ({
		grant_type: "authorization_code", code: sideCode(resCode, side),
		redirect_uri: "https://client.example.test/cb", code_verifier: PKCE_VERIFIER,
		resource: "https://todo.crowder.cloud/mcp",
	}), { authorization: basic });
	const resCode2 = await mint("mint resource narrow", { resource: "https://todo.crowder.cloud/mcp" });
	await tokenCall("resource escalate", (side) => ({
		grant_type: "authorization_code", code: sideCode(resCode2, side),
		redirect_uri: "https://client.example.test/cb", code_verifier: PKCE_VERIFIER,
		resource: "https://other.example/mcp",
	}), { authorization: basic });
	const plainCode = await mint("mint no resource");
	await tokenCall("resource added", (side) => ({
		grant_type: "authorization_code", code: sideCode(plainCode, side),
		redirect_uri: "https://client.example.test/cb", code_verifier: PKCE_VERIFIER,
		resource: "https://todo.crowder.cloud/mcp",
	}), { authorization: basic });
	const badResCode = await mint("mint bad resource", { resource: "https://todo.crowder.cloud/mcp" });
	await tokenCall("resource invalid", (side) => ({
		grant_type: "authorization_code", code: sideCode(badResCode, side),
		redirect_uri: "https://client.example.test/cb", code_verifier: PKCE_VERIFIER,
		resource: "not-a-url",
	}), { authorization: basic });

	// refresh tokens from the exchanges above
	const pubAcc = { d: pub.d.json?.access_token, w: pub.w.json?.access_token };
	const pubRef = { d: pub.d.json?.refresh_token, w: pub.w.json?.refresh_token };
	const confRef = { d: conf.d.json?.refresh_token, w: conf.w.json?.refresh_token };
	const sideTok = (o, side) => (side === "django" ? o.d : o.w);
	await tokenCall("refresh public grace", (side) => ({
		grant_type: "refresh_token", refresh_token: sideTok(pubRef, side), client_id: "public-app",
	}));
	await tokenCall("refresh conf grace", (side) => ({
		grant_type: "refresh_token", refresh_token: sideTok(confRef, side),
	}), { authorization: basic });
	await tokenCall("refresh conf wrong secret", (side) => ({
		grant_type: "refresh_token", refresh_token: sideTok(confRef, side),
	}), { authorization: badBasic });
	await tokenCall("refresh wrong client", (side) => ({
		grant_type: "refresh_token", refresh_token: sideTok(pubRef, side),
	}), { authorization: basic });
	await tokenCall("refresh unknown token", {
		grant_type: "refresh_token", refresh_token: "no-such-refresh", client_id: "public-app",
	});
	await tokenCall("refresh missing token", { grant_type: "refresh_token", client_id: "public-app" });
	await tokenCall("refresh missing client", (side) => ({
		grant_type: "refresh_token", refresh_token: sideTok(pubRef, side),
	}));
	await tokenCall("refresh revoked seed", {
		grant_type: "refresh_token", refresh_token: "refresh-owner-revoked",
	}, { authorization: basic });
	const probe = await tokenCall("refresh seeded active", {
		grant_type: "refresh_token", refresh_token: "refresh-probe-active",
	}, { authorization: basic });
	const probeRef = { d: probe.d.json?.refresh_token, w: probe.w.json?.refresh_token };
	await tokenCall("refresh seeded grace", (side) => ({
		grant_type: "refresh_token", refresh_token: sideTok(probeRef, side),
	}), { authorization: basic });
	await tokenCall("refresh unknown client auth", {
		grant_type: "refresh_token", refresh_token: "refresh-owner-revoked",
	}, { authorization: unknownBasic });
	void confMint;
	void pubAcc;
}

async function runOAuthIntrospect() {
	const g = group("oauth introspect");
	const opts = { norm: normOAuth };
	const basic = `Basic ${Buffer.from("conf-app:compare-secret").toString("base64")}`;
	const badBasic = `Basic ${Buffer.from("conf-app:wrong-secret").toString("base64")}`;
	const unknownBasic = `Basic ${Buffer.from("nope:whatever").toString("base64")}`;
	const introspect = (label, form, headers) => compare(g, label, (side) => ({
		method: "POST", path: "/o/introspect/", form: typeof form === "function" ? form(side) : form,
		...(headers ? { headers } : {}),
	}), opts);

	await introspect("active owner", { token: "oauth-owner-active" }, { authorization: basic });
	await introspect("active owner body auth", { token: "oauth-owner-active", client_id: "conf-app", client_secret: "compare-secret" });
	await introspect("active member", { token: "oauth-member-active" }, { authorization: basic });
	await introspect("active viewer", { token: "oauth-viewer-active" }, { authorization: basic });
	await introspect("device token", { token: "oauth-device-owner" }, { authorization: basic });
	await introspect("wrong scope token", { token: "oauth-wrong-scope" }, { authorization: basic });
	await introspect("wrong resource token", { token: "oauth-wrong-resource" }, { authorization: basic });
	await introspect("expired token", { token: "oauth-owner-expired" }, { authorization: basic });
	await introspect("unknown token", { token: "nope-not-a-token" }, { authorization: basic });
	await introspect("refresh token is not access", { token: "refresh-owner-active" }, { authorization: basic });
	await introspect("missing token", {}, { authorization: basic });
	await introspect("empty token", { token: "" }, { authorization: basic });
	await introspect("token_type_hint", { token: "oauth-owner-active", token_type_hint: "access_token" }, { authorization: basic });
	await introspect("public client no secret", { token: "oauth-owner-active", client_id: "public-app" });
	await introspect("public client body secret", { token: "oauth-owner-active", client_id: "public-app", client_secret: "x" });
	await introspect("conf client id only", { token: "oauth-owner-active", client_id: "conf-app" });
	await introspect("bad secret", { token: "oauth-owner-active" }, { authorization: badBasic });
	await introspect("unknown client", { token: "oauth-owner-active" }, { authorization: unknownBasic });
	await introspect("no auth", { token: "oauth-owner-active" });
	await introspect("missing token no auth", {});
	await introspect("missing token bad secret", {}, { authorization: badBasic });
	await compare(g, "GET active", { path: "/o/introspect/?token=oauth-owner-active", headers: { authorization: basic } }, opts);
	await compare(g, "GET missing token", { path: "/o/introspect/", headers: { authorization: basic } }, opts);
	await compare(g, "GET no auth", { path: "/o/introspect/?token=oauth-owner-active" }, opts);
	await compare(g, "PUT no auth", { method: "PUT", path: "/o/introspect/", form: { token: "oauth-owner-active" } }, opts);
	await compare(g, "PUT auth", { method: "PUT", path: "/o/introspect/", headers: { authorization: basic }, form: { token: "oauth-owner-active" } }, opts);
	await compare(g, "POST query token ignored", { method: "POST", path: "/o/introspect/?token=oauth-owner-active", headers: { authorization: basic }, form: {} }, opts);
}

async function runOAuthRevoke() {
	const g = group("oauth revoke");
	const opts = { norm: normOAuth };
	const basic = `Basic ${Buffer.from("conf-app:compare-secret").toString("base64")}`;
	const badBasic = `Basic ${Buffer.from("conf-app:wrong-secret").toString("base64")}`;
	const unknownBasic = `Basic ${Buffer.from("nope:whatever").toString("base64")}`;
	const sideOf = (o, side) => (side === "django" ? o.d : o.w);
	const mint = async (label, app = "conf") => {
		const overrides = app === "public"
			? { client_id: "public-app", redirect_uri: "https://public.example.test/cb" }
			: {};
		const c = await authorizeCode(g, `mint ${label}`, overrides);
		const redir = app === "public" ? "https://public.example.test/cb" : "https://client.example.test/cb";
		const res = await compare(g, `issue ${label}`, (side) => ({
			method: "POST", path: "/o/token/",
			form: {
				grant_type: "authorization_code", code: sideOf(c.code, side), redirect_uri: redir,
				code_verifier: PKCE_VERIFIER, ...(app === "public" ? { client_id: "public-app" } : {}),
			},
			...(app === "conf" ? { headers: { authorization: basic } } : {}),
		}), opts);
		return {
			access: { d: res.d.json?.access_token, w: res.w.json?.access_token },
			refresh: { d: res.d.json?.refresh_token, w: res.w.json?.refresh_token },
		};
	};
	const introspect = (label, tokObj) => compare(g, label, (side) => ({
		method: "POST", path: "/o/introspect/",
		form: { token: sideOf(tokObj, side) }, headers: { authorization: basic },
	}), opts);
	const revoke = (label, tok, headers, extra = {}) => compare(g, label, (side) => {
		const form = { ...(extra.form ?? {}) };
		if (tok !== undefined) form.token = typeof tok === "function" ? tok(side) : (tok && typeof tok === "object" && "d" in tok ? sideOf(tok, side) : tok);
		return {
			method: "POST", path: `/o/revoke_token/${extra.path ?? ""}`, form,
			...(headers ? { headers } : {}),
		};
	}, opts);
	const refreshTry = (label, refObj) => compare(g, label, (side) => ({
		method: "POST", path: "/o/token/", headers: { authorization: basic },
		form: { grant_type: "refresh_token", refresh_token: sideOf(refObj, side) },
	}), opts);

	const A = await mint("A conf");
	await revoke("missing token", undefined, { authorization: basic });
	await revoke("missing token no auth", undefined);
	await revoke("empty token", "", { authorization: basic });
	await revoke("query params", A.access, { authorization: basic }, { path: "?x=1" });
	await compare(g, "GET revoke", { path: "/o/revoke_token/" }, opts);
	await compare(g, "PUT revoke", { method: "PUT", path: "/o/revoke_token/", form: { token: "x" } }, opts);
	await revoke("bad secret", A.access, { authorization: badBasic });
	await revoke("unknown client", A.access, { authorization: unknownBasic });
	await revoke("no auth", A.access);
	await revoke("conf id only", A.access, {}, { form: { client_id: "conf-app" } });
	await revoke("public wrong owner", A.access, {}, { form: { client_id: "public-app" } });
	await introspect("A still active after wrong owner", A.access);
	await revoke("unknown token", "no-such-token", { authorization: basic });
	await revoke("A revoke body auth", A.access, {}, { form: { client_id: "conf-app", client_secret: "compare-secret" } });
	await introspect("A inactive after revoke", A.access);
	await refreshTry("A refresh after access revoke", A.refresh);
	await revoke("A revoke again", A.access, { authorization: basic });

	const B = await mint("B conf");
	await revoke("B revoke with refresh hint fallback", B.access, { authorization: basic }, { form: { token_type_hint: "refresh_token" } });
	await introspect("B inactive", B.access);
	await refreshTry("B refresh after access revoke", B.refresh);

	const C = await mint("C conf");
	await revoke("C revoke refresh with access hint fallback", C.refresh, { authorization: basic }, { form: { token_type_hint: "access_token" } });
	await introspect("C access inactive after refresh revoke", C.access);
	await refreshTry("C refresh after refresh revoke", C.refresh);

	const D = await mint("D public", "public");
	await revoke("D wrong owner conf", D.access, { authorization: basic });
	await introspect("D still active after wrong owner", D.access);
	await revoke("D public revoke", D.access, {}, { form: { client_id: "public-app" } });
	await introspect("D inactive", D.access);
	await refreshTry("D refresh after public revoke", D.refresh);

	const E = await mint("E conf");
	await revoke("E bogus hint access", E.access, { authorization: basic }, { form: { token_type_hint: "bogus" } });
	await introspect("E inactive", E.access);
}

async function runOAuthDevice() {
	const g = group("oauth device");
	const opts = { norm: normOAuth };
	const ses = makeAuth("owner", "session");
	const memberSes = makeAuth("member", "session");
	const sideOf = (o, side) => (side === "django" ? o.d : o.w);
	const startDevice = async (label, form, headers) => {
		const res = await compare(g, label, (side) => ({
			method: "POST", path: "/o/device-authorization/",
			form: typeof form === "function" ? form(side) : form,
			...(headers ? { headers } : {}),
		}), opts);
		return {
			code: { d: res.d.json?.device_code, w: res.w.json?.device_code },
			user: { d: res.d.json?.user_code, w: res.w.json?.user_code },
			res,
		};
	};
	const poll = (label, deviceCode, clientId = "vchat", headers) => compare(g, label, (side) => ({
		method: "POST", path: "/o/token/",
		form: {
			grant_type: "urn:ietf:params:oauth:grant-type:device_code",
			device_code: typeof deviceCode === "object" ? sideOf(deviceCode, side) : deviceCode,
			client_id: clientId,
		},
		...(headers ? { headers } : {}),
	}), opts);
	const pageGet = (label, code, auth = ses) => compare(g, label, {
		path: code === undefined ? "/o/device/" : `/o/device/?user_code=${encodeURIComponent(code)}`,
		auth,
	}, opts);
	const pagePost = (label, body, auth = ses, headers) => compare(g, label, (side) => ({
		method: "POST", path: "/o/device/", auth,
		form: typeof body === "function" ? body(side) : body,
		...(headers ? { headers } : {}),
	}), opts);

	// Device authorization start
	await startDevice("start missing client", {});
	await startDevice("start empty client", { client_id: "" });
	await startDevice("start unknown client", { client_id: "nope" });
	await startDevice("start conf client", { client_id: "conf-app" });
	await startDevice("start public client", { client_id: "public-app" });
	await startDevice("start vchat", { client_id: "vchat", scope: "tasks" });
	await startDevice("start bad scope", { client_id: "vchat", scope: "admin" });
	await startDevice("start mixed scope", { client_id: "vchat", scope: "tasks admin" });
	await startDevice("start empty scope", { client_id: "vchat", scope: "" });
	await compare(g, "start json content type", {
		method: "POST", path: "/o/device-authorization/",
		headers: { "content-type": "application/json" }, body: "{\"client_id\":\"vchat\"}",
	}, opts);
	await compare(g, "start charset content type", {
		method: "POST", path: "/o/device-authorization/",
		headers: { "content-type": "application/x-www-form-urlencoded; charset=utf-8" },
		body: "client_id=vchat&scope=tasks",
	}, opts);
	await compare(g, "start GET", { path: "/o/device-authorization/" }, opts);

	// Verification page GET
	await pageGet("page no code");
	await pageGet("page seed pending", "BCDF-GHJK");
	await pageGet("page seed lowercase", "bcdf-ghjk");
	await pageGet("page seed no dash", "bcdfghjk");
	await pageGet("page seed expired", "WXYZ-ABCD");
	await pageGet("page unknown", "ZZZZ-ZZZZ");
	await pageGet("page empty param", "");

	// page POST errors and pending transitions
	await pagePost("page post empty code", { user_code: "", action: "" });
	await pagePost("page post unknown code", { user_code: "ZZZZ-ZZZZ", action: "approve" });
	await pagePost("page post expired code", { user_code: "WXYZ-ABCD", action: "approve" });
	await pagePost("page post bad action", { user_code: "BCDF-GHJK", action: "bogus" });
	await pagePost("page post no action redirects", { user_code: "BCDF-GHJK", action: "" });
	await pageGet("page seed still pending", "BCDF-GHJK");

	// Token endpoint device errors before approval
	await poll("poll missing device code", "", "vchat");
	await compare(g, "poll missing client", (side) => ({
		method: "POST", path: "/o/token/",
		form: { grant_type: "urn:ietf:params:oauth:grant-type:device_code", device_code: "seed-device-code" },
	}), opts);
	await poll("poll unknown client", "seed-device-code", "nope");
	await poll("poll conf client", "seed-device-code", "conf-app");
	await poll("poll public client", "seed-device-code", "public-app");
	await poll("poll unknown code", "nope-code", "vchat");
	await poll("poll expired seed", "expired-device-code", "vchat");
	await poll("poll seed pending first", "seed-device-code", "vchat");
	await poll("poll seed pending slow down", "seed-device-code", "vchat");

	// Start a code that only ever stays pending, and a deny flow code.
	const pendingFlow = await startDevice("start pending flow", { client_id: "vchat", scope: "tasks" });
	await poll("poll pending flow first", pendingFlow.code, "vchat");
	await poll("poll pending flow slow down", pendingFlow.code, "vchat");

	const denyFlow = await startDevice("start deny flow", { client_id: "vchat" });
	await pagePost("page deny flow", (side) => ({ user_code: sideOf(denyFlow.user, side), action: "deny" }));
	await poll("poll denied flow", denyFlow.code, "vchat");
	await pageGet("page denied code used", sideOf(denyFlow.user, "django"));

	// Approve flow and token issuance
	const approveFlow = await startDevice("start approve flow", { client_id: "vchat", scope: "tasks" });
	await pagePost("page approve flow", (side) => ({ user_code: sideOf(approveFlow.user, side), action: "approve" }));
	await pageGet("page approved code used", sideOf(approveFlow.user, "django"));
	await pagePost("page approve already used", (side) => ({ user_code: sideOf(approveFlow.user, side), action: "approve" }));
	const issued = await poll("poll approved flow", approveFlow.code, "vchat");
	const refreshA = { d: issued.d.json?.refresh_token, w: issued.w.json?.refresh_token };
	const accessA = { d: issued.d.json?.access_token, w: issued.w.json?.access_token };
	await poll("poll approved code single use", approveFlow.code, "vchat");

	// Device refresh rotation and reuse grace
	const refreshCall = (label, tok) => compare(g, label, (side) => ({
		method: "POST", path: "/o/token/",
		form: { grant_type: "refresh_token", refresh_token: sideOf(tok, side), client_id: "vchat" },
	}), opts);
	const rotated = await refreshCall("device refresh rotates", refreshA);
	const refreshB = { d: rotated.d.json?.refresh_token, w: rotated.w.json?.refresh_token };
	await refreshCall("device refresh old grace", refreshA);
	await refreshCall("device refresh new token", refreshB);
	await compare(g, "device refresh wrong client", (side) => ({
		method: "POST", path: "/o/token/",
		headers: { authorization: `Basic ${Buffer.from("conf-app:compare-secret").toString("base64")}` },
		form: { grant_type: "refresh_token", refresh_token: sideOf(refreshB, side) },
	}), opts);
	await compare(g, "device refresh basic client mismatch", (side) => ({
		method: "POST", path: "/o/token/",
		headers: { authorization: `Basic ${Buffer.from("conf-app:compare-secret").toString("base64")}` },
		form: { grant_type: "refresh_token", refresh_token: sideOf(refreshB, side), client_id: "vchat" },
	}), opts);
	void accessA;

	// Accept flow with another user
	const acceptFlow = await startDevice("start accept flow", { client_id: "vchat" });
	await pagePost("page accept flow", (side) => ({ user_code: sideOf(acceptFlow.user, side), action: "accept" }), memberSes);
	await poll("poll accepted flow", acceptFlow.code, "vchat");

	// Rate limits (unique caller IP so earlier requests do not count)
	const startIp = { "x-forwarded-for": "203.0.113.50", "cf-connecting-ip": "203.0.113.50" };
	for (let i = 1; i <= 21; i++) {
		await startDevice(`start rate limit ${i}`, { client_id: "vchat", scope: "tasks" }, startIp);
	}
	const verifyIp = { "x-forwarded-for": "203.0.113.77", "cf-connecting-ip": "203.0.113.77" };
	const outsiderSes = makeAuth("outsider", "session");
	for (let i = 1; i <= 21; i++) {
		await pagePost(`verify rate limit ${i}`, { user_code: "ZZZZ-ZZZZ", action: "approve" }, outsiderSes, verifyIp);
	}
}

async function runAccounts() {
	const g = group("accounts");
	const owner = makeAuth("owner", "api");
	const agentAct = { "x-vtodo-act-as": "5" };
	const auths = [
		["owner api token", makeAuth("owner", "api")],
		["owner device token", makeAuth("owner", "device")],
		["owner session", makeAuth("owner", "session")],
		["owner oauth", makeAuth("owner", "oauth")],
		["owner device oauth", makeAuth("owner", "oauth_device")],
		["owner expired oauth", makeAuth("owner", "oauth_expired")],
		["owner wrong scope", makeAuth("owner", "oauth_wrong_scope")],
		["owner wrong resource", makeAuth("owner", "oauth_wrong_resource")],
		["member api token", makeAuth("member", "api")],
		["member oauth", makeAuth("member", "oauth")],
		["viewer session", makeAuth("viewer", "session")],
		["owner-agent device", makeAuth("owner-agent", "device")],
		["no auth", undefined],
		["bad token header", "Token not-a-token"],
		["bad bearer header", "Bearer not-a-token"],
	];
	for (const [label, auth] of auths) {
		let authSpec = auth;
		if (typeof auth === "string") authSpec = { kind: "auth_header", value: auth };
		const spec = { path: "/api/v1/me/" };
		if (authSpec) spec.auth = authSpec;
		if (authSpec && authSpec.kind === "auth_header") {
			spec.headers = { authorization: authSpec.value };
			delete spec.auth;
		}
		await compare(g, `me ${label}`, spec);
	}
	await compare(g, "me act-as owner token", { path: "/api/v1/me/", auth: owner, headers: agentAct });
	await compare(g, "me act-as owner device token", { path: "/api/v1/me/", auth: makeAuth("owner", "device"), headers: agentAct });
	await compare(g, "me act-as owner agent device", { path: "/api/v1/me/", auth: makeAuth("owner-agent", "device"), headers: agentAct });
	await compare(g, "me act-as owner oauth", { path: "/api/v1/me/", auth: makeAuth("owner", "oauth"), headers: agentAct });
	await compare(g, "me act-as owner device oauth", { path: "/api/v1/me/", auth: makeAuth("owner", "oauth_device"), headers: agentAct });
	await compare(g, "me act-as session", { path: "/api/v1/me/", auth: makeAuth("owner", "session"), headers: agentAct });
	await compare(g, "me act-as bad id", { path: "/api/v1/me/", auth: owner, headers: { "x-vtodo-act-as": "abc" } });
	await compare(g, "me act-as other human", { path: "/api/v1/me/", auth: owner, headers: { "x-vtodo-act-as": "2" } });
	await compare(g, "me act-as outsider", { path: "/api/v1/me/", auth: owner, headers: { "x-vtodo-act-as": "4" } });
	await compare(g, "me act-as nonexistent", { path: "/api/v1/me/", auth: owner, headers: { "x-vtodo-act-as": "9999" } });
	await compare(g, "me act-as zero", { path: "/api/v1/me/", auth: owner, headers: { "x-vtodo-act-as": "0" } });
	await compare(g, "me POST auth", { method: "POST", path: "/api/v1/me/", auth: owner });
	await compare(g, "me POST no auth", { method: "POST", path: "/api/v1/me/" });

	// MCP whoami: OAuth-only, MCP audience
	for (const [label, auth] of [
		["owner oauth", makeAuth("owner", "oauth")],
		["member oauth", makeAuth("member", "oauth")],
		["agent oauth", makeAuth("owner-agent", "oauth")],
		["device oauth", makeAuth("owner", "oauth_device")],
		["expired oauth", makeAuth("owner", "oauth_expired")],
		["wrong scope", makeAuth("owner", "oauth_wrong_scope")],
		["wrong resource", makeAuth("owner", "oauth_wrong_resource")],
		["api token", makeAuth("owner", "api")],
		["session", makeAuth("owner", "session")],
		["no auth", undefined],
	]) {
		await compare(g, `whoami ${label}`, { path: "/api/v1/mcp/whoami/", auth });
	}
	await compare(g, "whoami oauth act-as", { path: "/api/v1/mcp/whoami/", auth: makeAuth("owner", "oauth"), headers: agentAct });
	await compare(g, "whoami POST oauth", { method: "POST", path: "/api/v1/mcp/whoami/", auth: makeAuth("owner", "oauth") });
	await compare(g, "whoami POST no auth", { method: "POST", path: "/api/v1/mcp/whoami/" });

	// Agents list
	for (const [label, auth, headers] of [
		["owner api", makeAuth("owner", "api")],
		["member api", makeAuth("member", "api")],
		["viewer session", makeAuth("viewer", "session")],
		["owner session", makeAuth("owner", "session")],
		["owner oauth", makeAuth("owner", "oauth")],
		["wrong scope", makeAuth("owner", "oauth_wrong_scope")],
		["expired", makeAuth("owner", "oauth_expired")],
		["act-as agent", makeAuth("owner", "api"), agentAct],
		["no auth", undefined],
	]) {
		await compare(g, `agents ${label}`, { path: "/api/v1/agents/", auth, headers });
	}
	await compare(g, "agents POST", { method: "POST", path: "/api/v1/agents/", auth: owner });
	await compare(g, "agents POST no auth", { method: "POST", path: "/api/v1/agents/" });

	// Sign out
	await compare(g, "signout GET", { path: "/api/v1/auth/sign-out/", auth: owner });
	await compare(g, "signout POST no auth", { method: "POST", path: "/api/v1/auth/sign-out/" });
	await compare(g, "signout POST bad token", { method: "POST", path: "/api/v1/auth/sign-out/", headers: { authorization: "Token nope" } });
	await compare(g, "signout POST api token", { method: "POST", path: "/api/v1/auth/sign-out/", auth: owner });
	await compare(g, "me after signout api token", { path: "/api/v1/me/", auth: owner });
	await compare(g, "signout POST session", { method: "POST", path: "/api/v1/auth/sign-out/", auth: makeAuth("owner", "session") });
	const rawSess = (u) => ({ kind: "rawcookie", django: `sessionid=${seed.users[u].session.django}`, port: `__Host-sessionid=${seed.users[u].session.port}` });
	const csrfHeaders = { origin: "https://todo.crowder.cloud", referer: "https://todo.crowder.cloud/", "x-workspace-id": "14" };
	await compare(g, "task create session cookie no csrf cookie", { method: "POST", path: "/api/v1/tasks/", auth: rawSess("member"), headers: csrfHeaders, body: { title: "csrf should refuse" } });
	await compare(g, "task delete session cookie no csrf cookie", { method: "DELETE", path: "/api/v1/tasks/100/", auth: rawSess("owner"), headers: csrfHeaders });
	const rawSessCsrf = (u) => ({ kind: "rawcookie", django: `csrftoken=comparecsrftoken0123456789abcdef; sessionid=${seed.users[u].session.django}`, port: `__Host-csrftoken=comparecsrftoken0123456789abcdef; __Host-sessionid=${seed.users[u].session.port}` });
	await compare(g, "task create session cookie csrf cookie no token", { method: "POST", path: "/api/v1/tasks/", auth: rawSessCsrf("member"), headers: csrfHeaders, body: { title: "csrf should refuse" } });
	await compare(g, "signout POST session no csrf", { method: "POST", path: "/api/v1/auth/sign-out/", auth: rawSess("owner"), headers: csrfHeaders });
	const refuse = async (label, headers) => expectStatus(g, label, await compare(g, label, { method: "POST", path: "/api/v1/tasks/", auth: rawSessCsrf("member"), headers, body: { title: "csrf should refuse" } }), 403);
	await refuse("session wrong csrf token", { ...csrfHeaders, "x-csrftoken": "wrongwrongwrongwrongwrongwrong12" });
	await refuse("session short csrf token", { ...csrfHeaders, "x-csrftoken": "short" });
	await refuse("session foreign origin", { ...csrfHeaders, origin: "https://evil.example", "x-csrftoken": "comparecsrftoken0123456789abcdef" });
	await refuse("session no origin no referer", { "x-workspace-id": "14", "x-csrftoken": "comparecsrftoken0123456789abcdef" });
	for (const [method, path] of [["PATCH", "/api/v1/tasks/100/"], ["PUT", "/api/v1/tasks/100/"], ["POST", "/api/v1/tasks/100/comments/"], ["POST", "/api/v1/tasks/reorder/"]]) {
		const label = `session no csrf ${method} ${path}`;
		expectStatus(g, label, await compare(g, label, { method, path, auth: rawSess("owner"), headers: csrfHeaders, body: { title: "x", body: "x", order: [100] } }), 403);
	}
	expectStatus(g, "session with csrf writes", await compare(g, "session with csrf writes", { method: "POST", path: "/api/v1/tasks/", auth: rawSessCsrf("member"), headers: { ...csrfHeaders, "x-csrftoken": "comparecsrftoken0123456789abcdef" }, body: { title: "csrf accepted" } }), 201);
	await compare(g, "signout POST oauth", { method: "POST", path: "/api/v1/auth/sign-out/", auth: makeAuth("owner", "oauth") });
	await compare(g, "me before device signout", { path: "/api/v1/me/", auth: makeAuth("owner-agent", "device") });
	await compare(g, "signout POST device token", { method: "POST", path: "/api/v1/auth/sign-out/", auth: makeAuth("owner-agent", "device") });
	await compare(g, "me after device signout", { path: "/api/v1/me/", auth: makeAuth("owner-agent", "device") });

	// Android Google sign-in endpoint (not configured in compare env)
	await compare(g, "google GET", { path: "/api/v1/auth/google/" });
	await compare(g, "google POST empty", { method: "POST", path: "/api/v1/auth/google/", body: {} });
	await compare(g, "google POST id_token", { method: "POST", path: "/api/v1/auth/google/", body: { id_token: "nope" } });
	await compare(g, "google PUT", { method: "PUT", path: "/api/v1/auth/google/" });
}

async function runKnownBugs() {
	const g = group("known bugs");
	allow("known bugs", "due_date null clears due_time", "clearing due_date clears due_time; Django leaves stale due_time", "port/BUGS.md #1");
	allow("known bugs", "create invalid status", "invalid status on create is rejected 400; Django creates an orphaned task", "port/BUGS.md #2");
	const owner = makeAuth("owner", "api");
	const shared = { "x-workspace-id": "14" };
	const mk = await compare(g, "make bug1 task", {
		method: "POST", path: "/api/v1/tasks/", auth: owner, headers: shared,
		body: { title: "Bug one", due_date: "2026-01-02", due_time: "09:15" },
	});
	const id = mk.d?.json?.id ?? mk.w?.json?.id;
	await compare(g, "due_date null clears due_time", {
		method: "PATCH", path: `/api/v1/tasks/${id}/`, auth: owner, headers: shared, body: { due_date: null },
	});
	await compare(g, "delete bug1 task", { method: "DELETE", path: `/api/v1/tasks/${id}/`, auth: owner, headers: shared });
	await compare(g, "create invalid status", {
		method: "POST", path: "/api/v1/tasks/", auth: owner, headers: shared, body: { title: "Bad status", status: "nope" },
	});
}

// ── Rows made the same way on both sides, and calls Django has no route for ──
/// A comparison is empty when both sides fail the same way; say what Django must answer.
function expectStatus(g, label, res, status) {
	if (res.d.status === status && res.w.status === status) return res;
	g.diffs++;
	g.details.push({ label, diffs: [] });
	log(`DIFF [${g.name}] ${label}: expected ${status}, django=${res.d.status} worker=${res.w.status} ${res.w.text.slice(0, 200)}`);
	return res;
}

function expectSame(g, label, django, worker) {
	g.cases++;
	const diffs = [];
	collectDiffs(django, worker, "value", diffs);
	if (!diffs.length) return;
	g.diffs++;
	g.details.push({ label, diffs });
	log(`DIFF [${g.name}] ${label}`);
	for (const x of diffs.slice(0, 12)) log(`  ${x.path}: django=${JSON.stringify(x.django)} worker=${JSON.stringify(x.worker)}`);
}

// Not spawnSync: blocking the loop lets the Worker drop the pooled connections unnoticed.
async function djangoPy(code) {
	return (await runAsync(py, ["manage.py", "shell", "-v", "0", "-c", code], { cwd: repo, env: api.env })).trim();
}

let migration = 100100;
async function workerSql(statements) {
	const res = await fetch(`http://127.0.0.1:${api.workerPort}/_load/test/migration`, {
		method: "POST",
		headers: { "x-loader-token": "test-loader-secret", "content-type": "application/json" },
		body: JSON.stringify({ migrations: JSON.stringify([{ version: migration++, name: "compare_rows", statements }]) }),
	});
	const out = await res.json();
	if (!res.ok || out.ok !== true) throw new Error(`adding Worker rows failed: ${res.status} ${JSON.stringify(out)}`);
}

/// The same INSERTs on both sides; Django's sequences then go on from the highest id, as SQLite's do.
async function bothSql(statements, tables) {
	const script = [
		"import json", "from django.db import connection",
		`statements = json.loads(${JSON.stringify(JSON.stringify(statements))})`,
		"with connection.cursor() as c:",
		"    for s in statements: c.execute(s)",
		`    for t in ${JSON.stringify(tables)}: c.execute(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), (SELECT MAX(id) FROM {t}))")`,
	].join("\n");
	await djangoPy(script);
	await workerSql(statements);
}

async function workerOp(op, args) {
	const res = await fetch(`http://127.0.0.1:${api.workerPort}/_test/domain`, {
		method: "POST",
		headers: { "x-loader-token": "test-loader-secret", "content-type": "application/json" },
		body: JSON.stringify({ op, args: JSON.stringify(args) }),
	});
	let buf = Buffer.from(await res.arrayBuffer());
	for (let i = 0; i < 3 && buf.length > 2 && buf[0] === 0x1f && buf[1] === 0x8b; i++) buf = gunzipSync(buf);
	return JSON.parse(buf.toString("utf8"));
}

async function runFieldHistory() {
	const g = group("field history");
	const owner = makeAuth("owner", "api");
	const member = makeAuth("member", "api");
	const shared = { "x-workspace-id": "14" };
	const made = expectStatus(g, "create with reasons", await compare(g, "create with reasons", {
		method: "POST", path: "/api/v1/tasks/", auth: owner, headers: shared,
		body: { title: "History of fields", custom_fields: { Notes: "é🚀".repeat(300), "Waiting on": 2 }, field_reasons: { "Waiting on": "r".repeat(700) } },
	}), 201);
	const id = made.d.json?.id;
	const patch = async (label, body) => expectStatus(g, label, await compare(g, label, { method: "PATCH", path: `/api/v1/tasks/${id}/`, auth: member, headers: shared, body }), 200);
	await patch("someone else changes the owner's fields", { custom_fields: { Notes: "ü".repeat(400), Score: 2 } });
	await patch("exactly 255 and 256 characters", { custom_fields: { Notes: "a".repeat(255) } });
	await patch("256 characters", { custom_fields: { Notes: "b".repeat(256) } });
	await patch("new value with a long reason", { custom_fields: { "Waiting on": 1 }, field_reasons: { "Waiting on": "x".repeat(600) } });
	await patch("same value with a long reason", { field_reasons: { "Waiting on": "y€".repeat(300) } });
	await patch("clear", { custom_fields: { "Waiting on": null, Notes: "" } });
	await compare(g, "activity", { path: `/api/v1/tasks/${id}/activity/`, auth: owner, headers: shared });
	await compareTables("field history");
}

async function runRecurrenceFields() {
	const g = group("recurrence fields");
	const owner = makeAuth("owner", "api");
	const shared = { "x-workspace-id": "14" };
	for (const [n, how] of [[1, "patch"], [2, "move"]]) {
		const made = expectStatus(g, `create ${how}`, await compare(g, `create ${how}`, {
			method: "POST", path: "/api/v1/tasks/", auth: owner, headers: shared,
			body: { title: `Comes back ${n}`, recurrence_days: 3, due_date: "2026-03-01", custom_fields: { "Waiting on": 2, Priority: "Normal", Score: 1.5 }, field_reasons: { "Waiting on": "their draft" } },
		}), 201);
		const id = made.d.json?.id;
		// A reason outlives its field's "ask why" switch being turned off. The value then
		// comes back with the next task, the reason still doesn't.
		await bothSql([`UPDATE tasks_taskfield SET ask_reason = FALSE WHERE id = 12`], []);
		const spec = how === "patch"
			? { method: "PATCH", path: `/api/v1/tasks/${id}/`, body: { status: "done" } }
			: { method: "POST", path: `/api/v1/tasks/${id}/move/`, body: { new_status: "done" } };
		expectStatus(g, `complete by ${how}`, await compare(g, `complete by ${how}`, { ...spec, auth: owner, headers: shared }), 200);
		const next = await compare(g, `the next one after ${how}`, { path: `/api/v1/tasks/${id + 1}/`, auth: owner, headers: shared });
		expectSame(g, `the next one after ${how} asks nobody`, {}, next.w.json?.field_reasons ?? null);
		await bothSql([`UPDATE tasks_taskfield SET ask_reason = TRUE WHERE id = 12`], []);
	}
	await compareTables("recurrence fields");
}

// Folding a workspace into a project has no API route; Django's own function is the
// reference, the port's object operation the thing under test.
async function runFold() {
	const g = group("fold and move");
	const at = (n) => `'2025-01-01T00:00:${String(n).padStart(2, "0")}Z'`;
	const workspace = (id, name, extra = []) => [
		`INSERT INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (${id},'${name}','shared',${at(0)},NULL)`,
		`INSERT INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (${id},'${name} Board',${at(0)},${id},1)`,
		`INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (${id},'owner',${at(0)},1,${id})`,
		...["backlog", "todo", "in_progress", "done"].map((slug, i) => `INSERT INTO tasks_taskstatus (id,name,slug,"order",color,is_done,workspace_id,user_id) VALUES (${id * 10 + i},'${slug}','${slug}',${i},'',${slug === "done" ? "TRUE" : "FALSE"},${id},NULL)`),
		...extra,
	];
	const project = (id, ws, name) => `INSERT INTO tasks_project (id,workspace_id,name,color,is_archived,created_by_id,created_at) VALUES (${id},${ws},'${name.replaceAll("'", "''")}','teal',FALSE,1,${at(1)})`;
	const task = (id, ws, order, created, o = {}) => `INSERT INTO tasks_task (id,title,notes,status,"order",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (${id},'Task ${id}','','${o.done ? "done" : "todo"}',${order},NULL,'${o.tags ?? "[]"}',${at(created)},${at(created)},${o.done ? at(9) : "NULL"},1,${o.archived ? "TRUE" : "FALSE"},NULL,'completion','',NULL,NULL,${ws},${o.assignee ?? "NULL"},${o.claimed ? "'2030-01-01T00:00:00Z'" : "NULL"},${o.claimed ? 1 : "NULL"},'fold-${id}',${o.project ?? "NULL"},'{}','{}')`;
	await bothSql([
		...workspace(500, "Side Job"),
		...workspace(501, "Looking Only", [`INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (502,'viewer',${at(0)},2,501)`]),
		project(600, 500, "Tom's Café"),
		project(601, 500, "R&D — Phase_2  Øre"),
		project(602, 10, "side job"),
		// manual order is neither the id order nor the creation order
		task(5000, 500, 5, 1, { project: 600, tags: '["home"]' }),
		task(5001, 500, 4, 2, { project: 601, assignee: 1, claimed: true }),
		task(5002, 500, 3, 3, { done: true, project: 600, tags: '["toms-cafe"]' }),
		task(5003, 500, 2, 5),
		task(5004, 500, 2, 4, { archived: true, project: 601 }),
		task(5005, 500, 0, 6, { assignee: 1 }),
		task(5100, 501, 1, 1),
		task(5101, 11, 0, 1),
		`INSERT INTO tasks_taskdependency (id,blocker_id,blocked_id,created_by_id,created_at) VALUES (700,5000,5001,1,${at(1)})`,
	], ["workspaces_workspace", "boards_board", "workspaces_membership", "tasks_taskstatus", "tasks_project", "tasks_task", "tasks_taskdependency"]);
	await compareTables("fold setup");
	const now = () => new Date().toISOString();

	// A move that is refused for one of its tasks moves none of them.
	const refusal = await djangoPy([
		"from apps.users.models import User",
		"from apps.tasks.models import Task",
		"from apps.workspaces.models import Workspace",
		"from apps.tasks.moving import move_to_workspace, MoveError",
		"try:",
		"    move_to_workspace(User.objects.get(pk=2), list(Task.objects.filter(pk__in=[5100, 5101])), Workspace.objects.get(pk=14), source='web')",
		"except MoveError as e:",
		"    print(e.status)",
	].join("\n"));
	const refused_ = await workerOp("t11_move_tasks", { actor_id: 2, target_workspace_id: 14, task_ids: [5101, 5100], source: "web", now: now() });
	expectSame(g, "half-forbidden move is refused", { status: refusal, ok: false }, { status: refused_.ok === false ? "403" : "200", ok: refused_.ok });
	await compareTables("half-forbidden move");

	await djangoPy([
		"from apps.users.models import User",
		"from apps.workspaces.models import Workspace",
		"from apps.tasks.projects import fold_workspace_into_project",
		"fold_workspace_into_project(user=User.objects.get(pk=1), source=Workspace.objects.get(pk=500), target=Workspace.objects.get(pk=10), source_label='web')",
	].join("\n"));
	const folded = await workerOp("t11_fold_workspace", { actor_id: 1, source_workspace_id: 500, target_workspace_id: 10, source: "web", now: now() });
	expectSame(g, "fold", { ok: true, name: "Side Job 2" }, { ok: folded.ok, name: folded.project_name });
	// Django sends the file deletion right after its commit; the port's row waits for the outbox job.
	const asked = () => vup.deletedOwners.filter((o) => o === "workspace:500").length;
	expectSame(g, "Django deleted the folded workspace's files", 1, asked());
	await (await fetch(`http://127.0.0.1:${api.workerPort}/api/_test/scheduled`, {
		method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ action: "outbox", nowMs: Date.now() }),
	})).arrayBuffer();
	expectSame(g, "the port's outbox deleted them too", 2, asked());
	await compareTables("fold");
}

// Clients without a secret of their own, with rows as Django makes them: the secret is
// random and stored hashed, so nobody can ever send it.
async function runPublicClient() {
	const g = group("public client");
	const opts = { norm: normOAuth };
	const ip = { "x-forwarded-for": "203.0.113.120", "cf-connecting-ip": "203.0.113.120" };
	const basic = `Basic ${Buffer.from("conf-app:compare-secret").toString("base64")}`;
	const sideOf = (o, side) => (side === "django" ? o.d : o.w);
	const hash = await djangoPy([
		"from django.contrib.auth.hashers import make_password",
		"from oauth2_provider.models import Application",
		"import secrets",
		"h = make_password(secrets.token_urlsafe(64), hasher='client_secret_pbkdf2_sha256')",
		"Application.objects.filter(client_id='vchat').update(client_secret=h, hash_client_secret=True)",
		"a = Application.objects.get(client_id='public-app')",
		"assert a.client_type == 'public' and a.hash_client_secret and a.client_secret.startswith('client_secret_pbkdf2_'), 'public-app secret is not hashed'",
		"print(h)",
	].join("\n"));
	await workerSql([`UPDATE oauth2_provider_application SET client_secret='${hash}', hash_client_secret=1 WHERE client_id='vchat'`]);
	const call = (label, path, form, extra = {}) => compare(g, label, (side) => ({
		method: "POST", path, form: typeof form === "function" ? form(side) : form, headers: { ...ip, ...(extra.headers ?? {}) }, ...(extra.auth ? { auth: extra.auth } : {}),
	}), opts);
	const tokens = (res) => ({
		access: { d: res.d.json?.access_token, w: res.w.json?.access_token },
		refresh: { d: res.d.json?.refresh_token, w: res.w.json?.refresh_token },
	});
	const introspect = async (label, token, active) => {
		const res = await call(label, "/o/introspect/", (side) => ({ token: sideOf(token, side) }), { headers: { authorization: basic } });
		expectSame(g, `${label}: active`, active, res.w.json?.active ?? null);
	};

	// code exchange, refresh, revoke
	const code = await authorizeCode(g, "public code", { client_id: "public-app", redirect_uri: "https://public.example.test/cb" });
	const form = (side) => ({ grant_type: "authorization_code", code: sideOf(code.code, side), redirect_uri: "https://public.example.test/cb", client_id: "public-app", code_verifier: PKCE_VERIFIER });
	expectStatus(g, "public wrong body secret", await call("public wrong body secret", "/o/token/", (side) => ({ ...form(side), client_secret: "guess" })), 401);
	expectStatus(g, "public wrong basic secret", await call("public wrong basic secret", "/o/token/", form, { headers: { authorization: `Basic ${Buffer.from("public-app:guess").toString("base64")}` } }), 401);
	const issued = tokens(expectStatus(g, "public code exchange", await call("public code exchange", "/o/token/", form), 200));
	const second = tokens(expectStatus(g, "public refresh", await call("public refresh", "/o/token/", (side) => ({ grant_type: "refresh_token", refresh_token: sideOf(issued.refresh, side), client_id: "public-app" })), 200));
	await introspect("public rotated access works", second.access, true);
	expectStatus(g, "public revoke access", await call("public revoke access", "/o/revoke_token/", (side) => ({ token: sideOf(second.access, side), client_id: "public-app" })), 200);
	await introspect("public access revoked", second.access, false);
	expectStatus(g, "public revoke refresh", await call("public revoke refresh", "/o/revoke_token/", (side) => ({ token: sideOf(second.refresh, side), client_id: "public-app", token_type_hint: "refresh_token" })), 200);
	expectStatus(g, "public refresh after revoke", await call("public refresh after revoke", "/o/token/", (side) => ({ grant_type: "refresh_token", refresh_token: sideOf(second.refresh, side), client_id: "public-app" })), 400);

	// device flow
	const start = expectStatus(g, "device start", await call("device start", "/o/device-authorization/", { client_id: "vchat", scope: "tasks" }), 200);
	const device = { d: start.d.json?.device_code, w: start.w.json?.device_code };
	const user = { d: start.d.json?.user_code, w: start.w.json?.user_code };
	await call("device approve", "/o/device/", (side) => ({ user_code: sideOf(user, side), action: "approve" }), { auth: makeAuth("owner", "session") });
	const got = tokens(expectStatus(g, "device token", await call("device token", "/o/token/", (side) => ({ grant_type: "urn:ietf:params:oauth:grant-type:device_code", device_code: sideOf(device, side), client_id: "vchat" })), 200));
	const rotated = tokens(expectStatus(g, "device refresh", await call("device refresh", "/o/token/", (side) => ({ grant_type: "refresh_token", refresh_token: sideOf(got.refresh, side), client_id: "vchat" })), 200));
	await introspect("device access works", rotated.access, true);
	expectStatus(g, "device revoke", await call("device revoke", "/o/revoke_token/", (side) => ({ token: sideOf(rotated.refresh, side), client_id: "vchat" })), 200);
	await introspect("device access revoked", rotated.access, false);
}

// Sign-in tokens that are no tokens at all. Google's certificates are a local stand-in.
async function runGoogleToken() {
	const g = group("google token");
	const headers = { "x-forwarded-for": "203.0.113.130", "cf-connecting-ip": "203.0.113.130" };
	const post = (label, body, extra = {}) => compare(g, label, { method: "POST", path: "/api/v1/auth/google/", headers: { ...headers, ...extra }, body });
	for (const [label, token] of [
		["no dot", "nope"], ["one dot", "a.b"], ["empty middle", "a..c"], ["only dots", ".."], ["four parts", "a.b.c.d"],
		["not base64", "!!.!!.!!"], ["payload not JSON", "eyJhbGciOiJSUzI1NiJ9.bm9wZQ.c2ln"], ["payload a list", "eyJhbGciOiJSUzI1NiJ9.W10.c2ln"],
	]) expectStatus(g, label, await post(label, { id_token: token, device_name: "x" }), 401);
	await post("token a number", { id_token: 5 });
	await post("body a list", []);
	await post("body not JSON", "{", { "content-type": "application/json" });
}

async function runReading() {
	const g = group("reading tasks");
	const shared = { "x-workspace-id": "14" };
	for (const user of ["owner", "member", "viewer", "outsider", "owner-agent"]) {
		for (const kind of ["api", "device", "session", "oauth", "none"]) {
			const auth = makeAuth(user, kind);
			await compare(g, `${user} ${kind} list default`, { path: "/api/v1/tasks/", auth });
			await compare(g, `${user} ${kind} list shared`, { path: "/api/v1/tasks/", auth, headers: shared });
			await compare(g, `${user} ${kind} task 100 shared`, { path: "/api/v1/tasks/100/", auth, headers: shared });
		}
	}
	await compare(g, "owner expired oauth list", { path: "/api/v1/tasks/", auth: makeAuth("owner", "oauth_expired") });
	await compare(g, "owner expired oauth task", { path: "/api/v1/tasks/100/", auth: makeAuth("owner", "oauth_expired"), headers: shared });
	await compare(g, "owner device-grant oauth list", { path: "/api/v1/tasks/", auth: makeAuth("owner", "oauth_device"), headers: shared });
	await compare(g, "owner wrong scope oauth list", { path: "/api/v1/tasks/", auth: makeAuth("owner", "oauth_wrong_scope"), headers: shared });
	await compare(g, "owner wrong resource oauth list", { path: "/api/v1/tasks/", auth: makeAuth("owner", "oauth_wrong_resource"), headers: shared });

	const owner = makeAuth("owner", "api");
	for (const [label, ws] of [
		["own personal 10", "10"], ["shared 14", "14"], ["member personal 11", "11"],
		["nonexistent 9999", "9999"], ["garbage abc", "abc"], ["zero", "0"],
		["negative", "-5"], ["spaced 14", " 14 "], ["trailing junk", "14x"],
		["huge", "999999999999999999999999999"],
	]) {
		await compare(g, `owner workspace ${label} list`, { path: "/api/v1/tasks/", auth: owner, headers: { "x-workspace-id": ws } });
		await compare(g, `owner workspace ${label} task 100`, { path: "/api/v1/tasks/100/", auth: owner, headers: { "x-workspace-id": ws } });
	}
	for (const [label, auth] of [
		["owner api", makeAuth("owner", "api")], ["member api", makeAuth("member", "api")],
		["viewer api", makeAuth("viewer", "api")], ["agent api", makeAuth("owner-agent", "api")],
		["owner session", makeAuth("owner", "session")],
	]) {
		for (const id of [100, 101, 102, 103, 104, 105, 106, 107]) {
			await compare(g, `${label} task ${id} shared`, { path: `/api/v1/tasks/${id}/`, auth, headers: shared });
		}
	}
	for (const id of [108, 109]) await compare(g, `owner task ${id} personal`, { path: `/api/v1/tasks/${id}/`, auth: owner });
	await compare(g, "member task 110 personal", { path: "/api/v1/tasks/110/", auth: makeAuth("member", "api") });
	await compare(g, "viewer task 111 personal", { path: "/api/v1/tasks/111/", auth: makeAuth("viewer", "api") });
	await compare(g, "outsider task 112 personal", { path: "/api/v1/tasks/112/", auth: makeAuth("outsider", "api") });
	await compare(g, "outsider task 100 shared", { path: "/api/v1/tasks/100/", auth: makeAuth("outsider", "api"), headers: shared });
	for (const id of ["999999", "abc", "0", "-1", "999999999999999999999999999"]) {
		await compare(g, `missing task ${id}`, { path: `/api/v1/tasks/${id}/`, auth: owner, headers: shared });
	}
	// Method checks on list and detail (Django DRF Allow / 405 shape).
	for (const method of ["PUT", "DELETE", "PATCH"]) {
		await compare(g, `task list ${method}`, { method, path: "/api/v1/tasks/", auth: owner });
	}
	for (const method of ["PUT", "POST"]) {
		await compare(g, `task detail ${method}`, { method, path: "/api/v1/tasks/100/", auth: owner, headers: shared });
	}
}


let djangoOutboxDebug = "";
function runAsync(cmd, args, opts) {
	return new Promise((resolve, reject) => {
		const child = spawn(cmd, args, { ...opts, stdio: ["ignore", "pipe", "pipe"] });
		let out = "", err = "";
		child.stdout.on("data", (d) => { out += d.toString(); });
		child.stderr.on("data", (d) => { err += d.toString(); });
		child.on("error", reject);
		child.on("close", (code) => {
			if (code === 0) resolve(out);
			else reject(new Error(`${cmd} ${args.join(" ")} failed (${code})\n${out}\n${err}`));
		});
	});
}
async function djangoProcessOutbox() {
	const script = "import os; os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings'); import django; django.setup(); from apps.attachments.models import PendingDeletion; from apps.attachments.services import process_pending_deletions; print('BEFORE', PendingDeletion.objects.count(), list(PendingDeletion.objects.values_list('kind','target','attempts','last_error'))); n=process_pending_deletions(); print('PROCESSED', n)";
	const out = await runAsync(py, ["-c", script], { cwd: repo, env: api.env, encoding: "utf8" });
	djangoOutboxDebug = out;
	const m = /PROCESSED (\d+)/.exec(out);
	return m ? Number(m[1]) : -1;
}
async function runAttachments() {
	const g = group("attachments");
	const owner = makeAuth("owner", "api");
	const member = makeAuth("member", "api");
	const viewer = makeAuth("viewer", "api");
	const outsider = makeAuth("outsider", "api");
	const agent = makeAuth("owner-agent", "api");
	const shared = { "x-workspace-id": "14" };
	const PNG = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), Buffer.from("png-bytes-1234567890")]);
	const TXT = Buffer.from("hello attachment\n", "utf8");
	const createTask = async (label, headers, auth = owner) => {
		const res = await compare(g, label, { method: "POST", path: "/api/v1/tasks/", auth, headers, body: { title: label } });
		return { django: res.d.json?.id, worker: res.w.json?.id };
	};
	const T1 = await createTask("Attachments shared A", shared);
	const T2 = await createTask("Attachments personal", undefined);
	const T3 = await createTask("Attachments shared B", shared);
	const T4 = await createTask("Attachments shared C", shared);
	const T5 = await createTask("Attachments shared comments", shared);
	const T6 = await createTask("Attachments shared move", shared);
	const taskPath = (tid, suffix) => (side) => `/api/v1/tasks/${tid[side]}/${suffix}`;
	const putFake = async (id, data, ct) => {
		const res = await fetch(`http://127.0.0.1:${vup.port}/bucket/vtodo/${id}?sig=1`, { method: "PUT", headers: { "content-type": ct }, body: data });
		return res.status;
	};
	const startUpload = async (label, tid, body, { auth = owner, headers = shared, opts = {} } = {}) => {
		const res = await compare(g, label, (side) => ({ method: "POST", path: `/api/v1/tasks/${tid[side]}/attachments/start/`, auth, headers, body }), { norm: normUuids, ...opts });
		return { res, ids: { django: res.d.json?.file_id, worker: res.w.json?.file_id }, uploadHeaders: { django: res.d.json?.upload_headers?.["Content-Type"], worker: res.w.json?.upload_headers?.["Content-Type"] } };
	};
	const finishUpload = async (label, tid, ids, extra = {}, { auth = owner, headers = shared } = {}) => {
		const res = await compare(g, label, (side) => ({ method: "POST", path: `/api/v1/tasks/${tid[side]}/attachments/finish/`, auth, headers, body: { file_id: ids[side], ...extra } }), { norm: normUuids });
		return { res, ids: { django: res.d.json?.id, worker: res.w.json?.id } };
	};
	const directAttach = async (label, tid, filename, ctype, data, { auth = owner, headers = shared, finishExtra = {} } = {}) => {
		const st = await startUpload(`${label} start`, tid, { filename, content_type: ctype, size: data.length }, { auth, headers });
		if (!st.ids.django || !st.ids.worker) return { st };
		for (const side of ["django", "worker"]) {
			await putFake(st.ids[side], data, st.uploadHeaders[side] ?? ctype);
		}
		const fin = await finishUpload(`${label} finish`, tid, st.ids, finishExtra, { auth, headers });
		return { st, fin, fileIds: st.ids, attIds: fin.ids };
	};
	const listAtts = (label, tid, { auth = owner, headers = shared } = {}) => compare(g, label, (side) => ({ path: `/api/v1/tasks/${tid[side]}/attachments/`, auth, headers }));
	const getAtt = (label, attIds, { auth = owner, headers = shared, suffix = "" } = {}) => compare(g, label, (side) => ({ path: `/api/v1/attachments/${attIds[side]}/${suffix}`, auth, headers }), { norm: normUuids });

	// ---- start validation and wrong types / missing values ----
	await compare(g, "start missing body", (side) => ({ method: "POST", path: `/api/v1/tasks/${T1[side]}/attachments/start/`, auth: owner, headers: shared }));
	const startCases = [
		["start empty object", {}],
		["start array", []],
		["start string", "x"],
		["start number", 5],
		["start null", null],
		["start empty filename", { filename: "", content_type: "image/png", size: 3 }],
		["start blank filename", { filename: "   ", content_type: "image/png", size: 3 }],
		["start missing filename", { content_type: "image/png", size: 3 }],
		["start null filename", { filename: null, content_type: "image/png", size: 3 }],
		["start bool filename", { filename: true, content_type: "image/png", size: 3 }],
		["start number filename", { filename: 123, content_type: "image/png", size: 3 }],
		["start list filename", { filename: ["a"], content_type: "image/png", size: 3 }],
		["start object filename", { filename: { a: 1 }, content_type: "image/png", size: 3 }],
		["start long filename", { filename: "x".repeat(256), content_type: "image/png", size: 3 }],
		["start max filename", { filename: "x".repeat(255), content_type: "image/png", size: 3 }],
		["start null content type", { filename: "a.png", content_type: null, size: 3 }],
		["start number content type", { filename: "a.png", content_type: 5, size: 3 }],
		["start bool content type", { filename: "a.png", content_type: false, size: 3 }],
		["start long content type", { filename: "a.png", content_type: "x".repeat(128), size: 3 }],
		["start missing size", { filename: "a.png", content_type: "image/png" }],
		["start null size", { filename: "a.png", content_type: "image/png", size: null }],
		["start negative size", { filename: "a.png", content_type: "image/png", size: -1 }],
		["start string size", { filename: "a.png", content_type: "image/png", size: "3" }],
		["start float size", { filename: "a.png", content_type: "image/png", size: 3.5 }],
		["start bool size", { filename: "a.png", content_type: "image/png", size: true }],
		["start list size", { filename: "a.png", content_type: "image/png", size: [3] }],
		["start text size", { filename: "a.png", content_type: "image/png", size: "abc" }],
		["start too large", { filename: "a.png", content_type: "image/png", size: 25 * 1024 * 1024 + 1 }],
		["start unsupported zip", { filename: "a.zip", content_type: "application/zip", size: 10 }],
		["start unsupported svg", { filename: "a.svg", content_type: "image/svg+xml", size: 10 }],
		["start docm extension", { filename: "a.docm", content_type: "", size: 10 }],
		["start octet stream md guessed", { filename: "Notes.MD", content_type: "application/octet-stream", size: 3 }],
		["start empty content type png", { filename: "emptyct.png", content_type: "", size: 3 }],
		["start accents emoji filename", { filename: "Café 🚀 résumé.pdf", content_type: "application/pdf", size: 4 }],
		["start extra field ignored", { filename: "ok.txt", content_type: "text/plain", size: 1, extra: "ignored" }],
	];
	for (const [label, body] of startCases) await startUpload(label, T1, body);
	await compare(g, "start malformed json", (side) => ({ method: "POST", path: `/api/v1/tasks/${T1[side]}/attachments/start/`, auth: owner, headers: shared, body: "{bad" }), { norm: normUuids });
	// quota message from vUpload
	vup.ownerLimit = 0;
	await startUpload("start quota exceeded", T1, { filename: "q.png", content_type: "image/png", size: 5 });
	vup.ownerLimit = 1024 * 1024 * 1024;

	// ---- happy path direct upload, idempotent finish, list/get/download ----
	const A1 = await directAttach("notes direct", T1, "notes.md", "", TXT);
	await finishUpload("notes finish twice", T1, A1.fileIds);
	await listAtts("list after notes", T1);
	await getAtt("get notes", A1.attIds);
	await getAtt("notes download", A1.attIds, { suffix: "download/" });
	await getAtt("notes download inline", A1.attIds, { suffix: "download/?inline=1" });
	await getAtt("notes download inline true", A1.attIds, { suffix: "download/?inline=true" });
	await getAtt("notes download redirect false", A1.attIds, { suffix: "download/?redirect=false" });
	await getAtt("notes download redirect zero", A1.attIds, { suffix: "download/?redirect=0" });
	await getAtt("notes download inline and redirect false", A1.attIds, { suffix: "download/?inline=1&redirect=false" });
	const A2 = await directAttach("png direct", T1, "Café 🚀 cat.png", "image/png", PNG);
	await listAtts("list after png", T1);
	await getAtt("png download inline", A2.attIds, { suffix: "download/?inline=1" });
	await getAtt("png download attachment", A2.attIds, { suffix: "download/" });
	await getAtt("png download false", A2.attIds, { suffix: "download/?redirect=false" });
	await getAtt("png download uppercase inline ignored", A2.attIds, { suffix: "download/?inline=True" });
	await getAtt("png download redirect TRUE ignored", A2.attIds, { suffix: "download/?redirect=false&inline=1" });

	// ---- finish validation, wrong values, upload errors ----
	const badStart = await startUpload("finish bad uuid start", T1, { filename: "x.txt", content_type: "text/plain", size: 2 });
	await putFake(badStart.ids.django, Buffer.from("hi"), "text/plain");
	await putFake(badStart.ids.worker, Buffer.from("hi"), "text/plain");
	const finishCases = [
		["finish missing body", {}],
		["finish missing file id", {}],
		["finish null file id", { file_id: null }],
		["finish number file id", { file_id: 5 }],
		["finish bad uuid", { file_id: "not-a-uuid" }],
		["finish short uuid", { file_id: "1234" }],
		["finish null comment", { file_id: badStart.ids.django, comment: null }],
		["finish number comment wrong task", { file_id: badStart.ids.django, comment: 999999 }],
		["finish string comment wrong task", { file_id: badStart.ids.django, comment: "999999" }],
		["finish bad comment type", { file_id: badStart.ids.django, comment: "abc" }],
		["finish bool comment", { file_id: badStart.ids.django, comment: true }],
	];
	for (const [label, body] of finishCases) {
		await compare(g, label, (side) => {
			const b = { ...body };
			if (typeof b.file_id === "string" && b.file_id === badStart.ids.django) b.file_id = side === "django" ? badStart.ids.django : badStart.ids.worker;
			return { method: "POST", path: `/api/v1/tasks/${T1[side]}/attachments/finish/`, auth: owner, headers: shared, body: b };
		}, { norm: normUuids });
	}
	// unknown / malformed / missing uploads
	await finishUpload("finish malformed uuid", T1, { django: "nope", worker: "nope" });
	await finishUpload("finish unknown uuid", T1, { django: "00000000-0000-4000-8000-000000000000", worker: "00000000-0000-4000-8000-000000000000" });
	const never = await startUpload("finish never uploaded start", T1, { filename: "never.txt", content_type: "text/plain", size: 2 });
	await finishUpload("finish never uploaded", T1, never.ids);
	const reject = await startUpload("finish rejected start", T1, { filename: "evil.png", content_type: "image/png", size: 41 });
	await putFake(reject.ids.django, Buffer.concat([Buffer.from("MZ"), Buffer.alloc(39, 0x78)]), "image/png");
	await putFake(reject.ids.worker, Buffer.concat([Buffer.from("MZ"), Buffer.alloc(39, 0x78)]), "image/png");
	await finishUpload("finish rejected wrong content", T1, reject.ids);
	const wrongLen = await startUpload("finish wrong size start", T1, { filename: "len.png", content_type: "image/png", size: PNG.length });
	await putFake(wrongLen.ids.django, PNG, "image/png");
	await putFake(wrongLen.ids.worker, PNG, "image/png");
	const extraPut = Buffer.concat([PNG, Buffer.from("extra")]);
	await putFake(wrongLen.ids.django, extraPut, "image/png");
	await putFake(wrongLen.ids.worker, extraPut, "image/png");
	await finishUpload("finish rejected wrong size", T1, wrongLen.ids);
	// upload by another workspace cannot be claimed
	const otherWs = await startUpload("other workspace upload start", T1, { filename: "mine.txt", content_type: "text/plain", size: 2 });
	await putFake(otherWs.ids.django, Buffer.from("hi"), "text/plain");
	await putFake(otherWs.ids.worker, Buffer.from("hi"), "text/plain");
	await compare(g, "finish upload in other workspace", (side) => ({ method: "POST", path: `/api/v1/tasks/${T2[side]}/attachments/finish/`, auth: owner, headers: {}, body: { file_id: otherWs.ids[side] } }), { norm: normUuids });
	// already attached file onto another task
	await compare(g, "finish attached file other task", (side) => ({ method: "POST", path: `/api/v1/tasks/${T3[side]}/attachments/finish/`, auth: owner, headers: shared, body: { file_id: A1.fileIds[side] } }), { norm: normUuids });
	// lost answer on complete: retry after the connection drops still finishes once
	const lostComplete = await startUpload("lost complete start", T1, { filename: "lost.txt", content_type: "text/plain", size: 3 });
	await putFake(lostComplete.ids.django, Buffer.from("abc"), "text/plain");
	await putFake(lostComplete.ids.worker, Buffer.from("abc"), "text/plain");
	vup.dropNextComplete = false;
	for (const side of ["django", "worker"]) vup.dropComplete.add(lostComplete.ids[side]);
	await finishUpload("lost complete finish", T1, lostComplete.ids);

	// ---- multipart upload ----
	await compare(g, "upload multipart png", (side) => ({ method: "POST", path: `/api/v1/tasks/${T1[side]}/attachments/`, auth: owner, headers: shared, multipart: { fields: {}, files: [{ name: "file", filename: "multipart.png", contentType: "image/png", data: PNG }] } }), { norm: normUuids });
	await compare(g, "upload multipart text comment", (side) => ({ method: "POST", path: `/api/v1/tasks/${T1[side]}/attachments/`, auth: owner, headers: shared, multipart: { fields: { comment: "notanid" }, files: [{ name: "file", filename: "a.txt", contentType: "text/plain", data: "hello" }] } }));
	await compare(g, "upload multipart missing file", (side) => ({ method: "POST", path: `/api/v1/tasks/${T1[side]}/attachments/`, auth: owner, headers: shared, multipart: { fields: { other: "x" }, files: [] } }));
	await compare(g, "upload multipart rejected bytes", (side) => ({ method: "POST", path: `/api/v1/tasks/${T1[side]}/attachments/`, auth: owner, headers: shared, multipart: { fields: {}, files: [{ name: "file", filename: "bad.png", contentType: "image/png", data: "MZxxxxxxxx" }] } }));
	await compare(g, "upload multipart unsupported type", (side) => ({ method: "POST", path: `/api/v1/tasks/${T1[side]}/attachments/`, auth: owner, headers: shared, multipart: { fields: {}, files: [{ name: "file", filename: "a.zip", contentType: "application/zip", data: "PK" }] } }));
	await compare(g, "upload multipart accents emoji", (side) => ({ method: "POST", path: `/api/v1/tasks/${T1[side]}/attachments/`, auth: owner, headers: shared, multipart: { fields: {}, files: [{ name: "file", filename: "Crème 🎉.txt", contentType: "text/plain", data: "héllo" }] } }), { norm: normUuids });
	await compare(g, "upload json no file", (side) => ({ method: "POST", path: `/api/v1/tasks/${T1[side]}/attachments/`, auth: owner, headers: shared, body: { comment: null } }));

	// ---- roles, isolation, another person's file ----
	await listAtts("list as member", T1, { auth: member });
	await listAtts("list as viewer", T1, { auth: viewer });
	await listAtts("list as outsider shared", T1, { auth: outsider });
	await getAtt("get as member", A1.attIds, { auth: member });
	await getAtt("get as viewer", A1.attIds, { auth: viewer });
	await getAtt("get as outsider shared", A1.attIds, { auth: outsider });
	await getAtt("get as owner personal workspace", A1.attIds, { auth: owner, headers: {} });
	await getAtt("download as owner personal workspace", A1.attIds, { auth: owner, headers: {}, suffix: "download/" });
	await getAtt("get as outsider personal", A1.attIds, { auth: outsider, headers: {} });
	await getAtt("get unknown attachment", { django: 999999, worker: 999999 });
	await getAtt("get nonnumeric attachment", { django: "abc", worker: "abc" });
	await startUpload("start as viewer", T1, { filename: "v.png", content_type: "image/png", size: 3 }, { auth: viewer });
	await finishUpload("finish as viewer", T1, A1.fileIds, {}, { auth: viewer });
	await compare(g, "upload multipart as viewer", (side) => ({ method: "POST", path: `/api/v1/tasks/${T1[side]}/attachments/`, auth: viewer, headers: shared, multipart: { fields: {}, files: [{ name: "file", filename: "v.txt", contentType: "text/plain", data: "hi" }] } }));
	await startUpload("start as outsider", T1, { filename: "o.png", content_type: "image/png", size: 3 }, { auth: outsider });
	await compare(g, "start as agent", (side) => ({ method: "POST", path: `/api/v1/tasks/${T1[side]}/attachments/start/`, auth: agent, headers: shared, body: { filename: "agent.txt", content_type: "text/plain", size: 2 } }), { norm: normUuids });
	const M1 = await directAttach("member uploads", T1, "member.txt", "text/plain", Buffer.from("mine"), { auth: member });
	await getAtt("member delete own file", M1.attIds, { auth: member, suffix: "" });
	await compare(g, "member delete others file", (side) => ({ method: "DELETE", path: `/api/v1/attachments/${A1.attIds[side]}/`, auth: member, headers: shared }));
	await compare(g, "member delete own file DELETE", (side) => ({ method: "DELETE", path: `/api/v1/attachments/${M1.attIds[side]}/`, auth: member, headers: shared }));
	await getAtt("member file gone", M1.attIds, { auth: owner });
	// owner can delete another member's upload
	const M2 = await directAttach("member uploads 2", T1, "member2.txt", "text/plain", Buffer.from("mine2"), { auth: member });
	await compare(g, "owner deletes member file", (side) => ({ method: "DELETE", path: `/api/v1/attachments/${M2.attIds[side]}/`, auth: owner, headers: shared }));
	// viewer cannot delete even own upload attempt impossible; delete nonexistent as viewer checks role first
	await compare(g, "viewer delete attachment", (side) => ({ method: "DELETE", path: `/api/v1/attachments/${A1.attIds[side]}/`, auth: viewer, headers: shared }));
	await compare(g, "viewer delete unknown attachment", (side) => ({ method: "DELETE", path: `/api/v1/attachments/999999/`, auth: viewer, headers: shared }));

	// ---- delete, outbox down, retry, lost delete answer ----
	const D1 = await directAttach("delete me direct", T1, "delete-me.txt", "text/plain", Buffer.from("bye"));
	await compare(g, "delete attachment", (side) => ({ method: "DELETE", path: `/api/v1/attachments/${D1.attIds[side]}/`, auth: owner, headers: shared }));
	await getAtt("deleted attachment gone", D1.attIds);
	await compare(g, "delete attachment again", (side) => ({ method: "DELETE", path: `/api/v1/attachments/${D1.attIds[side]}/`, auth: owner, headers: shared }));
	await compare(g, "delete attachment wrong method", (side) => ({ method: "PUT", path: `/api/v1/attachments/${A1.attIds[side]}/`, auth: owner, headers: shared, body: {} }));
	// down: row + pending deletion in one atomic step, immediate attempt fails
	const D2 = await directAttach("down delete direct", T1, "down-me.txt", "text/plain", Buffer.from("down"));
	vup.down = true;
	await compare(g, "delete while vupload down", (side) => ({ method: "DELETE", path: `/api/v1/attachments/${D2.attIds[side]}/`, auth: owner, headers: shared }));
	vup.down = false;
	const pendingBefore = await compare(g, "list after down delete", (side) => ({ path: `/api/v1/tasks/${T1[side]}/attachments/`, auth: owner, headers: shared }));
	const wout = await fetch(`http://127.0.0.1:${api.workerPort}/_test/outbox`, { method: "POST", headers: { "x-loader-token": "test-loader-secret" } });
	const woutJson = await wout.json();
	const doutN = await djangoProcessOutbox();
	if (doutN !== 1 || woutJson.processed !== 1) throw new Error(`outbox retry counts django=${doutN} worker=${JSON.stringify(woutJson)} djangoOut=${djangoOutboxDebug}`);
	await compare(g, "list after outbox retry", (side) => ({ path: `/api/v1/tasks/${T1[side]}/attachments/`, auth: owner, headers: shared }));
	// lost delete answer at vUpload: first delete happens but ack dropped, retry gets 404 (ok)
	const D3 = await directAttach("lost delete ack direct", T1, "lost-delete.txt", "text/plain", Buffer.from("ld"));
	for (const side of ["django", "worker"]) vup.dropDelete.add(D3.fileIds[side]);
	await compare(g, "delete attachment lost ack", (side) => ({ method: "DELETE", path: `/api/v1/attachments/${D3.attIds[side]}/`, auth: owner, headers: shared }));
	for (const side of ["django", "worker"]) if (vup.files.has(D3.fileIds[side])) throw new Error(`lost delete ack file still in fake ${side}`);
	// slow vUpload -> 5s timeout 503
	vup.delayMs = 5200;
	await startUpload("start slow vupload", T1, { filename: "slow.txt", content_type: "text/plain", size: 1 });
	vup.delayMs = 0;
	// connection refused/away (socket closes)
	vup.downMode = "close";
	await startUpload("start vupload closed", T1, { filename: "away.txt", content_type: "text/plain", size: 1 });
	vup.downMode = "";

	// ---- comments with attachments ----
	const T5h = shared;
	await compare(g, "comment multipart file", (side) => ({ method: "POST", path: `/api/v1/tasks/${T5[side]}/comments/`, auth: owner, headers: T5h, multipart: { fields: { body: "see file" }, files: [{ name: "files", filename: "c.txt", contentType: "text/plain", data: "comment file" }] } }), { norm: normUuids });
	await compare(g, "comment only file", (side) => ({ method: "POST", path: `/api/v1/tasks/${T5[side]}/comments/`, auth: owner, headers: T5h, multipart: { fields: {}, files: [{ name: "files", filename: "only.png", contentType: "image/png", data: PNG }] } }), { norm: normUuids });
	await compare(g, "comment json bad file id", (side) => ({ method: "POST", path: `/api/v1/tasks/${T5[side]}/comments/`, auth: owner, headers: T5h, body: { body: "bad file", file_ids: ["nope"] } }));
	await compare(g, "comment only bad file id", (side) => ({ method: "POST", path: `/api/v1/tasks/${T5[side]}/comments/`, auth: owner, headers: T5h, body: { body: "", file_ids: ["nope"] } }));
	await compare(g, "comment multipart bad file only", (side) => ({ method: "POST", path: `/api/v1/tasks/${T5[side]}/comments/`, auth: owner, headers: T5h, multipart: { fields: {}, files: [{ name: "files", filename: "evil.png", contentType: "image/png", data: "MZbad" }] } }));
	const tooManyFiles = [];
	for (let i = 0; i < 11; i++) tooManyFiles.push({ name: "files", filename: `f${i}.txt`, contentType: "text/plain", data: "x" });
	await compare(g, "comment too many files", (side) => ({ method: "POST", path: `/api/v1/tasks/${T5[side]}/comments/`, auth: owner, headers: T5h, multipart: { fields: { body: "too many" }, files: tooManyFiles } }));
	const cmStart = await startUpload("comment file id start", T5, { filename: "byid.md", content_type: "", size: 4 });
	await putFake(cmStart.ids.django, Buffer.from("# hi"), "text/markdown");
	await putFake(cmStart.ids.worker, Buffer.from("# hi"), "text/markdown");
	await compare(g, "comment json file_ids", (side) => ({ method: "POST", path: `/api/v1/tasks/${T5[side]}/comments/`, auth: owner, headers: T5h, body: { body: "see by id", file_ids: [cmStart.ids[side]] } }), { norm: normUuids });
	await compare(g, "comments list", (side) => ({ path: `/api/v1/tasks/${T5[side]}/comments/`, auth: owner, headers: T5h }));
	await compare(g, "comments task attachments", (side) => ({ path: `/api/v1/tasks/${T5[side]}/attachments/`, auth: owner, headers: T5h }));
	// delete comment with attachment -> queued + processed
	const cmFile = await startUpload("comment delete file start", T5, { filename: "cascade.txt", content_type: "text/plain", size: 4 });
	await putFake(cmFile.ids.django, Buffer.from("casc"), "text/plain");
	await putFake(cmFile.ids.worker, Buffer.from("casc"), "text/plain");
	const comWithFile = await compare(g, "comment with file for delete", (side) => ({ method: "POST", path: `/api/v1/tasks/${T5[side]}/comments/`, auth: owner, headers: T5h, body: { body: "delete my file comment", file_ids: [cmFile.ids[side]] } }), { norm: normUuids });
	const comIds = { django: comWithFile.d.json?.id, worker: comWithFile.w.json?.id };
	await compare(g, "delete comment with file", (side) => ({ method: "DELETE", path: `/api/v1/comments/${comIds[side]}/`, auth: owner, headers: T5h }));
	for (const side of ["django", "worker"]) if (vup.files.has(cmFile.ids[side])) throw new Error(`comment delete file still in fake ${side}`);
	const comRes = await compare(g, "comment for delete", (side) => ({ method: "POST", path: `/api/v1/tasks/${T5[side]}/comments/`, auth: owner, headers: T5h, body: { body: "delete my comment" } }));
	const comIds2 = { django: comRes.d.json?.id, worker: comRes.w.json?.id };
	await compare(g, "delete comment", (side) => ({ method: "DELETE", path: `/api/v1/comments/${comIds2[side]}/`, auth: owner, headers: T5h }));

	// ---- task delete cascades files and comments ----
	const TD = await directAttach("task delete attach", T4, "task-file.txt", "text/plain", Buffer.from("taskdelete"));
	await compare(g, "task delete with file", (side) => ({ method: "DELETE", path: `/api/v1/tasks/${T4[side]}/`, auth: owner, headers: shared }));
	await listAtts("task deleted attachments gone", T4);
	for (const side of ["django", "worker"]) if (vup.files.has(TD.fileIds[side])) throw new Error(`task delete file still in fake ${side}`);

	// ---- move task with files to another workspace ----
	const TM = await directAttach("move task attach", T6, "move-me.txt", "text/plain", Buffer.from("move"));
	await getAtt("move attach before", TM.attIds);
	const moveRes = await compare(g, "move task with file", (side) => ({ method: "POST", path: "/api/v1/tasks/move-workspace/", auth: owner, headers: shared, body: { ids: [T6[side]], workspace: 10 } }));
	await listAtts("moved task attachments in personal", T6, { headers: {} });
	await listAtts("moved task attachments in shared", T6, { headers: shared });
	await getAtt("moved attachment in personal", TM.attIds, { headers: {} });
	await getAtt("moved attachment in shared", TM.attIds, { headers: shared });
	await getAtt("moved attachment download personal", TM.attIds, { headers: {}, suffix: "download/?redirect=false" });
	await compare(g, "delete moved task file", (side) => ({ method: "DELETE", path: `/api/v1/attachments/${TM.attIds[side]}/`, auth: owner, headers: {} }));

	// ---- tables match after all mutations ----
	await compareTables("attachments");
}


// ── MCP host /mcp (T17/T18) ─────────────────────────────────────────────────
function mcpHeaders(extra = {}) {
	return { accept: "application/json, text/event-stream", "content-type": "application/json", ...extra };
}
function rpcBody(method, params, id = 1, extra = {}) {
	return JSON.stringify({ jsonrpc: "2.0", id, method, ...(params !== undefined ? { params } : {}), ...extra });
}
async function mcpReq(g, label, req, opts = {}) {
	if (!djangoAsgiChild) await startDjangoAsgi(api.djangoAsgiPort, api.env);
	const build = (side) => {
		const r = typeof req === "function" ? req(side) : req;
		const spec = {
			asgi: true,
			method: r.method ?? "POST",
			path: r.path ?? "/mcp",
			headers: mcpHeaders(r.headers ?? {}),
			auth: r.token ? { kind: "bearer", value: r.token } : undefined,
			body: r.body,
		};
		if (r.rawBody !== undefined) spec.body = r.rawBody;
		if (r.noAuth) spec.auth = undefined;
		return spec;
	};
	return compare(g, label, typeof req === "function" ? build : build("django"), opts);
}
function toolCallBody(name, args = {}, id = 1) {
	return rpcBody("tools/call", { name, arguments: args }, id);
}
const MCP_OWNER = "oauth-owner-active";
const MCP_MEMBER = "oauth-member-active";
const MCP_VIEWER = "oauth-viewer-active";
const MCP_OUTSIDER = "oauth-outsider-active";
const MCP_AGENT = "oauth-agent-active";

async function runMcp() {
	const g = group("mcp");
	allow("mcp", "metadata root*", "root protected-resource metadata is served on every host in the port; Django FastMCP mounts only the /mcp metadata path", "ADDRESSES.md section 1/2");
	allow("mcp", "export_tasks shared*", "timed DUE/DTSTART use TZID in the caller's zone (local due_time)", "RULES.md: vTodo time of day is the person's local time everywhere");
	allow("mcp", "schema empty export_tasks", "timed DUE/DTSTART use TZID in the caller's zone (local due_time)", "RULES.md: vTodo time of day is the person's local time everywhere");
	const owner = { token: MCP_OWNER };
	const call = (label, name, args = {}, extra = {}) => mcpReq(g, label, {
		...owner, ...extra,
		body: toolCallBody(name, args, extra.id ?? 1),
	}, extra.opts ?? {});
	const tools = async (label, body, extra = {}) => mcpReq(g, label, { ...owner, ...extra, body }, extra.opts ?? {});

	// ── protocol / host / auth ───────────────────────────────────────────
	await mcpReq(g, "unauthenticated POST", { noAuth: true, body: rpcBody("tools/list") });
	await mcpReq(g, "bad token", { token: "nope", body: rpcBody("tools/list") });
	await mcpReq(g, "expired token", { token: "oauth-owner-expired", body: rpcBody("tools/list") });
	await mcpReq(g, "wrong scope token", { token: "oauth-wrong-scope", body: rpcBody("tools/list") });
	await mcpReq(g, "wrong resource token", { token: "oauth-wrong-resource", body: rpcBody("tools/list") });
	allow("mcp", "old resource token new host", "old and new MCP resources are accepted as aliases for the same vTodo app in the port", "ADDRESSES.md section 2.3");
	await mcpReq(g, "old resource token new host", { token: "oauth-owner-old", body: rpcBody("tools/list") });
	await mcpReq(g, "device oauth token", { token: "oauth-device-owner", body: rpcBody("tools/list") });
	await mcpReq(g, "session auth not bearer", { noAuth: true, headers: { cookie: `sessionid=${seed.users.owner.session.django}` }, body: rpcBody("tools/list") });
	await mcpReq(g, "GET mcp no sse", { method: "GET", headers: { accept: "application/json" } });
	allow("mcp", "GET mcp sse", "405 instead of an idle stream: a Worker's empty stream ends at once and clients asked again every second", "2026-12-29, seen live; vPages answers the same");
	await mcpReq(g, "GET mcp sse", { method: "GET", headers: { accept: "text/event-stream" }});
	await mcpReq(g, "DELETE mcp", { method: "DELETE" });
	await mcpReq(g, "PUT mcp", { method: "PUT", body: "{}" });
	await mcpReq(g, "PATCH mcp", { method: "PATCH", body: "{}" });
	await mcpReq(g, "OPTIONS mcp", { method: "OPTIONS", headers: { } });
	await mcpReq(g, "metadata root", { method: "GET", path: "/.well-known/oauth-protected-resource", headers: { accept: "*/*" }, noAuth: true });
	await mcpReq(g, "metadata mcp", { method: "GET", path: "/.well-known/oauth-protected-resource/mcp", headers: { accept: "*/*" }, noAuth: true });
	await mcpReq(g, "metadata POST", { method: "POST", path: "/.well-known/oauth-protected-resource/mcp", noAuth: true }, { norm: (v) => typeof v === "string" && /^[A-Z, ]+$/.test(v) && v.includes(",") ? v.split(", ").sort().join(", ") : v });
	await mcpReq(g, "metadata OPTIONS", { method: "OPTIONS", path: "/.well-known/oauth-protected-resource/mcp", noAuth: true });

	await mcpReq(g, "content type text", { headers: { "content-type": "text/plain" }, body: rpcBody("tools/list") });
	await mcpReq(g, "content type missing", { headers: { "content-type": "" }, body: rpcBody("tools/list") });
	await mcpReq(g, "content type charset", { headers: { "content-type": "application/json; charset=utf-8" }, body: rpcBody("tools/list") });
	await mcpReq(g, "content type json second in list", { headers: { "content-type": "text/plain, application/json; charset=utf-8" }, body: rpcBody("tools/list") });
	await mcpReq(g, "content type json first in list", { headers: { "content-type": "application/json, text/plain" }, body: rpcBody("tools/list") });
	await mcpReq(g, "accept wildcard", { headers: { accept: "*/*" }, body: rpcBody("tools/list") });
	await mcpReq(g, "accept missing", { headers: { accept: "" }, body: rpcBody("tools/list") });
	await mcpReq(g, "accept only json", { headers: { accept: "application/json" }, body: rpcBody("tools/list") });
	await mcpReq(g, "accept only sse", { headers: { accept: "text/event-stream" }, body: rpcBody("tools/list") });
	await mcpReq(g, "accept json with q", { headers: { accept: "application/json; q=0.9" }, body: rpcBody("tools/list") });
	await mcpReq(g, "slash redirect POST", { path: "/mcp/", body: rpcBody("tools/list") });
	await mcpReq(g, "slash redirect query", { path: "/mcp/?x=1", method: "GET", headers: { accept: "text/event-stream" } });
	const hugePad = "x".repeat(4 * 1024 * 1024 + 1);
	await mcpReq(g, "body too large", { rawBody: `{"jsonrpc":"2.0","id":1,"method":"ping","pad":"${hugePad}"}` });
	await mcpReq(g, "bogus protocol header", { headers: { "mcp-protocol-version": "2020-01-01" }, body: rpcBody("tools/list") });
	for (const v of ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-07-28", ""]) {
		await mcpReq(g, `protocol header ${v || "empty"}`, { headers: { "mcp-protocol-version": v }, body: rpcBody("tools/list") });
	}
	await mcpReq(g, "empty body", { headers: { "content-type": "application/json" }, body: undefined });
	await mcpReq(g, "bad json", { body: "{bad" });
	for (const bad of ["{", "[", "{\"a\":}", "{\"a\":1,}", "{\"a\":1} trailing", "{}", "not json", "{\"a\" 1}", "\"unterminated", "[1,]", "{\"a\":1,,\"b\":2}"]) {
		await mcpReq(g, `parse ${bad}`, { rawBody: bad });
	}
	await mcpReq(g, "empty string json", { rawBody: "" });
	await mcpReq(g, "json null", { rawBody: "null" });
	await mcpReq(g, "json array", { rawBody: "[]" });
	await mcpReq(g, "json string", { rawBody: "\"x\"" });
	await mcpReq(g, "json number", { rawBody: "3" });
	await mcpReq(g, "batch array", { rawBody: `[${rpcBody("ping", undefined, 1)}]` });

	// ── initialize / ping / lists ────────────────────────────────────────
	for (const v of ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "bogus"]) {
		await tools(`initialize ${v}`, JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: v, capabilities: {}, clientInfo: { name: "probe", version: "1.0" } } }));
	}
	await tools("initialize missing params", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize" }));
	await tools("initialize bad capabilities", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: "2025-06-18", capabilities: "x", clientInfo: { name: "p", version: "1" } } }));
	await tools("ping", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "ping" }));
	await tools("ping params obj", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "ping", params: {} }));
	await tools("ping params list", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "ping", params: [] }));
	await tools("notifications initialized", JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }));
	await tools("notification no id", JSON.stringify({ jsonrpc: "2.0", method: "ping" }));
	await tools("response posted", JSON.stringify({ jsonrpc: "2.0", id: 1, result: {} }));
	await tools("error posted", JSON.stringify({ jsonrpc: "2.0", id: 1, error: { code: 1, message: "x" } }));
	for (const id of ["abc", 5, -2, 1.5, true, null]) {
		await tools(`id ${JSON.stringify(id)}`, JSON.stringify({ jsonrpc: "2.0", id, method: "ping" }));
	}
	await tools("missing jsonrpc", JSON.stringify({ id: 1, method: "ping" }));
	await tools("bad jsonrpc literal", JSON.stringify({ jsonrpc: "1.0", id: 1, method: "ping" }));
	await tools("missing method", JSON.stringify({ jsonrpc: "2.0", id: 1 }));
	await tools("method number", JSON.stringify({ jsonrpc: "2.0", id: 1, method: 4 }));
	await tools("orphan notification missing method", JSON.stringify({ jsonrpc: "2.0" }));
	await tools("orphan response missing result", JSON.stringify({ jsonrpc: "2.0", id: 1 }));
	await tools("unknown method", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "bogus/method" }));
	await tools("valid completion no handler", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "completion/complete", params: { ref: { type: "ref/prompt", name: "x" }, argument: { name: "a", value: "b" } } }));
	await tools("valid subscribe no handler", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "resources/subscribe", params: { uri: "vtodo://statuses" } }));
	await tools("valid unsubscribe no handler", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "resources/unsubscribe", params: { uri: "vtodo://statuses" } }));
	await tools("prompts/get unknown", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "prompts/get", params: { name: "nope" } }));
	const tl = await tools("tools/list", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list" }));
	if (tl.d?.text !== tl.w?.text) {
		let i = 0;
		while (i < tl.d.text.length && i < tl.w.text.length && tl.d.text[i] === tl.w.text[i]) i++;
		throw new Error(`tools/list text is not byte-exact at ${i}: django=${JSON.stringify(tl.d.text.slice(Math.max(0, i - 40), i + 80))} worker=${JSON.stringify(tl.w.text.slice(Math.max(0, i - 40), i + 80))}`);
	}
	// Generated schema validation matrix: empty args and one wrong-typed argument per property.
	const toolSchemas = tl.d.json.result.tools;
	function badFor(prop) {
		let p = prop;
		if (Array.isArray(p.anyOf)) {
			const nonNull = p.anyOf.filter((x) => x.type !== "null");
			if (nonNull.some((x) => x.type === "integer") && nonNull.some((x) => x.type === "string")) return [];
			if (nonNull.length === 1) p = nonNull[0];
			else return [];
		}
		if (p.type === "string") return 123;
		if (p.type === "integer") return "abc";
		if (p.type === "boolean") return "maybe";
		if (p.type === "array") return p.items?.type === "integer" ? ["x"] : [5];
		if (p.type === "object" || p.additionalProperties) return "notadict";
		return [];
	}
	for (const t of toolSchemas) {
		await call(`schema empty ${t.name}`, t.name, {});
		for (const [arg, prop] of Object.entries(t.inputSchema.properties ?? {})) {
			await call(`schema bad ${t.name}.${arg}`, t.name, { [arg]: badFor(prop) });
		}
	}
	await call("schema dict str value", "create_task", { title: "x", field_reasons: { a: 5 } });
	await call("schema json list string", "reorder_tasks", { ids: "[100,101]", workspace: 14 });
	await call("schema json dict valid", "list_tasks", { custom_fields: "{\"Priority\":\"Critical\"}", workspace: 14 });
	await tools("tools/list empty params", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list", params: {} }));
	await tools("tools/list cursor", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list", params: { cursor: "x" } }));
	await tools("tools/list cursor number", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list", params: { cursor: 3 } }));
	const rl = await tools("resources/list", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "resources/list" }));
	if (rl.d?.text !== rl.w?.text) throw new Error("resources/list text is not byte-exact between Django and Worker");
	await tools("resources/templates/list", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "resources/templates/list" }));
	await tools("prompts/list", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "prompts/list" }));
	await tools("logging/setLevel", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "logging/setLevel", params: { level: "info" } }));
	await tools("completion/complete", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "completion/complete", params: {} }));

	// ── resources ────────────────────────────────────────────────────────
	for (const uri of ["vtodo://statuses", "vtodo://tasks/today", "vtodo://tasks/overdue", "vtodo://missing"]) {
		await tools(`resource read ${uri}`, JSON.stringify({ jsonrpc: "2.0", id: 1, method: "resources/read", params: { uri } }));
	}
	await tools("resource read missing uri", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "resources/read", params: {} }));
	// Resource today/overdue: caller account timezone (Django uses server local date; port follows BUGS #10).
	const localDate = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
	const dateInZone = (zone) => {
		const parts = new Intl.DateTimeFormat("en-US", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date());
		const get = (t) => parts.find((p) => p.type === t).value;
		return `${get("year")}-${get("month")}-${get("day")}`;
	};
	const serverToday = new Date().toISOString().slice(0, 10);
	const tzChoices = [
		{ name: "plus", zone: "Pacific/Kiritimati", token: seed.mcp_extra.tzplus },
		{ name: "minus", zone: "Pacific/Pago_Pago", token: seed.mcp_extra.tzminus },
	];
	const tzChoice = tzChoices.find((c) => dateInZone(c.zone) !== serverToday) ?? tzChoices[0];
	const tzLocalToday = dateInZone(tzChoice.zone);
	const tzDue = tzLocalToday > serverToday ? serverToday : tzLocalToday;
	allow("mcp", "resource read tz today", "MCP today resource uses the caller account timezone; Django uses the server date", "port/BUGS.md #10");
	allow("mcp", "resource read tz overdue", "MCP overdue resource uses the caller account timezone; Django uses the server date", "port/BUGS.md #10");
	await mcpReq(g, `create tz task (${tzChoice.name})`, { token: tzChoice.token, body: toolCallBody("create_task", { title: "Timezone due task", due_date: tzDue }, 1) });
	await mcpReq(g, "resource read tz today", { token: tzChoice.token, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "resources/read", params: { uri: "vtodo://tasks/today" } }) });
	await mcpReq(g, "resource read tz overdue", { token: tzChoice.token, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "resources/read", params: { uri: "vtodo://tasks/overdue" } }) });

	// ── tool schema validation / unknown ─────────────────────────────────
	await call("unknown tool", "does_not_exist");
	await call("list_workspaces", "list_workspaces");
	await tools("arguments null", toolCallBody("list_workspaces", null));
	await tools("arguments omitted", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "list_workspaces" } }));
	await tools("arguments array", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "list_workspaces", arguments: [] } }));
	await tools("tools/call missing name", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { arguments: {} } }));
	await call("missing required", "get_task", {});
	await call("bad int", "get_task", { id: "abc" });
	await call("float int", "get_task", { id: 1.5 });
	await call("string int", "get_task", { id: "100" });
	await call("bool int", "get_task", { id: true });
	await call("json string list", "reorder_tasks", { ids: "[100,101]" });
	await call("bad list elem", "reorder_tasks", { ids: [100, "x"] });
	await call("bad union", "list_projects", { workspace: [1] });
	await call("dict field", "list_tasks", { custom_fields: "{\"Priority\":\"Critical\"}" });
	await call("bad dict value", "create_task", { title: "x", field_reasons: { "Waiting on": 5 } });
	await call("bool parse", "list_tasks", { include_done: "yes" });
	await call("bool bad", "list_tasks", { include_done: "maybe" });
	await call("extra args ignored", "list_workspaces", { wat: 1 }, { body: toolCallBody("list_workspaces", { wat: 1 }) });
	await call("unicode args", "create_task", { title: "café 🚀 \u0001" });
	await call("emoji list_tasks", "list_tasks", { tags: ["🔥", "café"] });

	// ── basic tools read/list/errors ────────────────────────────────────
	await call("list_workspaces owner", "list_workspaces", {}, { token: MCP_OWNER });
	await call("list_workspaces member", "list_workspaces", {}, { token: MCP_MEMBER });
	await call("list_workspaces viewer", "list_workspaces", {}, { token: MCP_VIEWER });
	await call("list_workspaces outsider", "list_workspaces", {}, { token: MCP_OUTSIDER });
	await call("list_workspaces agent", "list_workspaces", {}, { token: MCP_AGENT });
	await call("list_agents", "list_agents");
	await call("list_fields personal", "list_fields");
	await call("list_fields shared", "list_fields", { workspace: 14 });
	await call("list_fields shared name", "list_fields", { workspace: "team" });
	await call("list_fields unknown ws", "list_fields", { workspace: "Nope" });
	await call("list_assignees shared", "list_assignees", { workspace: 14 });
	await call("list_statuses", "list_statuses");
	await call("list_statuses shared", "list_statuses", { workspace: "Team" });
	await call("list_projects personal", "list_projects");
	await call("list_projects shared", "list_projects", { workspace: 14 });
	await call("list_projects shared archived", "list_projects", { workspace: 14, include_archived: true });
	await call("list_tasks personal", "list_tasks");
	await call("list_tasks shared", "list_tasks", { workspace: 14 });
	await call("list_tasks shared archived", "list_tasks", { workspace: 14, include_archived: true });
	await call("list_tasks shared include_done", "list_tasks", { workspace: 14, include_done: true });
	await call("list_tasks shared status done", "list_tasks", { workspace: 14, status: "done" });
	await call("list_tasks shared status empty", "list_tasks", { workspace: 14, status: "" });
	await call("list_tasks tags", "list_tasks", { workspace: 14, tags: ["home", "urgent"] });
	await call("list_tasks exclude tags", "list_tasks", { workspace: 14, exclude_tags: ["home", "old"] });
	await call("list_tasks project inbox", "list_tasks", { workspace: 14, project: "inbox" });
	await call("list_tasks project name", "list_tasks", { workspace: 14, project: "chores" });
	await call("list_tasks project none", "list_tasks", { workspace: 14, project: "none" });
	await call("list_tasks project unknown", "list_tasks", { workspace: 14, project: "Nope" });
	await call("list_tasks custom fields", "list_tasks", { workspace: 14, custom_fields: { Priority: "Critical", "Waiting on": null } });
	await call("list_tasks assignee me", "list_tasks", { workspace: 14, assignee: "me" });
	await call("list_tasks assignee none", "list_tasks", { workspace: 14, assignee: "none" });
	await call("list_tasks claimable", "list_tasks", { workspace: 14, claimable: true });
	await call("list_tasks act_as agent", "list_tasks", { workspace: 14, act_as: "Owner Agent" });
	await call("get_task shared", "get_task", { id: 100, workspace: 14 });
	await call("get_task shared viewer", "get_task", { id: 100, workspace: 14 }, { token: MCP_VIEWER });
	await call("get_task outsider shared", "get_task", { id: 100, workspace: 14 }, { token: MCP_OUTSIDER });
	await call("get_task personal missing", "get_task", { id: 100 });
	await call("get_task unknown id", "get_task", { id: 99999, workspace: 14 });
	await call("list_comments", "list_comments", { task_id: 100, workspace: 14 });
	await call("list_activity", "list_activity", { task_id: 100, workspace: 14 });
	await call("list_attachments", "list_attachments", { task_id: 100, workspace: 14 });
	await call("export_tasks shared", "export_tasks", { workspace: 14 });
	await call("import_tasks dry", "import_tasks", { ics: "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//x//EN\r\nEND:VCALENDAR\r\n", workspace: 14 });
	await call("import_tasks bad", "import_tasks", { ics: "not ics", workspace: 14 });

	// ── statuses / projects / comments / tasks writes ─────────────────────
	await call("update_status viewer", "update_status", { slug: "todo", color: "#112233", workspace: 14 }, { token: MCP_VIEWER });
	await call("update_status member", "update_status", { slug: "todo", color: "#112233", workspace: 14 }, { token: MCP_MEMBER });
	await call("update_status owner", "update_status", { slug: "todo", color: "#112233", workspace: 14 });
	await call("update_status owner reset", "update_status", { slug: "todo", color: "", workspace: 14 });

	await call("create_project shared", "create_project", { name: "MCP Project", color: "teal", workspace: 14 });
	await call("create_project duplicate", "create_project", { name: "MCP Project", workspace: 14 });
	await call("create_project viewer", "create_project", { name: "No", workspace: 14 }, { token: MCP_VIEWER });
	await call("update_project by name", "update_project", { project: "mcp project", name: "MCP Renamed", workspace: 14 });
	await call("update_project inbox", "update_project", { project: "inbox", workspace: 14 });
	const created = await call("create_task shared full", "create_task", { title: "MCP Task", notes: "note\nline", status: "todo", due_date: "2026-12-31", due_time: "09:30", duration_minutes: 45, tags: ["a", "b"], recurrence_days: 7, recurrence_from: "due_date", assignee: "Member", project: "Chores", custom_fields: { Priority: "Critical", Size: "M", "Waiting on": 2 }, field_reasons: { "Waiting on": "because" }, workspace: 14 });
	const createdId = created.d?.json?.result?.structuredContent?.result ? JSON.parse(created.d.json.result.structuredContent.result).id : 0;
	await call("create_task viewer", "create_task", { title: "No", workspace: 14 }, { token: MCP_VIEWER });
	await call("create_task bad due date", "create_task", { title: "Bad", due_date: "not-a-date", workspace: 14 });
	await call("create_task bad field reason", "create_task", { title: "Bad", custom_fields: { "Waiting on": 2 }, workspace: 14 });
	await call("update_task fields", "update_task", { id: createdId, title: "MCP Updated", notes: "n2", status: "in_progress", due_date: "2027-01-02", due_time: "10:15", duration_minutes: 30, tags: ["c"], archived: false, recurrence_days: 3, recurrence_from: "completion", clear_assignee: true, project: "inbox", custom_fields: { Priority: "Low", Size: null }, field_reasons: { "Waiting on": "again" }, workspace: 14 });
	await call("update_task clear due date", "update_task", { id: createdId, clear_due_date: true, workspace: 14 });
	await call("update_task clear notes", "update_task", { id: createdId, clear_notes: true, clear_duration: true, clear_recurrence: true, workspace: 14 });
	await call("update_task archive", "update_task", { id: createdId, archived: true, workspace: 14 });
	await call("update_task unarchive", "update_task", { id: createdId, archived: false, workspace: 14 });
	await call("update_task viewer", "update_task", { id: createdId, title: "No", workspace: 14 }, { token: MCP_VIEWER });
	await call("move_task", "move_task", { id: createdId, new_status: "done", workspace: 14 });
	await call("move_task bad status", "move_task", { id: createdId, new_status: "nope", workspace: 14 });
	await call("update_task move back", "update_task", { id: createdId, status: "todo", workspace: 14 });
	await call("reorder_tasks", "reorder_tasks", { ids: [103, 100, createdId], workspace: 14 });
	await call("add_comment", "add_comment", { task_id: createdId, body: "hi 👋", workspace: 14 });
	await call("list_comments after", "list_comments", { task_id: createdId, workspace: 14 });
	await call("add_comment empty", "add_comment", { task_id: createdId, body: " ", workspace: 14 });
	const comments = await call("list_comments find id", "list_comments", { task_id: createdId, workspace: 14 });
	const commentId = comments.d?.json?.result?.structuredContent?.result ? (JSON.parse(comments.d.json.result.structuredContent.result)[0]?.id ?? 0) : 0;
	await call("delete_comment viewer", "delete_comment", { comment_id: commentId, workspace: 14 }, { token: MCP_VIEWER });
	await call("delete_comment", "delete_comment", { comment_id: commentId, workspace: 14 });
	await call("delete_comment again", "delete_comment", { comment_id: commentId, workspace: 14 });
	await call("list_activity created", "list_activity", { task_id: createdId, workspace: 14 });
	await call("move_to_workspace", "move_to_workspace", { ids: [createdId], to: "Personal", project: "Mine", workspace: 14 });
	await call("get_task moved", "get_task", { id: createdId });
	await call("delete_task moved", "delete_task", { id: createdId });
	await call("get_task deleted", "get_task", { id: createdId });
	await call("delete_project by name", "delete_project", { project: "MCP Renamed", workspace: 14 });
	await call("delete_project inbox", "delete_project", { project: "inbox", workspace: 14 });

	// claims and dependencies on seeded tasks
	await call("claim_task viewer", "claim_task", { id: 100, workspace: 14 }, { token: MCP_VIEWER });
	await call("claim_task owner", "claim_task", { id: 100, lease_seconds: 600, workspace: 14 });
	await call("claim_task conflict", "claim_task", { id: 100, workspace: 14 }, { token: MCP_MEMBER });
	await call("release_task agent conflict", "release_task", { id: 100, workspace: 14 }, { token: MCP_AGENT });
	await call("release_task owner", "release_task", { id: 100, workspace: 14 });
	await call("claim_next_task none", "claim_next_task", { workspace: 14 });
	await call("claim_next_task agent", "claim_next_task", { workspace: 14, act_as: "Owner Agent" });
	await call("update_task links", "update_task", { id: 101, add_blocked_by: [100], add_blocks: [105], workspace: 14 });
	await call("update_task links conflict", "update_task", { id: 105, add_blocks: [100], workspace: 14 });
	await call("update_task remove links", "update_task", { id: 101, remove_blocked_by: [100], remove_blocks: [105], workspace: 14 });
	await call("create_task with links", "create_task", { title: "Linked", blocked_by: [99999], blocks: [100], workspace: 14 });

	// ── roles, outside-workspace hiding, agents / act-as ─────────────────
	for (const [label, token] of [["outsider", MCP_OUTSIDER], ["viewer", MCP_VIEWER]]) {
		for (const [name, args] of [
			["list_tasks", { workspace: 14 }], ["list_projects", { workspace: 14 }],
			["list_statuses", { workspace: 14 }], ["list_fields", { workspace: 14 }],
			["list_assignees", { workspace: 14 }], ["get_task", { id: 100, workspace: 14 }],
			["list_comments", { task_id: 100, workspace: 14 }], ["list_activity", { task_id: 100, workspace: 14 }],
			["list_attachments", { task_id: 100, workspace: 14 }],
		]) await call(`${label} shared ${name}`, name, args, { token });
	}
	for (const [label, name, args] of [
		["create_task", "create_task", { title: "No", workspace: 14 }],
		["update_task", "update_task", { id: 100, title: "No", workspace: 14 }],
		["delete_task", "delete_task", { id: 100, workspace: 14 }],
		["move_task", "move_task", { id: 100, new_status: "done", workspace: 14 }],
		["add_comment", "add_comment", { task_id: 100, body: "No", workspace: 14 }],
		["delete_comment", "delete_comment", { comment_id: 300, workspace: 14 }],
		["create_project", "create_project", { name: "No", workspace: 14 }],
		["update_project", "update_project", { project: 30, name: "No", workspace: 14 }],
		["delete_project", "delete_project", { project: 30, workspace: 14 }],
		["reorder_tasks", "reorder_tasks", { ids: [100], workspace: 14 }],
		["claim_task", "claim_task", { id: 100, workspace: 14 }],
		["release_task", "release_task", { id: 100, workspace: 14 }],
		["claim_next_task", "claim_next_task", { workspace: 14 }],
		["update_status", "update_status", { slug: "todo", color: "#123456", workspace: 14 }],
		["add_attachment", "add_attachment", { task_id: 100, filename: "no.txt", content_base64: "aGk=", workspace: 14 }],
		["delete_attachment", "delete_attachment", { id: 999999, workspace: 14 }],
		["create_attachment_upload", "create_attachment_upload", { task_id: 100, filename: "no.txt", size: 2, workspace: 14 }],
		["move_to_workspace", "move_to_workspace", { ids: [100], to: 10, workspace: 14 }],
	]) {
		await call(`outsider shared ${label}`, name, args, { token: MCP_OUTSIDER });
		await call(`viewer shared ${label}`, name, args, { token: MCP_VIEWER });
	}
	// act_as: by name/id, non-owner role, wrong owner, agent token itself, agent cannot act as another/owner-only.
	await call("act_as list_tasks name", "list_tasks", { workspace: 14, act_as: "owner agent" });
	await call("act_as list_tasks id", "list_tasks", { workspace: 14, act_as: 5 });
	await call("act_as create_task and source", "create_task", { title: "Agent made", workspace: 14, act_as: "Owner Agent" });
	await call("act_as update_task", "update_task", { id: 100, title: "Plan the week", workspace: 14, act_as: 5 });
	await call("act_as add_comment", "add_comment", { task_id: 100, body: "agent note", workspace: 14, act_as: "Owner Agent" });
	await call("act_as unknown name", "list_tasks", { workspace: 14, act_as: "Nobody" });
	await call("act_as bad type", "list_tasks", { workspace: 14, act_as: [] });
	await call("act_as member no such agent", "list_tasks", { workspace: 14, act_as: 5 }, { token: MCP_MEMBER });
	await call("act_as agent cannot act as agent", "list_tasks", { workspace: 14, act_as: 5 }, { token: MCP_AGENT });
	await call("agent token workspace", "list_tasks", { workspace: 14 }, { token: MCP_AGENT });
	await call("agent token update_status", "update_status", { slug: "todo", color: "#112233", workspace: 14 }, { token: MCP_AGENT });
	// unicode/emoji through mutating tools and comments
	await call("unicode create project", "create_project", { name: "Café 🚀 Projékt", workspace: 14 });
	await call("unicode update project", "update_project", { project: "Café 🚀 Projékt", color: "plum", workspace: 14 });
	await call("unicode delete project", "delete_project", { project: "Café 🚀 Projékt", workspace: 14 });
	await call("unicode create task", "create_task", { title: "Écrire 🚀 résumé", notes: "ligne 1 🌟", tags: ["café", "🚀"], workspace: 14 });
	await call("unicode list task tags", "list_tasks", { tags: ["café", "🚀"], workspace: 14 });
	await call("unicode add comment", "add_comment", { task_id: 100, body: "déjà vu ✨", workspace: 14 });

	// ── attachments ──────────────────────────────────────────────────────
	const optUuid = { norm: (v) => normUuids(normCurTime(v)) };
	const start = await call("create_attachment_upload", "create_attachment_upload", { task_id: 100, filename: "hello.txt", size: 5, content_type: "text/plain", workspace: 14 }, { opts: optUuid });
	const upId = {
		django: start.d?.json?.result?.structuredContent?.result ? JSON.parse(start.d.json.result.structuredContent.result).upload_id : "",
		worker: start.w?.json?.result?.structuredContent?.result ? JSON.parse(start.w.json.result.structuredContent.result).upload_id : "",
	};
	if (!upId.django || !upId.worker) throw new Error("attachment upload start did not return ids");
	for (const side of ["django", "worker"]) {
		const key = side === "django" ? "d" : "w";
		const info = JSON.parse(start[key].json.result.structuredContent.result);
		const put = await fetch(info.upload_url, { method: "PUT", headers: { "content-type": "text/plain" }, body: "hello" });
		if (put.status !== 200) throw new Error(`fake upload PUT ${side} failed ${put.status}`);
	}
	await mcpReq(g, "attach", (side) => ({ token: MCP_OWNER, body: toolCallBody("attach", { task_id: 100, upload_id: upId[side], workspace: 14 }, 1) }), optUuid);
	await call("list_attachments after attach", "list_attachments", { task_id: 100, workspace: 14 });
	const listAtt = await call("list_attachments find", "list_attachments", { task_id: 100, workspace: 14 });
	const attId = listAtt.d?.json?.result?.structuredContent?.result ? (JSON.parse(listAtt.d.json.result.structuredContent.result).find((a) => a.filename === "hello.txt")?.id ?? 0) : 0;
	await call("get_attachment text", "get_attachment", { id: attId, workspace: 14 }, { opts: optUuid });
	await call("get_attachment unknown", "get_attachment", { id: 999999, workspace: 14 });
	await call("create_attachment_upload bad size", "create_attachment_upload", { task_id: 100, filename: "x.txt", size: -1, content_type: "text/plain", workspace: 14 });
	await call("add_attachment bad base64", "add_attachment", { task_id: 100, filename: "x.txt", content_base64: "not base64!", workspace: 14 });
	await call("add_attachment too big", "add_attachment", { task_id: 100, filename: "x.txt", content_base64: Buffer.alloc(1024 * 1024 + 1).toString("base64"), workspace: 14 });
	const added = await call("add_attachment inline", "add_attachment", { task_id: 100, filename: "inline.txt", content_base64: Buffer.from("inline body 👋").toString("base64"), content_type: "text/plain", workspace: 14 }, { opts: optUuid });
	const addedId = added.d?.json?.result?.structuredContent?.result ? JSON.parse(added.d.json.result.structuredContent.result).id : 0;
	await call("get_attachment inline text", "get_attachment", { id: addedId, workspace: 14 }, { opts: optUuid });
	await call("delete_attachment viewer", "delete_attachment", { id: addedId, workspace: 14 }, { token: MCP_VIEWER });
	await call("delete_attachment", "delete_attachment", { id: addedId, workspace: 14 });
	await call("delete_attachment again", "delete_attachment", { id: addedId, workspace: 14 });
	// an image attachment returns a link, not text
	const imgB64 = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), Buffer.from("png-bytes")]).toString("base64");
	const imgAdded = await call("add_attachment image", "add_attachment", { task_id: 100, filename: "pic.png", content_base64: imgB64, content_type: "image/png", workspace: 14 }, { opts: optUuid });
	const imgId = imgAdded.d?.json?.result?.structuredContent?.result ? JSON.parse(imgAdded.d.json.result.structuredContent.result).id : 0;
	await call("get_attachment image link", "get_attachment", { id: imgId, workspace: 14 }, { opts: optUuid });
	await call("delete_attachment image", "delete_attachment", { id: imgId, workspace: 14 });

	// ── tables after MCP mutations ───────────────────────────────────────
	await compareTables("mcp");

	// Concurrent claim race through the MCP endpoint on both sides: exactly one caller wins.
	{
		const race = await call("race task create", "create_task", { title: "Race claim", workspace: 14 });
		const raceId = race.d?.json?.result?.structuredContent?.result ? JSON.parse(race.d.json.result.structuredContent.result).id : 0;
		async function rawRpc(side, token, bodyObj) {
			const headers = { ...mcpHeaders(), authorization: `Bearer ${token}` };
			if (side === "django") {
				headers.host = "todo.crowder.cloud";
				headers["x-forwarded-proto"] = "https";
				const res = await rawHttp(`http://127.0.0.1:${api.djangoAsgiPort}`, { path: "/mcp" }, headers, JSON.stringify(bodyObj), "POST");
				let raw = Buffer.from(await res.arrayBuffer());
				return { status: res.status, json: JSON.parse(raw.toString("utf8")) };
			}
			const res = await fetch(`http://127.0.0.1:${api.workerPort}/mcp`, { method: "POST", headers, body: JSON.stringify(bodyObj) });
			let raw = Buffer.from(await res.arrayBuffer());
			for (let i = 0; i < 3 && raw.length > 2 && raw[0] === 0x1f && raw[1] === 0x8b; i++) { try { raw = gunzipSync(raw); } catch { break; } }
			return { status: res.status, json: JSON.parse(raw.toString("utf8")) };
		}
		for (const side of ["django", "worker"]) {
			const bodyA = toolCallBody("claim_task", { id: raceId, workspace: 14 }, 11);
			const bodyB = toolCallBody("claim_task", { id: raceId, workspace: 14 }, 12);
			const [a, b] = await Promise.all([rawRpc(side, MCP_OWNER, JSON.parse(bodyA)), rawRpc(side, MCP_MEMBER, JSON.parse(bodyB))]);
			const texts = [a, b].map((x) => x.json?.result?.content?.[0]?.text ?? "");
			const ok = texts.filter((x) => !x.startsWith("Error "));
			const conflict = texts.filter((x) => x.startsWith("Error 409: Claimed by "));
			if (a.status !== 200 || b.status !== 200 || ok.length !== 1 || conflict.length !== 1) {
				throw new Error(`concurrent claim race ${side} failed: ${JSON.stringify({ a: a.json, b: b.json }).slice(0, 800)}`);
			}
			const winner = JSON.parse(ok[0]);
			if (winner.id !== raceId || winner.claimed_by == null) throw new Error(`concurrent claim winner invalid on ${side}: ${ok[0].slice(0, 300)}`);
		}
	}

	// Worker-only checks for the old MCP hostname (same Worker serves old and new addresses).
	const mfHeader = { accept: "application/json, text/event-stream", "content-type": "application/json", "accept-encoding": "identity" };
	async function mfMcp(uri, token) {
		const r = await mf.dispatchFetch(uri, {
			method: "POST",
			headers: { ...mfHeader, authorization: `Bearer ${token}` },
			body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "list_workspaces", arguments: {} } }),
		});
		let raw = Buffer.from(await r.arrayBuffer());
		for (let i = 0; i < 3 && raw.length > 2 && raw[0] === 0x1f && raw[1] === 0x8b; i++) { try { raw = gunzipSync(raw); } catch { break; } }
		return { status: r.status, text: raw.toString("utf8"), headers: r.headers };
	}
	for (const [label, token] of [["old resource", seed.mcp_extra.owner_old], ["new resource", MCP_OWNER]]) {
		const r = await mfMcp("https://mcp.vtodo.crowdersoup.com/mcp", token);
		if (r.status !== 200 || !r.text.includes("Personal")) throw new Error(`old MCP host rejected ${label} token: ${r.status} ${r.text.slice(0, 200)}`);
		const rn = await mfMcp("https://todo.crowder.cloud/mcp", token);
		if (rn.status !== 200 || !rn.text.includes("Personal")) throw new Error(`new main host rejected ${label} token: ${rn.status} ${rn.text.slice(0, 200)}`);
	}
	{
		const meta = await mf.dispatchFetch("https://mcp.vtodo.crowdersoup.com/.well-known/oauth-protected-resource/mcp");
		const d = await meta.json();
		if (meta.status !== 200 || d.resource !== "https://mcp.vtodo.crowdersoup.com/mcp" || JSON.stringify(d.authorization_servers) !== JSON.stringify(["https://vtodo.crowdersoup.com/o"])) throw new Error(`old MCP metadata mismatch: ${meta.status} ${JSON.stringify(d)}`);
		const up = await mf.dispatchFetch("https://mcp.vtodo.crowdersoup.com/up");
		if (up.status !== 200 || (await up.text()) !== "OK") throw new Error("old MCP health failed");
		const oldMain = await mf.dispatchFetch("https://vtodo.crowdersoup.com/mcp", { method: "POST", headers: mfHeader, body: rpcBody("tools/list") });
		if (oldMain.status !== 404) throw new Error(`old main host /mcp expected 404, got ${oldMain.status}`);
	}
}


async function runMcpBugs() {
	const kb = group("mcp known bugs");
	allow("mcp known bugs", "update_status owner bad color", "status PATCH validates colour as empty or #RRGGBB (400) instead of storing arbitrary strings", "port/BUGS.md #3");
	allow("mcp known bugs", "create_task bad status", "invalid status on create is rejected 400; Django creates an orphaned task", "port/BUGS.md #2");
	const owner = { token: MCP_OWNER };
	const kbCall = (label, name, args = {}, extra = {}) => mcpReq(kb, label, { ...owner, ...extra, body: toolCallBody(name, args, 1) }, extra.opts ?? {});
	await kbCall("update_status owner bad color", "update_status", { slug: "todo", color: "red", workspace: 14 });
	const badCreated = await kbCall("create_task bad status", "create_task", { title: "Bad", status: "nope", workspace: 14 });
	if (!String(badCreated.w?.json?.result?.content?.[0]?.text ?? "").startsWith("Error 400:")) throw new Error("Worker did not reject invalid status via MCP");
}

async function main() {
	waitMemory();
	const pgPort = await freePort();
	const djangoPort = await freePort();
	const asgiPort = await freePort();
	const workerPort = await freePort();
	api.djangoPort = djangoPort;
	api.djangoAsgiPort = asgiPort;
	api.workerPort = workerPort;
	const only = (process.env.ONLY ?? "").split(",").filter(Boolean);
	const want = (name) => only.length === 0 || only.includes(name);
	await startFakeVUpload();
	log(`fake vUpload on ${vup.port}`);
	log(`starting throwaway Postgres ${pgName} on ${pgPort}`);
	await startPostgres(pgPort);
	const env = {
		...process.env,
		...baseEnv,
		DATABASE_URL: `postgres://postgres:compare@127.0.0.1:${pgPort}/vtodo`,
		VUPLOAD_URL: `http://127.0.0.1:${vup.port}`,
		VUPLOAD_APP_KEY: "dev-vupload-key",
	};
	api.env = env;
	log("migrating and seeding");
	mustRun(py, ["manage.py", "migrate", "--noinput"], { cwd: repo, env, encoding: "utf8" });
	const seedPath = path.join(work, "seed.json");
	mustRun(py, [path.join(dev, "seed_compare.py"), "--out", seedPath], { cwd: repo, env, encoding: "utf8" });
	Object.assign(seed, JSON.parse(fs.readFileSync(seedPath, "utf8")));
	seed.done = true;
	log("exporting from Django");
	const dump = path.join(work, "dump");
	mustRun(py, [path.join(root, "move", "export.py"), "--out", dump], { cwd: repo, env, encoding: "utf8" });

	buildPort();
	log(`starting Django :${djangoPort} and Worker :${workerPort}`);
	await Promise.all([startDjango(djangoPort, env), startWorker(workerPort)]);
	log("loading export into the Worker with move/load.py --verify");
	mustRun(py, [
		path.join(root, "move", "load.py"), "--url", `http://127.0.0.1:${workerPort}`,
		"--dump", dump, "--token", "test-loader-secret", "--run", `compare-${process.pid}`,
		"--batch", "20", "--verify",
	], { cwd: repo, env, encoding: "utf8" });

	// Open the loaded app (closed until explicit open).
	{
		const res = await fetch(`http://127.0.0.1:${workerPort}/_load/open`, {
			method: "POST",
			headers: { "x-loader-token": "test-loader-secret", "content-type": "application/json" },
			body: "{}",
		});
		if (!res.ok) throw new Error(`opening Worker after load failed: ${res.status} ${await res.text()}`);
	}
	// The Worker stores its own session rows keyed by sha256(token). Django's
	// Postgres session_key is varchar(40), so these extra rows exist only in the
	// Worker's SQLite object (added through the protected test migration route).
	const sessionSql = Object.entries(seed.users).map(([name, u], i) => {
		const key = crypto.createHash("sha256").update(u.session.port).digest("hex");
		const data = JSON.stringify({ user_id: u.id }).replace(/'/g, "''");
		return `INSERT OR REPLACE INTO django_session (session_key, session_data, expire_date) VALUES ('${key}', '${data}', '2030-01-01T00:00:00.000000Z')`;
	});
	{
		const res = await fetch(`http://127.0.0.1:${workerPort}/_load/test/migration`, {
			method: "POST",
			headers: { "x-loader-token": "test-loader-secret", "content-type": "application/json" },
			body: JSON.stringify({ migrations: JSON.stringify([{ version: 100001, name: "compare_sessions", statements: sessionSql }]) }),
		});
		if (!res.ok) throw new Error(`adding Worker session rows failed: ${res.status} ${await res.text()}`);
	}

	if (want("reading")) await runReading();
	if (want("filters")) await runFilters();
	if (want("reorder")) await runReorder();
	if (want("export")) await runExport();
	if (want("import")) await runImport();
	if (want("comments")) await runComments();
	if (want("attachments")) await runAttachments();
	if (want("catalogs")) await runCatalogs();
	if (want("rootdocs")) await runRootDocs();
	if (want("create")) await runCreate();
	if (want("update")) await runUpdate();
	if (want("delete")) await runDelete();
	if (want("move")) await runMove();
	if (want("claims")) await runClaims();
	if (want("deps")) await runDeps();
	if (want("movews")) await runMoveWs();
	if (want("activity")) await runActivity();
	if (want("mcp")) await runMcp();
	if (want("fieldhistory")) await runFieldHistory();
	if (want("recurfields")) await runRecurrenceFields();
	if (want("fold")) await runFold();
	if (want("oauthmeta")) await runOAuthMeta();
	if (want("oauthdcr")) await runOAuthDcr();
	if (want("oauthauth")) await runOAuthAuthorize();
	if (want("oauthtoken")) await runOAuthToken();
	if (want("oauthintrospect")) await runOAuthIntrospect();
	if (want("oauthrevoke")) await runOAuthRevoke();
	if (want("oauthdevice")) await runOAuthDevice();
	if (want("publicclient")) await runPublicClient();
	if (want("googletoken")) await runGoogleToken();
	if (want("accounts")) await runAccounts();
	if (want("knownbugs")) await runKnownBugs();
	if (want("mcp")) await runMcpBugs();
}

let failed = false;
try {
	await main();
} catch (e) {
	failed = true;
	console.error(e.stack ?? e);
} finally {
	await cleanup();
}

if (refused.length) {
	console.error(`the Worker tried to leave this laptop: ${refused.slice(0, 5).join(" ")}`);
	failed = true;
}
let totalCases = 0, totalDiffs = 0, totalAllowed = 0;
for (const g of groups) {
	totalCases += g.cases;
	totalDiffs += g.diffs;
	totalAllowed += g.allowedDiffs;
	log(`GROUP ${g.name}: ${g.cases} comparisons, ${g.diffs} differences (${g.allowedDiffs} allowed)`);
}
for (const a of allowed) {
	if (a.used === 0) {
		log(`ALLOWED ENTRY UNUSED: [${a.group}] ${a.label} (${a.reasonRef})`);
		failed = true;
	}
}
log(`NOT BUILT YET (not compared):`);
for (const x of notBuilt) log(`  - ${x}`);
log(`TOTAL: ${totalCases} comparisons, ${totalDiffs} differences, ${totalAllowed} allowed`);
if (failed || totalDiffs > 0) process.exit(1);
