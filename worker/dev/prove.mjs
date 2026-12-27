// Proves T00/T01/T02 locally: builds the Worker, makes a synthetic Django DB with every table
// filled, exports it from Django, loads it into the one Durable Object in repeatable steps with
// a real halfway stop/restart/resume, verifies row by row, checks receipt retries/expiry and
// sequence ids above old max ids, and compares T02 primitives with Python-generated cases.
// Starts at most one Miniflare at a time and disposes it in finally. No network, no production.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { start } from "./local.mjs";

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const vtodo = path.resolve(root, "..");
const py = path.join(vtodo, ".venv", "bin", "python");
const work = fs.mkdtempSync(path.join(os.tmpdir(), "vtodo-proof-"));
let checks = 0;
let caseChecks = 0;
let differences = [];
let failed = false;
function ok(cond, msg) {
	checks++;
	if (!cond) { failed = true; console.error("FAIL", msg); throw new Error(msg); }
}
function section(name, fn) { return fn().then(() => console.log("PASS", name)); }

function build() {
	const r = spawnSync("npx", ["artery", "build", "--debug"], { cwd: root, encoding: "utf8", env: { ...process.env, ARTERY_WASM_OPT: "0", PATH: `${process.env.HOME}/.blood/bin:${process.env.PATH}` } });
	if (r.status !== 0) throw new Error(`artery build failed:\n${r.stdout}\n${r.stderr}`);
}
function pyRun(script, args, env) {
	const r = spawnSync(py, [path.join(root, script), ...args], { cwd: vtodo, encoding: "utf8", env: { ...process.env, PYTHONPATH: vtodo, ...env } });
	if (r.status !== 0) throw new Error(`${script} failed:\n${r.stdout}\n${r.stderr}`);
	return r.stdout.trim();
}

const env = {
	DATABASE_URL: `sqlite:///${path.join(work, "source.sqlite3")}`,
	SECRET_KEY: "ci-only-test-key-not-production",
	INTEGRATIONS_ENCRYPTION_KEY: "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=",
};

