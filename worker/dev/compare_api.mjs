// Compares today's Django vTodo (throwaway Postgres) with the Blood port (Miniflare)
// by sending the same HTTP requests to both and comparing status, content type, JSON
// and (for reads after writes) the stored rows. Local only: made-up data, no production.
import crypto from "node:crypto";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { spawn, spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { gunzipSync } from "node:zlib";
import { Miniflare } from "miniflare";
import { manifest, root, start as startLocal } from "./local.mjs";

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
	ALLOWED_HOSTS: "localhost,127.0.0.1,testserver",
	VTODO_API_URL: "https://todo.crowder.cloud",
	VTODO_MCP_PUBLIC_URL: "https://todo.crowder.cloud/mcp",
	CSRF_TRUSTED_ORIGINS: "https://todo.crowder.cloud,https://vtodo.crowdersoup.com",
};

let containerStarted = false;
let djangoChild = null;
let mf = null;
let cleanupDone = false;

async function cleanup() {
	if (cleanupDone) return;
	cleanupDone = true;
	try { if (djangoChild) { djangoChild.kill("SIGTERM"); await new Promise((r) => { djangoChild.once("exit", r); setTimeout(r, 2000); }); } } catch {}
	try { if (mf) await mf.dispose(); } catch {}
	try { if (containerStarted) { run("docker", ["rm", "-f", pgName]); containerStarted = false; } } catch {}
	try { fs.rmSync(work, { recursive: true, force: true }); } catch {}
}

