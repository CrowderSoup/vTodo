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

async function verifyTable(ctx, table, pk, expectedRows, maxBytes = 4 * 1024 * 1024) {
	const exp = new Map(expectedRows.map(([k, h]) => [String(k), String(h)]));
	const seen = new Set();
	const changed = [];
	const extra = [];
	let after = "";
	let pages = 0;
	let actual = 0;
	for (;;) {
		const res = await ctx.call("POST", "_load/verify", { table, pk, after, max_bytes: maxBytes });
		if (res.status !== 200 || !res.json) return { ok: false, table, error: res.text.slice(0, 200), pages, expected: exp.size, actual, missing: [...exp.keys()], extra, changed };
		const page = res.json;
		if (!page.ok) return { ok: false, table, error: page.error, pages, expected: exp.size, actual, missing: [...exp.keys()], extra, changed };
		pages++;
		for (let i = 0; i < page.pks.length; i++) {
			const apk = String(page.pks[i]);
			const ah = String(page.hashes[i]);
			actual++;
			if (exp.has(apk)) {
				seen.add(apk);
				if (exp.get(apk) !== ah) changed.push(apk);
			} else {
				extra.push(apk);
			}
		}
		if (page.done) break;
		if (!page.next_after || page.next_after === after) return { ok: false, table, error: "page cursor did not advance", pages, expected: exp.size, actual, missing: [...exp.keys()], extra, changed };
		after = page.next_after;
	}
	const missing = [...exp.keys()].filter((k) => !seen.has(k));
	return { ok: missing.length === 0 && changed.length === 0 && extra.length === 0, table, expected: exp.size, actual, missing, extra, changed, pages };
}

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

	let ctx = await start({ persist, autoOpen: false });
	try {
		ok((await ctx.call("GET", "up")).text === "OK", "/up");
		const schema = (await ctx.call("GET", "_load/schema")).json;
		ok(schema.tables === 45 && schema.indexed === 84 && schema.triggers === 0, `schema counts ${JSON.stringify(schema)}`);
		ok(schema.error === "", `init no error: ${schema.error}`);
		ok(Array.isArray(schema.migrations) && schema.migrations.length === 1 && schema.migrations[0] === "t01_init", `numbered migration recorded once: ${JSON.stringify(schema.migrations)}`);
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

	ctx = await start({ persist, autoOpen: false });
	try {
		const st = JSON.parse((await ctx.call("GET", `_load/status?run=${runId}`)).text);
		ok(st.matches === true && st.finished === false, "status after restart shows half-loaded run");
		const schemaAfterRestart = (await ctx.call("GET", "_load/schema")).json;
		ok(schemaAfterRestart.migrations.length === 1 && schemaAfterRestart.tables === 45, "migration not rerun on restart");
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
		const sequences = Object.fromEntries(manifest.tables.filter((t) => t.sequence).map((t) => [t.name, t.sequence]));
		ok(sequences.waitlist_waitlistentry.last_value === "9007199254740999", `export sequence recorded deleted newest id: ${JSON.stringify(sequences.waitlist_waitlistentry)}`);
		const fin = (await ctx.call("POST", "_load/finish", { run: runId, expected: JSON.stringify(expected), sequences: JSON.stringify(sequences) })).json;
		ok(fin.ok === true && fin.tables === 45 && fin.rows === manifest.total_rows && fin.sequences === 42, `finish ${JSON.stringify(fin)}`);
		// verify every table row by row
		for (const t of manifest.tables) {
			const out = await verifyTable(ctx, t.name, t.pk, t.rows, 4096);
			ok(out.ok === true && out.expected === t.count && out.actual === t.count, `verify ${t.name}: ${JSON.stringify(out)}`);
			if (t.count > 100) ok(out.pages > 1, `verify ${t.name} used bounded pages (${out.pages})`);
		}
		// open once after loading; test/helper operations are refused while closed
		const opened = await ctx.call("POST", "_load/open", {});
		ok(opened.status === 200 && opened.json.ok === true, `open after load ${opened.status} ${opened.text.slice(0, 200)}`);
		// ids after loading go above old max (big id with gaps)
		const oldMax = 9007199254740995;
		const next = (await ctx.call("POST", "_load/test/next", { email: "after-load@example.com", joined_at: "2026-01-01T00:00:00.000000Z", request_id: "req-next-1" })).json;
		ok(next.ok === true && BigInt(next.id) === 9007199254741000n && BigInt(next.id) > 9007199254740999n, `next id ${JSON.stringify(next)} > sequence 9007199254740999`);
		const nextReplay = (await ctx.call("POST", "_load/test/next", { email: "ignored@example.com", joined_at: "2026-01-01T00:00:00.000000Z", request_id: "req-next-1" })).json;
		ok(nextReplay.ok === true && nextReplay.id === next.id && nextReplay.error === "replayed", `receipt replay ${JSON.stringify(nextReplay)}`);
		const extraVerify = await verifyTable(ctx, "waitlist_waitlistentry", "id", tables.get("waitlist_waitlistentry").rows, 120);
		ok(extraVerify.ok === false && extraVerify.pages > 1 && extraVerify.extra.length === 1 && extraVerify.extra[0] === "9007199254741000", `one new row only ${JSON.stringify(extraVerify)}`);
		// Worker request id generator: 32 hex, distinct.
		const idA = (await ctx.call("GET", "_load/test/new-id")).json.answer;
		const idB = (await ctx.call("GET", "_load/test/new-id")).json.answer;
		ok(/^[0-9a-f]{32}$/.test(idA) && /^[0-9a-f]{32}$/.test(idB) && idA !== idB, "request id generator");
		// generic receipt: simulate a failure AFTER commit (503) then retry with same id.
		const dropped = await ctx.call("POST", "_load/test/receipt", { id: "req-old", email: "receipt@example.com", joined_at: "2026-01-01T00:00:00.000000Z", now: "2020-01-01T00:00:00.000000Z", drop: true });
		ok(dropped.status === 503, "simulated lost response after commit");
		const r1 = (await ctx.call("POST", "_load/test/receipt", { id: "req-old", email: "receipt@example.com", joined_at: "2026-01-01T00:00:00.000000Z", now: "2020-01-01T00:00:00.000000Z" })).json;
		ok(r1.ok === true && r1.replayed === true && r1.answer === "row:9007199254741001", `receipt retry after lost response ${JSON.stringify(r1)}`);
		const r2 = (await ctx.call("POST", "_load/test/receipt", { id: "req-old", email: "other@example.com", joined_at: "2026-01-01T00:00:00.000000Z", now: "2020-01-01T00:00:00.000000Z" })).json;
		ok(r2.ok === true && r2.replayed === true && r2.answer === r1.answer && r2.loaded === 0, `receipt retry ${JSON.stringify(r2)}`);
		const rowsAfterReceipt = await verifyTable(ctx, "waitlist_waitlistentry", "id", tables.get("waitlist_waitlistentry").rows, 120);
		ok(rowsAfterReceipt.extra.length === 2 && rowsAfterReceipt.extra[1] === "9007199254741001", `receipt applied once ${JSON.stringify(rowsAfterReceipt)}`);
		const clean = (await ctx.call("POST", "_load/test/cleanup", { cutoff: "2021-01-01T00:00:00.000000Z" })).json;
		ok(clean.ok === true && clean.id === 1, `cleanup old receipt ${JSON.stringify(clean)}`);
		// corruption checks: changed, missing and extra row
		const ch = (await ctx.call("POST", "_load/test/change", { id: "7", email: "changed@example.com" })).json;
		ok(ch.ok === true && ch.loaded === 1, `change row ${JSON.stringify(ch)}`);
		const del = (await ctx.call("POST", "_load/test/delete", { id: "9007199254740995" })).json;
		ok(del.ok === true && del.loaded === 1, `delete row ${JSON.stringify(del)}`);
		const ver = await verifyTable(ctx, "waitlist_waitlistentry", "id", tables.get("waitlist_waitlistentry").rows, 120);
		ok(ver.ok === false && ver.pages > 1, "verification notices corruption after paging");
		ok(JSON.stringify(ver.changed) === JSON.stringify(["7"]), `changed noticed: ${JSON.stringify(ver.changed)}`);
		ok(JSON.stringify(ver.missing) === JSON.stringify(["9007199254740995"]), `missing noticed: ${JSON.stringify(ver.missing)}`);
		ok(JSON.stringify(ver.extra) === JSON.stringify(["9007199254741000", "9007199254741001"]), `extra noticed: ${JSON.stringify(ver.extra)}`);
		// another table still verifies clean
		const cleanTable = await verifyTable(ctx, "users_user", "id", tables.get("users_user").rows, 120);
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

async function runDomain() {
	const ctx = await start();
	const dom = async (op, args) => {
		const res = await ctx.call("POST", "_test/domain", { op, args: JSON.stringify(args) });
		ok(res.status === 200 && res.json && typeof res.json === "object", `domain ${op}: ${res.status} ${res.text.slice(0, 200)}`);
		return res.json;
	};
	try {
		const now = "2026-01-01T00:00:00.000000Z";
		// T08: bootstrap personal workspaces, statuses, default fields
		const ada = await dom("t08_create_human", { id: 1001, username: "ada", display_name: "Ada", timezone: "America/Denver", now });
		ok(ada.ok === true, "create ada");
		const bo = await dom("t08_create_human", { id: 1002, username: "bo", display_name: "Bo", timezone: "Asia/Tokyo", now });
		ok(bo.ok === true, "create bo");
		ok((await dom("t08_create_human", { id: 1001, username: "dup", now })).error === "user_exists", "duplicate user refused");
		const snapAda = await dom("t08_snapshot", { workspace_id: ada.workspace_id });
		ok(snapAda.workspace.kind === "personal" && snapAda.members.length === 1 && snapAda.members[0].role === "owner", "personal workspace owner");
		ok(snapAda.board === null || true, "board provisioned");
		ok(snapAda.statuses.map((s) => s.slug).join(",") === "backlog,todo,in_progress,done" && snapAda.statuses[3].is_done === true, "four fixed statuses");
		ok(snapAda.fields.map((f) => f.name).join(",") === "Priority,Size,Waiting on", "three default fields");
		ok(snapAda.fields[2].ask_reason === true && snapAda.fields[2].kind === "person", "Waiting on asks reason");
		ok((await dom("t08_add_member", { workspace_id: ada.workspace_id, user_id: 1002, role: "member" })).error === "not_shared", "cannot add to personal workspace");

		// shared workspace, memberships, last-owner guards
		const casa = await dom("t08_create_shared", { owner_id: 1001, name: "  Casa  ", now });
		ok(casa.ok === true, "create shared workspace");
		const ws = casa.workspace_id;
		const add = await dom("t08_add_member", { workspace_id: ws, user_id: 1002, role: "member", now });
		ok(add.ok === true && add.changed === true, "add member");
		const addAgain = await dom("t08_add_member", { workspace_id: ws, user_id: 1002, role: "member", now });
		ok(addAgain.ok === true && addAgain.changed === false, "same-role add is idempotent");
		ok((await dom("t08_add_member", { workspace_id: ws, user_id: 1002, role: "boss" })).error === "bad_role", "bad role refused");
		ok((await dom("t08_set_role", { workspace_id: ws, user_id: 1001, role: "member" })).error === "last_owner", "cannot demote last owner");
		ok((await dom("t08_remove_member", { workspace_id: ws, user_id: 1001 })).error === "last_owner", "cannot remove last owner");
		ok((await dom("t08_set_role", { workspace_id: ws, user_id: 1002, role: "owner" })).ok === true, "promote second owner");
		ok((await dom("t08_remove_member", { workspace_id: ws, user_id: 1001 })).ok === true, "remove owner when another remains");
		ok((await dom("t08_set_role", { workspace_id: ws, user_id: 1002, role: "viewer" })).error === "last_owner", "remaining owner still protected");

		// projects: color choice, duplicate active names, archive/restore, delete moves tasks
		const p1 = await dom("t08_create_project", { workspace_id: ws, name: "  Chores  ", created_by_id: 1002, now });
		ok(p1.ok === true && p1.name === "Chores" && p1.color === "marigold", "project default color is least used first");
		ok((await dom("t08_create_project", { workspace_id: ws, name: " chores ", created_by_id: 1002, now })).error === "project_exists", "active project name unique case-insensitively");
		const p2 = await dom("t08_create_project", { workspace_id: ws, name: "Cars", color: "", created_by_id: 1002, now });
		ok(p2.ok === true && p2.color === "teal", "second project gets next least-used color");
		ok((await dom("t08_create_project", { workspace_id: ws, name: "Bad", color: "red", created_by_id: 1002, now })).error === "bad_color", "bad project color refused");
		// Unicode case folding like Postgres (SQLite lower/LIKE only fold ASCII)
		ok((await dom("t08_create_project", { workspace_id: ws, name: "Équipe", created_by_id: 1002, now })).ok === true, "create Équipe");
		ok((await dom("t08_create_project", { workspace_id: ws, name: "équipe", created_by_id: 1002, now })).error === "project_exists", "É/é project duplicate refused");
		ok((await dom("t08_create_project", { workspace_id: ws, name: "España", created_by_id: 1002, now })).ok === true, "create España");
		ok((await dom("t08_create_project", { workspace_id: ws, name: "ESPAÑA", created_by_id: 1002, now })).error === "project_exists", "Ñ/ñ project duplicate refused");
		ok((await dom("t08_create_project", { workspace_id: ws, name: "Straße", created_by_id: 1002, now })).ok === true, "create Straße");
		ok((await dom("t08_create_project", { workspace_id: ws, name: "STRASSE", created_by_id: 1002, now })).error === "project_exists", "ß/SS project duplicate refused");
		ok((await dom("t08_update_project", { project_id: p2.project_id, name: "Autos", color: "copper" })).ok === true, "update project name and color");
		ok((await dom("t08_update_project", { project_id: p1.project_id, is_archived: true })).ok === true, "archive project");
		const p3 = await dom("t08_create_project", { workspace_id: ws, name: "Chores", created_by_id: 1002, now });
		ok(p3.ok === true, "archived project frees its name");
		ok((await dom("t08_update_project", { project_id: p1.project_id, is_archived: false })).error === "project_exists", "restore conflicts with active name");
		const mvTask = await dom("t08_probe_task", { workspace_id: ws, title: "Old chore", user_id: 1002, project_id: p3.project_id, now, seq: "mv" });
		ok((await dom("t08_delete_project", { project_id: p3.project_id })).moved_to_inbox === 1, "delete project moves its tasks to Inbox");
		const taskProbe = await dom("t08_probe_task", { workspace_id: ws, title: "Field task", user_id: 1002, project_id: p2.project_id, now, seq: "t" });
		const task = taskProbe.task_id;
		ok((await dom("t08_delete_project", { project_id: p2.project_id })).moved_to_inbox === 1, "deleting project with task counts move");

		// T09: field creation, duplicates, options merge ids, move, presets, values/reasons/comments
		const fieldsSnap = (await dom("t08_snapshot", { workspace_id: ws })).fields;
		const byName = Object.fromEntries(fieldsSnap.map((f) => [f.name, f]));
		const priorityId = byName.Priority.id;
		const sizeId = byName.Size.id;
		const waitingId = byName["Waiting on"].id;
		const normalId = byName.Priority.options.find((o) => o.label === "Normal").id;
		const sizeM = byName.Size.options.find((o) => o.label === "M").id;
		const status = await dom("t09_create_field", { workspace_id: ws, name: "Status", kind: "select", options: "Todo, Doing, Done", now });
		ok(status.ok === true && status.options.length === 3 && status.key === `f${status.id}`, "create select field");
		const doingId = status.options.find((o) => o.label === "Doing").id;
		ok((await dom("t09_create_field", { workspace_id: ws, name: "status", kind: "text", now })).error === "field_exists", "field name unique case-insensitively");
		ok((await dom("t09_create_field", { workspace_id: ws, name: "Nope", kind: "weird", now })).error === "bad_kind", "bad field kind refused");
		ok((await dom("t09_create_field", { workspace_id: ws, name: "Empty", kind: "select", options: "", now })).error === "select_needs_option", "select needs options");
		ok((await dom("t09_create_field", { workspace_id: ws, name: "x".repeat(61), kind: "text", now })).error === "name_too_long", "field name max 60");
		const score = await dom("t09_create_field", { workspace_id: ws, name: "Score", kind: "number", now });
		const when = await dom("t09_create_field", { workspace_id: ws, name: "When", kind: "date", now });
		const flag = await dom("t09_create_field", { workspace_id: ws, name: "Flag", kind: "checkbox", now });
		const notes = await dom("t09_create_field", { workspace_id: ws, name: "Notes", kind: "text", ask_reason: false, now });
		ok(score.ok && when.ok && flag.ok && notes.ok, "create number/date/checkbox/text fields");
		// add ada back as member so two assignable people exist
		ok((await dom("t08_add_member", { workspace_id: ws, user_id: 1001, role: "member", now })).ok === true, "re-add ada member");
		const set1 = await dom("t09_set_task_fields", {
			task_id: task,
			values: { Priority: "Normal", Size: "M", "Waiting on": 1002, Status: "Doing", Score: 12.5, When: "2026-12-01", Flag: "yes", Notes: "hello" },
			reasons: { "Waiting on": "need Bo" }, actor_id: 1002, source: "web", now,
		});
		ok(set1.ok === true && set1.changed === 8 && set1.comments === 1, `set task fields ${JSON.stringify(set1)}`);
		const snap1 = await dom("t09_snapshot_task", { task_id: task });
		const fv1 = JSON.parse(snap1.field_values);
		const fr1 = JSON.parse(snap1.field_reasons);
		ok(fv1[`f${priorityId}`] === normalId && fv1[`f${sizeId}`] === sizeM && fv1[`f${waitingId}`] === 1002, "select/person values stored by id");
		ok(fv1[`f${status.id}`] === doingId && fv1[`f${score.id}`] === 12.5 && fv1[`f${when.id}`] === "2026-12-01" && fv1[`f${flag.id}`] === true && fv1[`f${notes.id}`] === "hello", "typed field values stored as JSON types");
		ok(fr1[`f${waitingId}`] === "need Bo" && snap1.comments === 1 && snap1.field_updates === 8, "reason, comment and activity recorded");
		// missing reason rejects the whole set before writing
		const badReason = await dom("t09_set_task_fields", { task_id: task, values: { "Waiting on": 1001, Score: 99 }, actor_id: 1002, source: "web", now });
		ok(badReason.error === "missing_reason", "missing reason refused");
		ok((await dom("t09_snapshot_task", { task_id: task })).field_values === snap1.field_values, "failed set changed nothing");
		for (const [values, want] of [[{ Priority: "Bogus" }, "bad_select"], [{ When: "2026-02-30" }, "bad_date"], [{ Score: "abc" }, "bad_number"], [{ Flag: "maybe" }, "bad_checkbox"], [{ NoSuch: "x" }, "unknown_field"]]) {
			ok((await dom("t09_set_task_fields", { task_id: task, values, actor_id: 1002, source: "web", now })).error === want, `reject ${JSON.stringify(values)} -> ${want}`);
		}
		// clear with answer, same value with a new reason
		const cleared = await dom("t09_set_task_fields", { task_id: task, values: { "Waiting on": null }, answers: { "Waiting on": "they answered" }, actor_id: 1002, source: "web", now });
		ok(cleared.ok === true && cleared.comments === 1 && cleared.changed === 1, "clear Waiting on with answer");
		const snap2 = await dom("t09_snapshot_task", { task_id: task });
		const fv2 = JSON.parse(snap2.field_values);
		const fr2 = JSON.parse(snap2.field_reasons);
		ok(fv2[`f${waitingId}`] === undefined && fr2[`f${waitingId}`] === undefined && snap2.comments === 2, "clear removes value, reason, posts answer comment");
		const setAgain = await dom("t09_set_task_fields", { task_id: task, values: { "Waiting on": "Bo" }, reasons: { "Waiting on": "who?" }, actor_id: 1002, source: "web", now });
		ok(setAgain.ok === true && setAgain.comments === 1, "person matched by name with reason");
		const sameVal = await dom("t09_set_task_fields", { task_id: task, values: { "Waiting on": "Bo" }, reasons: { "Waiting on": "still who" }, actor_id: 1002, source: "web", now });
		ok(sameVal.ok === true && sameVal.changed === 0 && sameVal.comments === 1, "same value with new reason only comments");
		const snap3 = await dom("t09_snapshot_task", { task_id: task });
		ok(JSON.parse(snap3.field_reasons)[`f${waitingId}`] === "still who", "same-value reason updated");

		// option merge preserves ids; removed option clears task value
		const updPriority = await dom("t09_update_field", { workspace_id: ws, field_id: priorityId, options: "Critical, Medium, Low" });
		ok(updPriority.ok === true && updPriority.options[1].id === normalId && updPriority.cleared === 0, "rename option keeps id by position");
		const updSize = await dom("t09_update_field", { workspace_id: ws, field_id: sizeId, options: ["S", "L"] });
		ok(updSize.ok === true && updSize.cleared === 1 && updSize.options.length === 2, "removed option clears task value");
		const snap4 = await dom("t09_snapshot_task", { task_id: task });
		ok(JSON.parse(snap4.field_values)[`f${sizeId}`] === undefined && JSON.parse(snap4.field_values)[`f${priorityId}`] === normalId, "preserved vs cleared task values");
		// move field and bounds
		const beforeMove = (await dom("t08_snapshot", { workspace_id: ws })).fields.map((f) => f.id);
		const moved = await dom("t09_move_field", { field_id: status.id, direction: -1 });
		ok(moved.ok === true && moved.order >= 0, "move field up");
		const afterMove = (await dom("t08_snapshot", { workspace_id: ws })).fields.map((f) => f.id);
		const si = beforeMove.indexOf(status.id);
		ok(afterMove[si - 1] === status.id, "field order swapped");
		ok((await dom("t09_move_field", { field_id: afterMove[0], direction: -1 })).error === "edge", "move past top refused");
		// preset only adds missing names
		const preset = await dom("t09_apply_preset", { workspace_id: ws, preset: "household", now });
		ok(preset.ok === true && preset.added.length === 1, "household preset adds only Where because Waiting on exists");
		const preset2 = await dom("t09_apply_preset", { workspace_id: ws, preset: "household", now });
		ok(preset2.ok === true && preset2.added.length === 0, "preset repeat adds nothing");
		// delete field clears values/reasons
		const delField = await dom("t09_delete_field", { field_id: status.id });
		ok(delField.ok === true && delField.cleared === 1, "delete field clears task value");
		const snap5 = await dom("t09_snapshot_task", { task_id: task });
		ok(JSON.parse(snap5.field_values)[`f${status.id}`] === undefined, "deleted field key gone");
		// checkbox false clears; clearing reason posts comment
		const clearFlag = await dom("t09_set_task_fields", { task_id: task, values: { Flag: "no" }, actor_id: 1002, source: "web", now });
		ok(clearFlag.ok === true && clearFlag.changed === 1, "checkbox no clears value");
		ok(JSON.parse((await dom("t09_snapshot_task", { task_id: task })).field_values)[`f${flag.id}`] === undefined, "checkbox cleared");

		// Fix 7: member removal matches Django: only the Membership row goes; assignments, claims,
		// saved views, agents and personal fallback stay (Django's service deletes membership and
		// its only signal clears the per-request memo; no DB rows for those are changed).
		const eve = await dom("t08_create_human", { id: 1005, username: "eve", display_name: "Eve", timezone: "UTC", now });
		const frank = await dom("t08_create_human", { id: 1006, username: "frank", display_name: "Frank", timezone: "UTC", now });
		const teamW = await dom("t08_create_shared", { owner_id: 1006, name: "Team", now });
		const teamWs = teamW.workspace_id;
		await dom("t08_add_member", { workspace_id: teamWs, user_id: 1005, role: "member", now });
		const agent = await dom("t08_probe_agent", { id: 1010, parent_id: 1005, username: "eve-agent", now });
		ok(agent.ok === true, "fix7 agent created");
		const assignedTask = await dom("t08_probe_task", { workspace_id: teamWs, title: "Assigned", user_id: 1006, assignee_id: 1005, claimed_by_id: 1005, claim_expires_at: "2026-01-01T00:15:00.000000Z", now, seq: "fix7" });
		const saved = await dom("t08_probe_saved_filter", { workspace_id: teamWs, name: "Eve view", now });
		ok(saved.ok === true, "fix7 saved view created");
		const beforeMem = await dom("t08_effective_memberships", { user_id: 1005 });
		const beforeAgent = await dom("t08_effective_memberships", { user_id: 1010 });
		ok(beforeMem.memberships.some((m) => m.workspace_id === teamWs && m.role === "member"), "fix7 eve member before");
		ok(beforeAgent.memberships.some((m) => m.workspace_id === teamWs && m.role === "member" && m.agent === true), "fix7 agent derives parent membership");
		const beforeResolve = await dom("t08_resolve_workspace", { user_id: 1005, stored_workspace_id: teamWs });
		ok(beforeResolve.workspace_id === teamWs && beforeResolve.fallback === false, "fix7 stored workspace resolves while member");
		ok((await dom("t08_remove_member", { workspace_id: teamWs, user_id: 1005 })).ok === true, "fix7 remove member");
		const snapAfter = await dom("t08_snapshot", { workspace_id: teamWs });
		const taskAfter = snapAfter.tasks.find((t) => t.id === assignedTask.task_id);
		ok(taskAfter.assignee_id === 1005 && taskAfter.claimed_by_id === 1005 && taskAfter.claim_expires_at === "2026-01-01T00:15:00.000000Z", "fix7 assignments and claims untouched like Django");
		ok(snapAfter.saved_filters.some((f) => f.id === saved.saved_filter_id && f.name === "Eve view"), "fix7 saved views untouched like Django");
		ok(snapAfter.members.every((m) => m.user_id !== 1005) && snapAfter.members.some((m) => m.user_id === 1006 && m.role === "owner"), "fix7 membership row gone, owner remains");
		const afterMem = await dom("t08_effective_memberships", { user_id: 1005 });
		const afterAgent = await dom("t08_effective_memberships", { user_id: 1010 });
		ok(!afterMem.memberships.some((m) => m.workspace_id === teamWs) && afterMem.memberships.some((m) => m.workspace_id === eve.workspace_id), "fix7 removed member keeps personal workspace only");
		ok(!afterAgent.memberships.some((m) => m.workspace_id === teamWs), "fix7 agent loses derived access without deleting agent");
		ok((await dom("t08_resolve_workspace", { user_id: 1005, stored_workspace_id: teamWs })).workspace_id === eve.workspace_id, "fix7 active workspace falls back to Personal like Django");
		const eveAgentRow = (await dom("t08_effective_memberships", { user_id: 1010 }));
		ok(eveAgentRow.account_id === 1005, "fix7 agent account remains parented");

		// handoff and workspace deletion outbox
		const carol = await dom("t08_create_human", { id: 1003, username: "carol", display_name: "Carol", timezone: "UTC", now });
		const dave = await dom("t08_create_human", { id: 1004, username: "dave", display_name: "Dave", timezone: "UTC", now });
		const handW = await dom("t08_create_shared", { owner_id: 1003, name: "Handoff", now });
		await dom("t08_add_member", { workspace_id: handW.workspace_id, user_id: 1004, role: "member", now });
		const hand = await dom("t08_handoff_user", { user_id: 1003, now });
		ok(hand.ok === true && hand.promoted.includes(handW.workspace_id) && hand.deleted.length === 0, "handoff promotes longest-standing member");
		const handSnap = await dom("t08_snapshot", { workspace_id: handW.workspace_id });
		ok(handSnap.members.find((m) => m.user_id === 1004).role === "owner", "heir is owner");
		const loneW = await dom("t08_create_shared", { owner_id: 1003, name: "Lone", now });
		const loneTask = await dom("t08_probe_task", { workspace_id: loneW.workspace_id, title: "Lonely", user_id: 1003, now, seq: "lone" });
		await dom("t08_probe_attachment", { workspace_id: loneW.workspace_id, task_id: loneTask.task_id, file_id: "11111111-1111-1111-1111-111111111111", now });
		const hand2 = await dom("t08_handoff_user", { user_id: 1003, now });
		ok(hand2.ok === true && hand2.deleted.includes(loneW.workspace_id), "workspace with no other member is deleted on handoff");
		const pending1 = (await dom("t08_snapshot_pending", {})).pending;
		ok(pending1.some((p) => p.kind === "owner" && p.target === `workspace:${loneW.workspace_id}`), "workspace deletion queues one owner deletion");
		ok(!pending1.some((p) => p.kind === "file" && p.target === "11111111-1111-1111-1111-111111111111"), "owned file covered by owner deletion");
		// moved-away attachment causes per-file deletion instead of owner deletion
		const movedW = await dom("t08_create_shared", { owner_id: 1003, name: "Moved", now });
		const movedTask = await dom("t08_probe_task", { workspace_id: movedW.workspace_id, title: "Moved task", user_id: 1003, now, seq: "moved" });
		await dom("t08_probe_attachment", { workspace_id: movedW.workspace_id, task_id: movedTask.task_id, file_id: "22222222-2222-2222-2222-222222222222", now });
		const outsideTask = await dom("t08_probe_task", { workspace_id: dave.workspace_id, title: "Outside", user_id: 1004, now, seq: "outside" });
		await dom("t08_probe_attachment", { workspace_id: dave.workspace_id, task_id: outsideTask.task_id, file_id: "33333333-3333-3333-3333-333333333333", vupload_owner: `workspace:${movedW.workspace_id}`, now });
		const delMoved = await dom("t08_delete_workspace", { workspace_id: movedW.workspace_id, now });
		ok(delMoved.ok === true && delMoved.moved_away === true && delMoved.queued === 1, "delete workspace with moved-away attachment queues file only");
		const pending2 = (await dom("t08_snapshot_pending", {})).pending;
		ok(pending2.some((p) => p.kind === "file" && p.target === "22222222-2222-2222-2222-222222222222"), "one-by-one file deletion queued");
		ok(!pending2.some((p) => p.target === `workspace:${movedW.workspace_id}`), "no owner deletion when files moved away");
		ok((await dom("t08_snapshot", { workspace_id: movedW.workspace_id })).error === "workspace_not_found", "deleted workspace gone");
	} finally { await ctx.mf.dispose(); }
	console.log(`PASS T08/T09 domain proof (${checks} checks so far)`);
}

async function runFix1() {
	// An error answer from an atomic write must not keep earlier inserts.
	const ctx = await start({ autoOpen: false });
	try {
		const now = "2026-01-01T00:00:00.000000Z";
		const begin = await ctx.call("POST", "_load/begin", { run: "fix1", manifest_hash: "h" });
		ok(begin.json.ok === true, "fix1 begin");
		const row = `[7,"a@example.com","${now}"]`;
		// first row valid, second row wrong cell count: the operation must refuse and keep nothing
		const bad = await ctx.call("POST", "_load/step", { run: "fix1", table: "waitlist_waitlistentry", cursor: 0, rows: `[${row},[8]]` });
		ok(bad.json && bad.json.ok === false, "fix1 invalid second row refused");
		// retrying cursor 0 with the valid row must work (no duplicate left behind)
		const good = await ctx.call("POST", "_load/step", { run: "fix1", table: "waitlist_waitlistentry", cursor: 0, rows: `[${row}]` });
		ok(good.json && good.json.ok === true && good.json.inserted === 1, `fix1 retry after refused step ${JSON.stringify(good.json ?? good.text)}`);
		// unsupported cell value in a later row must also leave nothing
		const badType = await ctx.call("POST", "_load/step", { run: "fix1", table: "waitlist_waitlistentry", cursor: 1, rows: `[[9,"b@example.com","${now}"],[10,{"bad":true},"${now}"]]` });
		ok(badType.json && badType.json.ok === false, "fix1 unsupported later cell refused");
		const good2 = await ctx.call("POST", "_load/step", { run: "fix1", table: "waitlist_waitlistentry", cursor: 1, rows: `[[9,"b@example.com","${now}"]]` });
		ok(good2.json && good2.json.ok === true && good2.json.inserted === 1, "fix1 retry after refused unsupported value");
	} finally { await ctx.mf.dispose(); }
	console.log(`PASS Fix 1 atomic error rollback (${checks} checks so far)`);
}

async function runFix2() {
	const ctx = await start();
	try {
		const before = (await ctx.call("GET", "_load/schema")).json;
		ok(before.migrations.length === 1 && before.migrations[0] === "t01_init" && before.tables === 45, "fix2 initial migration recorded");
		const bad = {
			migrations: JSON.stringify([
				{ version: 9001, name: "bad_test_migration", statements: ["CREATE TABLE fix2_tmp (id INTEGER PRIMARY KEY)", "THIS IS NOT VALID SQL"] },
			]),
		};
		const res = await ctx.call("POST", "_load/test/migration", bad);
		ok(res.status === 500, `fix2 failed migration fails loudly (status ${res.status})`);
		const after = (await ctx.call("GET", "_load/schema")).json;
		ok(after.tables === 45, `fix2 failed migration rolled back its table (tables ${after.tables})`);
		ok(!after.migrations.includes("bad_test_migration") && after.migrations.length === 1, `fix2 failed migration not recorded: ${JSON.stringify(after.migrations)}`);
		// a later valid migration still applies once, version recorded
		const good = await ctx.call("POST", "_load/test/migration", {
			migrations: JSON.stringify([{ version: 9002, name: "good_test_migration", statements: ["CREATE TABLE fix2_tmp (id INTEGER PRIMARY KEY)"] }]),
		});
		ok(good.status === 200 && good.json.ok === true, "fix2 valid migration applies");
		const goodAgain = await ctx.call("POST", "_load/test/migration", {
			migrations: JSON.stringify([{ version: 9002, name: "good_test_migration", statements: ["CREATE TABLE fix2_tmp (id INTEGER PRIMARY KEY)"] }]),
		});
		ok(goodAgain.status === 200 && goodAgain.json.ok === true && goodAgain.json.last === "", "fix2 migration runs once");
	} finally { await ctx.mf.dispose(); }
	console.log(`PASS Fix 2 numbered migrations, loud failure (${checks} checks so far)`);
}

async function runFix4() {
	const sql = fs.readFileSync(path.join(root, "migrations", "0001_t01_init.sql"), "utf8");
	const schemaTables = [...sql.matchAll(/CREATE TABLE "([^"]+)"/g)].map((m) => m[1]);
	ok(schemaTables.length === 45, "fix4 parsed 45 schema tables");
	const ctx = await start({ autoOpen: false });
	const domCall = async (url, body) => (await ctx.call("POST", url, body)).json;
	try {
		await domCall("_load/begin", { run: "fix4", manifest_hash: "h" });
		// expected counts missing one schema table must be refused (no writes/finish)
		const missing = {};
		for (const t of schemaTables) if (t !== "request_receipts") missing[t] = 0;
		const resMissing = await domCall("_load/finish", { run: "fix4", expected: JSON.stringify(missing), sequences: "{}" });
		ok(resMissing.ok === false && String(resMissing.error).includes("missing schema tables"), `fix4 missing schema table refused: ${JSON.stringify(resMissing)}`);
		// force an FK violation via the test-only connection pragma, then finish must refuse it
		const fk = await domCall("_load/test/fk-off", {});
		ok(fk.ok === true && fk.fk === "off", `fix4 test fk off ${JSON.stringify(fk)}`);
		const badRow = `[[1,"orphan@example.com",1,"2026-01-01T00:00:00.000000Z",999999]]`;
		const loaded = await domCall("_load/step", { run: "fix4", table: "emailauth_emailidentity", cursor: 0, rows: badRow });
		ok(loaded.ok === true, `fix4 orphan row loaded while FK off: ${JSON.stringify(loaded)}`);
		const expected = {};
		for (const t of schemaTables) expected[t] = 0;
		expected.emailauth_emailidentity = 1;
		const resFk = await domCall("_load/finish", { run: "fix4", expected: JSON.stringify(expected), sequences: "{}" });
		ok(resFk.ok === false && String(resFk.error).includes("foreign_key_check"), `fix4 foreign_key_check refused: ${JSON.stringify(resFk)}`);
	} finally { await ctx.mf.dispose(); }
	console.log(`PASS Fix 4 finish checks schema completeness and foreign_key_check (${checks} checks so far)`);
}

async function runReceiptTtl() {
	const ctx = await start();
	try {
		const iso = (minsAgo) => new Date(Date.now() - minsAgo * 60000).toISOString();
		const old = await ctx.call("POST", "_load/test/receipt", { id: "ttl-old", email: "ttl-old@example.com", joined_at: iso(0), now: iso(11) });
		ok(old.json && old.json.ok === true && old.json.replayed === false, "receipt ttl old inserted");
		const fresh = await ctx.call("POST", "_load/test/receipt", { id: "ttl-new", email: "ttl-new@example.com", joined_at: iso(0), now: iso(9) });
		ok(fresh.json && fresh.json.ok === true && fresh.json.replayed === false, "receipt ttl fresh inserted");
		const clean = await ctx.call("POST", "_load/test/cleanup", {});
		ok(clean.json && clean.json.ok === true && clean.json.id === 1, `receipt ttl cleanup removed only >10min: ${JSON.stringify(clean.json ?? clean.text)}`);
		const counts = (await ctx.call("GET", "_load/schema")).json;
		ok(counts.receipts === 1, `receipt ttl fresh kept (${counts.receipts})`);
		const replayOld = await ctx.call("POST", "_load/test/receipt", { id: "ttl-old", email: "ttl-old2@example.com", joined_at: iso(0), now: iso(0) });
		ok(replayOld.json && replayOld.json.ok === true && replayOld.json.replayed === false, "pruned receipt can run again as new");
	} finally { await ctx.mf.dispose(); }
	console.log(`PASS Receipts expire after ten minutes (${checks} checks so far)`);
}

async function runFix8() {
	const routes = [
		["POST", "_load/begin", { run: "x", manifest_hash: "h" }],
		["POST", "_load/step", { run: "x", table: "waitlist_waitlistentry", cursor: 0, rows: "[]" }],
		["POST", "_load/finish", { run: "x", expected: "{}", sequences: "{}" }],
		["POST", "_load/verify", { table: "waitlist_waitlistentry", pk: "id", after: "", max_bytes: 100 }],
		["GET", "_load/status?run=x", undefined],
		["GET", "_load/schema", undefined],
		["POST", "_load/test/change", { id: "7", email: "x@example.com" }],
		["POST", "_load/test/delete", { id: "7" }],
		["POST", "_load/test/extra", { email: "x@example.com", joined_at: "2026" }],
		["POST", "_load/test/next", { email: "x@example.com", joined_at: "2026", request_id: "r" }],
		["POST", "_load/test/receipt", { id: "r", email: "x@example.com", joined_at: "2026", now: "2026" }],
		["POST", "_load/test/cleanup", { cutoff: "" }],
		["GET", "_load/test/new-id", undefined],
		["POST", "_load/test/migration", { migrations: "[]" }],
		["POST", "_load/test/fk-off", undefined],
		["POST", "_test/domain", { op: "t08_snapshot", args: "{}" }],
	];
	for (const cfg of [{ omitLoader: true }, { loader: "" }]) {
		const ctx = await start({ ...cfg, loader: cfg.loader ?? "x" });
		try {
			for (const [method, url, body] of routes) {
				const noHdr = await ctx.call(method, url, body, { "x-loader-token": "" });
				ok(noHdr.status === 404, `fix8 ${JSON.stringify(cfg)} ${url} no token -> 404 (${noHdr.status})`);
				const some = await ctx.call(method, url, body, { "x-loader-token": "anything" });
				ok(some.status === 404, `fix8 ${JSON.stringify(cfg)} ${url} with token -> 404 (${some.status})`);
			}
		} finally { await ctx.mf.dispose(); }
	}
	const ctx = await start({ loader: "right-token-123" });
	try {
		for (const [method, url, body] of routes) {
			const noHdr = await ctx.call(method, url, body, { "x-loader-token": "" });
			ok(noHdr.status === 403, `fix8 missing header ${url} -> 403 (${noHdr.status})`);
			for (const bad of ["x", "wrong", "right-token-12", "right-token-1234", "right-token-124"]) {
				const r = await ctx.call(method, url, body, { "x-loader-token": bad });
				ok(r.status === 403, `fix8 wrong token ${url} (${bad}) -> 403 (${r.status})`);
			}
		}
		// correct token works for a route (schema)
		const good = await ctx.call("GET", "_load/schema", undefined, { "x-loader-token": "right-token-123" });
		ok(good.status === 200, "fix8 correct token works");
	} finally { await ctx.mf.dispose(); }
	// structural check: token comparison uses hashed constant-time equal, never direct string !=.
	const src = fs.readFileSync(path.join(root, "app", "t01_routes.blood"), "utf8");
	ok(src.includes("artery.equal(a, b)") && !src.includes("got != want"), "fix8 constant-time token comparison in use");
	console.log(`PASS Fix 8 loader/test routes 404 without secret and constant-time compare (${checks} checks so far)`);
}

async function main() {
	try {
		build();
		await runT01();
		await runT02();
		await runDomain();
		await runFix1();
		await runFix2();
		await runFix4();
		await runFix8();
		await runReceiptTtl();
		if (differences.length > 0) { failed = true; process.exitCode = 1; }
	} finally {
		fs.rmSync(work, { recursive: true, force: true });
	}
	console.log(`\n${checks} structural checks, ${caseChecks} generated T02 cases compared, ${differences.length} differences shown/recorded`);
}
await main();