async function runT01() {
	const source = path.join(work, "source.sqlite3");
	const dump = path.join(work, "dump");
	pyRun("move/make_fixture.py", ["--db", source], env);
	pyRun("move/export.py", ["--out", dump], env);
	const manifest = JSON.parse(fs.readFileSync(path.join(dump, "manifest.json"), "utf8"));
	ok(manifest.tables.length === 45, "45 tables in manifest");
	ok(manifest.tables.filter((t) => t.count > 0).length === 43, "all 43 source tables nonempty");
	ok(manifest.total_rows > 300, "fixture has many rows");
	const lines = new Map();
	for (const t of manifest.tables) {
		const f = path.join(dump, "tables", `${t.name}.jsonl`);
		const text = fs.existsSync(f) ? fs.readFileSync(f, "utf8") : "";
		lines.set(t.name, text ? text.split("\n").filter((x) => x.length > 0) : []);
	}
	const tables = new Map(manifest.tables.map((t) => [t.name, t]));
	const flat = [];
	const order = manifest.order.flat().filter((t) => tables.get(t)?.count > 0);
	const batchSize = 4;
	for (const t of order) {
		const arr = lines.get(t);
		for (let i = 0; i < arr.length; i += batchSize) {
			flat.push({ table: t, cursor: i, rows: `[${arr.slice(i, i + batchSize).join(",")}]` });
		}
	}
	const persist = path.join(work, "object");
	const runId = "proof-run-1";

	let ctx = await start({ persist });
	try {
		ok((await ctx.call("GET", "up")).text === "OK", "/up");
		const schema = (await ctx.call("GET", "_load/schema")).json;
		ok(schema.tables === 45 && schema.indexed === 84 && schema.triggers === 0, `schema counts ${JSON.stringify(schema)}`);
		ok(schema.error === "", `init no error: ${schema.error}`);
		const begin = (await ctx.call("POST", "_load/begin", { run: runId, manifest_hash: manifest.sha256 })).json;
		ok(begin.ok === true, "load begin");
		// cursor mismatch refused
		const wrong = (await ctx.call("POST", "_load/step", { run: runId, table: order[0], cursor: 5, rows: `[${lines.get(order[0])[0] ?? "null"}]` })).json;
		ok(wrong.ok === false, "cursor mismatch refused");
		// load first 10 steps then stop halfway
		const first = flat.slice(0, 10);
		for (const s of first) {
			const out = (await ctx.call("POST", "_load/step", { run: runId, ...s })).json;
			ok(out.ok === true && out.replayed === false, `step ${s.table}@${s.cursor} ${JSON.stringify(out)}`);
		}
		// replay the same step idempotently
		const lastStep = first[first.length - 1];
		const replay = (await ctx.call("POST", "_load/step", { run: runId, ...lastStep })).json;
		ok(replay.ok === true && replay.replayed === true && replay.inserted === 0, "same step replay no insert");
		// same cursor different payload refused
		const changed = (await ctx.call("POST", "_load/step", { run: runId, ...lastStep, rows: lastStep.rows.replace(/^\[/, "[[1],") })).json;
		ok(changed.ok === false, "same step different payload refused");
		// stop halfway: dispose the Miniflare up to reload the persisted object on next start
	} finally { await ctx.mf.dispose(); }

	ctx = await start({ persist });
	try {
		const st = JSON.parse((await ctx.call("GET", `_load/status?run=${runId}`)).text);
		ok(st.matches === true && st.finished === false, "status after restart shows half-loaded run");
		// replay pre-restart step after restart still idempotent
		const lastStep = flat[9];
		const replay = (await ctx.call("POST", "_load/step", { run: runId, ...lastStep })).json;
		ok(replay.ok === true && replay.replayed === true && replay.inserted === 0, "pre-restart step replay after restart");
		// resume all remaining steps
		for (const s of flat.slice(10)) {
			const res = await ctx.call("POST", "_load/step", { run: runId, ...s });
			const out = res.json;
			if (!out || out.ok !== true || out.replayed !== false) {
				console.error("FAILED STEP", s.table, s.cursor, s.rows.slice(0, 200), res.status, res.text.slice(0, 300));
				throw new Error("step failed");
			}
		}
		const expected = Object.fromEntries(manifest.tables.map((t) => [t.name, t.count]));
		const fin = (await ctx.call("POST", "_load/finish", { run: runId, expected: JSON.stringify(expected) })).json;
		ok(fin.ok === true && fin.tables === 45 && fin.rows === manifest.total_rows && fin.sequences === 42, `finish ${JSON.stringify(fin)}`);
		// verify every table row by row
		for (const t of manifest.tables) {
			const out = (await ctx.call("POST", "_load/verify", { table: t.name, pk: t.pk, expected: JSON.stringify(t.rows) })).json;
			ok(out.ok === true && out.expected === t.count && out.actual === t.count, `verify ${t.name}: ${JSON.stringify(out)}`);
		}
		// ids after loading go above old max (big id with gaps)
		const oldMax = 9007199254740995;
		const next = (await ctx.call("POST", "_load/test/next", { email: "after-load@example.com", joined_at: "2026-01-01T00:00:00.000000Z", request_id: "req-next-1" })).json;
		ok(next.ok === true && BigInt(next.id) === 9007199254740996n && BigInt(next.id) > 9007199254740995n, `next id ${JSON.stringify(next)} > 9007199254740995`);
		const nextReplay = (await ctx.call("POST", "_load/test/next", { email: "ignored@example.com", joined_at: "2026-01-01T00:00:00.000000Z", request_id: "req-next-1" })).json;
		ok(nextReplay.ok === true && nextReplay.id === next.id && nextReplay.error === "replayed", `receipt replay ${JSON.stringify(nextReplay)}`);
		const extraVerify = (await ctx.call("POST", "_load/verify", { table: "waitlist_waitlistentry", pk: "id", expected: JSON.stringify(tables.get("waitlist_waitlistentry").rows) })).json;
		ok(extraVerify.ok === false && extraVerify.extra.length === 1 && extraVerify.extra[0] === "9007199254740996", `one new row only ${JSON.stringify(extraVerify)}`);
		// Worker request id generator: 32 hex, distinct.
		const idA = (await ctx.call("GET", "_load/test/new-id")).json.answer;
		const idB = (await ctx.call("GET", "_load/test/new-id")).json.answer;
		ok(/^[0-9a-f]{32}$/.test(idA) && /^[0-9a-f]{32}$/.test(idB) && idA !== idB, "request id generator");
		// generic receipt: simulate a failure AFTER commit (503) then retry with same id.
		const dropped = await ctx.call("POST", "_load/test/receipt", { id: "req-old", email: "receipt@example.com", joined_at: "2026-01-01T00:00:00.000000Z", now: "2020-01-01T00:00:00.000000Z", drop: true });
		ok(dropped.status === 503, "simulated lost response after commit");
		const r1 = (await ctx.call("POST", "_load/test/receipt", { id: "req-old", email: "receipt@example.com", joined_at: "2026-01-01T00:00:00.000000Z", now: "2020-01-01T00:00:00.000000Z" })).json;
		ok(r1.ok === true && r1.replayed === true && r1.answer === "row:9007199254740997", `receipt retry after lost response ${JSON.stringify(r1)}`);
		const r2 = (await ctx.call("POST", "_load/test/receipt", { id: "req-old", email: "other@example.com", joined_at: "2026-01-01T00:00:00.000000Z", now: "2020-01-01T00:00:00.000000Z" })).json;
		ok(r2.ok === true && r2.replayed === true && r2.answer === r1.answer && r2.loaded === 0, `receipt retry ${JSON.stringify(r2)}`);
		const rowsAfterReceipt = (await ctx.call("POST", "_load/verify", { table: "waitlist_waitlistentry", pk: "id", expected: JSON.stringify(tables.get("waitlist_waitlistentry").rows) })).json;
		ok(rowsAfterReceipt.extra.length === 2 && rowsAfterReceipt.extra[1] === "9007199254740997", `receipt applied once ${JSON.stringify(rowsAfterReceipt)}`);
		const clean = (await ctx.call("POST", "_load/test/cleanup", { cutoff: "2021-01-01T00:00:00.000000Z" })).json;
		ok(clean.ok === true && clean.id === 1, `cleanup old receipt ${JSON.stringify(clean)}`);
		// corruption checks: changed, missing and extra row
		const ch = (await ctx.call("POST", "_load/test/change", { id: "7", email: "changed@example.com" })).json;
		ok(ch.ok === true && ch.loaded === 1, `change row ${JSON.stringify(ch)}`);
		const del = (await ctx.call("POST", "_load/test/delete", { id: "9007199254740995" })).json;
		ok(del.ok === true && del.loaded === 1, `delete row ${JSON.stringify(del)}`);
		const ver = (await ctx.call("POST", "_load/verify", { table: "waitlist_waitlistentry", pk: "id", expected: JSON.stringify(tables.get("waitlist_waitlistentry").rows) })).json;
		ok(ver.ok === false, "verification notices corruption");
		ok(JSON.stringify(ver.changed) === JSON.stringify(["7"]), `changed noticed: ${JSON.stringify(ver.changed)}`);
		ok(JSON.stringify(ver.missing) === JSON.stringify(["9007199254740995"]), `missing noticed: ${JSON.stringify(ver.missing)}`);
		ok(JSON.stringify(ver.extra) === JSON.stringify(["9007199254740996", "9007199254740997"]), `extra noticed: ${JSON.stringify(ver.extra)}`);
		// another table still verifies clean
		const cleanTable = (await ctx.call("POST", "_load/verify", { table: "users_user", pk: "id", expected: JSON.stringify(tables.get("users_user").rows) })).json;
		ok(cleanTable.ok === true, "unmodified table verifies clean");
	} finally { await ctx.mf.dispose(); }

	// loader disabled by default and wrong token refused
	let c2 = await start({ loader: "" });
	try {
		ok((await c2.call("GET", "_load/schema")).status === 404, "loader disabled without token");
	} finally { await c2.mf.dispose(); }
	c2 = await start({ loader: "right" });
	try {
		const res = await c2.call("GET", "_load/schema", undefined, { "x-loader-token": "wrong" });
		ok(res.status === 403, "wrong loader token 403");
	} finally { await c2.mf.dispose(); }
	console.log(`PASS T01 load/verify proof (${checks} checks)`);
}

async function runT02() {
	const casesPath = path.join(work, "t02_cases.json");
	pyRun("move/t02_cases.py", ["--out", casesPath], env);
	const all = JSON.parse(fs.readFileSync(casesPath, "utf8"));
	const routes = {
		time_wall: ["/t02/time/wall", 250],
		time_epoch: ["/t02/time/epoch", 250],
		time_offset: ["/t02/time/offset", 250],
		time_valid: ["/t02/time/valid", 100],
		fernet_encrypt: ["/t02/fernet/encrypt", 100],
		fernet_decrypt: ["/t02/fernet/decrypt", 100],
		pbkdf2_256: ["/t02/pbkdf2/sha256", 100],
		pbkdf2_512: ["/t02/pbkdf2/sha512", 100],
		django_hash: ["/t02/django/hash", 100],
		django_verify: ["/t02/django/verify", 100],
		sign: ["/t02/sign", 200],
		sign_dumps: ["/t02/sign/dumps", 200],
		sign_unsign: ["/t02/sign/unsign", 200],
		sign_loads: ["/t02/sign/loads", 200],
		json_canonical: ["/t02/json/canonical", 250],
		json_django: ["/t02/json/django", 250],
		json_valid: ["/t02/json/valid", 100],
	};
	let ctx = await start();
	try {
		for (const [section, [route, batch]] of Object.entries(routes)) {
			const { cases, expected } = all[section];
			let diffs = 0;
			for (let i = 0; i < cases.length; i += batch) {
				const part = cases.slice(i, i + batch);
				const want = expected.slice(i, i + batch);
				const res = await ctx.call("POST", route, { cases: JSON.stringify(part) });
				ok(res.status === 200 && res.json && Array.isArray(res.json.results), `${route} answered ${res.status}: ${res.text.slice(0, 200)}`);
				const got = res.json.results;
				ok(got.length === part.length, `${route} result count ${got.length} != ${part.length}`);
				for (let j = 0; j < part.length; j++) {
					caseChecks++;
					if (got[j] !== want[j]) {
						diffs++;
						if (differences.length < 25) differences.push({ section, index: i + j, input: part[j], got: got[j]?.slice(0, 300), want: want[j]?.slice(0, 300) });
					}
				}
			}
			console.log(diffs === 0 ? "PASS" : "DIFF", `T02 ${section}: ${cases.length} cases, ${diffs} difference(s)`);
		}
	} finally { await ctx.mf.dispose(); }
	if (differences.length) {
		console.log("first differences:", JSON.stringify(differences.slice(0, 15), null, 1));
	}
}

async function main() {
	try {
		build();
		await runT01();
		await runT02();
		if (differences.length > 0) { failed = true; process.exitCode = 1; }
	} finally {
		fs.rmSync(work, { recursive: true, force: true });
	}
	console.log(`\n${checks} structural checks, ${caseChecks} generated T02 cases compared, ${differences.length} differences shown/recorded`);
}
await main();