for (const sig of ["SIGINT", "SIGTERM"]) {
	process.on(sig, async () => { await cleanup(); process.exit(130); });
}
process.on("exit", () => {
	try { if (djangoChild) djangoChild.kill("SIGKILL"); } catch {}
	try { if (containerStarted) run("docker", ["rm", "-f", pgName]); } catch {}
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
	child.stderr.on("data", (d) => { err = (err + d.toString()).slice(-6000); });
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

async function startWorker(port) {
	mf = new Miniflare({
		port,
		host: "127.0.0.1",
		workers: [{
			config: {
				name: "vtodo-blood",
				compatibilityDate: "2026-12-22",
				manifest: manifest(),
				env: {
					LOADER_TOKEN: { type: "text", value: "test-loader-secret" },
					LOADER_TESTING: { type: "text", value: "1" },
					SECRET_KEY: { type: "text", value: baseEnv.SECRET_KEY },
					ANDROID_APP_LINK_FINGERPRINTS: { type: "text", value: "" },
					VTODO_PUBLIC_URL: { type: "text", value: "https://todo.crowder.cloud" },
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

// ── Request/compare plumbing ────────────────────────────────────────────────
const testStart = Date.now() / 1000;
const ISO_RE = /\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.(\d+))?(Z|[+-]\d\d:\d\d)/g;

function nowIso() {
	const d = new Date();
	const p = (n, w = 2) => String(n).padStart(w, "0");
	return `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())}T${p(d.getUTCHours())}:${p(d.getUTCMinutes())}:${p(d.getUTCSeconds())}.${p(d.getUTCMilliseconds(), 3)}000Z`;
}

function normCurTime(v) {
	if (typeof v === "string") {
		return v.replace(ISO_RE, (m, frac, suffix) => {
			const t = Date.parse(m);
			if (!Number.isFinite(t)) return m;
			const sec = t / 1000;
			if (sec >= testStart - 300 && sec <= testStart + 7200) {
				return `<now${frac ? "." + frac.length : ""}>${suffix}`;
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

function collectDiffs(a, b, p, out) {
	if (out.length >= 30) return;
	if (a === b) return;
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
	for (const k of ka) {
		if (Object.prototype.hasOwnProperty.call(b, k)) collectDiffs(a[k], b[k], p ? `${p}.${k}` : k, out);
	}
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
		headers["x-vtodo-now"] = String(Math.floor(Date.now() / 1000));
		headers["x-vtodo-now-iso"] = nowIso();
	}
	if (spec.body !== undefined) {
		if (spec.form !== undefined) {
			headers["content-type"] = "application/x-www-form-urlencoded";
			opts.body = new URLSearchParams(spec.form).toString();
		} else if (typeof spec.body === "string") {
			opts.body = spec.body;
		} else {
			if (!headers["content-type"]) headers["content-type"] = "application/json";
			opts.body = JSON.stringify(spec.body);
		}
	}
	const res = await fetch(base + spec.path, opts);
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
function group(name) {
	const g = { name, cases: 0, diffs: 0, details: [] };
	groups.push(g);
	return g;
}

async function compare(g, label, spec, opts = {}) {
	const dBase = `http://127.0.0.1:${api.djangoPort}`;
	const wBase = `http://127.0.0.1:${api.workerPort}`;
	const [d, w] = await Promise.all([send(dBase, spec, "django"), send(wBase, spec, "worker")]);
	g.cases++;
	const diffs = [];
	if (d.status !== w.status) diffs.push({ path: "status", django: d.status, worker: w.status });
	if ((opts.checkContentType ?? true) && d.contentType !== w.contentType) diffs.push({ path: "content-type", django: d.contentType, worker: w.contentType });
	for (const h of ["location", "allow", "www-authenticate", "cache-control", "pragma", "retry-after"]) {
		const key = { location: "location", allow: "allow", "www-authenticate": "wwwAuth", "cache-control": "cacheControl", pragma: "pragma", "retry-after": "retryAfter" }[h];
		const dv = normCurTime(d[key]), wv = normCurTime(w[key]);
		if (dv !== wv) diffs.push({ path: h, django: dv, worker: wv });
	}
	const dj = normCurTime(d.json), wj = normCurTime(w.json);
	if (dj !== null || wj !== null) {
		collectDiffs(dj, wj, "json", diffs);
		if ((dj === null) !== (wj === null)) diffs.push({ path: "body-preview", django: d.text.slice(0, 300), worker: w.text.slice(0, 300) });
	} else {
		const dt = normCurTime(d.text), wt = normCurTime(w.text);
		if (dt !== wt) diffs.push({ path: "text", django: dt.slice(0, 500), worker: wt.slice(0, 500) });
	}
	if (diffs.length) {
		g.diffs++;
		g.details.push({ label, spec: { method: spec.method ?? "GET", path: spec.path }, diffs });
		if (g.diffs <= 20) {
			log(`DIFF [${g.name}] ${label} ${spec.method ?? "GET"} ${spec.path}`);
			for (const x of diffs.slice(0, 10)) log(`  ${x.path}: django=${JSON.stringify(x.django)} worker=${JSON.stringify(x.worker)}`);
		}
	}
	return { d, w };
}

function makeAuth(user, kind = "api") {
	const u = seed.users[user];
	if (kind === "none") return undefined;
	if (kind === "session") return { kind: "session", django: u.session.django, port: u.session.port };
	if (kind === "token" || kind === "api") return { kind: "token", value: u.api };
	if (kind === "device") return { kind: "token", value: u.device };
	if (kind === "oauth") return { kind: "bearer", value: u.oauth };
	if (kind === "oauth_expired") return { kind: "bearer", value: u.oauth_expired };
	throw new Error(`unknown auth kind ${kind}`);
}

async function main() {
	waitMemory();
	const pgPort = await freePort();
	const djangoPort = await freePort();
	const workerPort = await freePort();
	api.djangoPort = djangoPort;
	api.workerPort = workerPort;
	log(`starting throwaway Postgres ${pgName} on ${pgPort}`);
	await startPostgres(pgPort);
	const env = {
		...process.env,
		...baseEnv,
		DATABASE_URL: `postgres://postgres:compare@127.0.0.1:${pgPort}/vtodo`,
	};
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

	// Step 1: read tasks as the owner.
	const g1 = group("reading tasks");
	const ownerApi = makeAuth("owner", "api");
	const shared = { "x-workspace-id": "14" };
	await compare(g1, "owner list tasks", { path: "/api/v1/tasks/", auth: ownerApi });
	await compare(g1, "owner list shared tasks", { path: "/api/v1/tasks/", auth: ownerApi, headers: shared });
	await compare(g1, "owner task 100", { path: "/api/v1/tasks/100/", auth: ownerApi, headers: shared });
	await compare(g1, "owner task 108", { path: "/api/v1/tasks/108/", auth: ownerApi });
	await compare(g1, "owner task 100 without workspace header", { path: "/api/v1/tasks/100/", auth: ownerApi });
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

let totalCases = 0, totalDiffs = 0;
for (const g of groups) {
	totalCases += g.cases;
	totalDiffs += g.diffs;
	log(`GROUP ${g.name}: ${g.cases} comparisons, ${g.diffs} differences`);
}
log(`TOTAL: ${totalCases} comparisons, ${totalDiffs} differences`);
if (failed || totalDiffs > 0) process.exit(1);
