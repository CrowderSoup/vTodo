// What the Worker does by itself: Google Calendar, deleting files, cleaning up and the nightly export, each when it is due.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { start } from "../local.mjs";

const NOW = 1800000000; // 2027-01-15T08:00:00Z
const KEY = "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=";

// Google, vUpload and the monitor.
let calls = [], nextEvent = 0;
const events = new Map(), broken = new Set();
const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
async function outside(request) {
	const url = new URL(request.url), body = await request.text();
	calls.push(`${request.method} ${url.host}${url.pathname}`);
	if (url.host === "monitor.test") return new Response("ok");
	if (url.host === "vupload.internal") {
		assert.equal(request.headers.get("authorization"), "Bearer vup-key");
		return broken.has(url.pathname) ? json({ error: { code: "error", message: "nope" } }, 500) : url.pathname.endsWith("gone") ? json({}, 404) : new Response(null, { status: 204 });
	}
	if (url.pathname === "/token") return new URLSearchParams(body).get("refresh_token") === "rt-bad" ? json({ error: "invalid_grant" }, 400) : json({ access_token: "at-1" });
	assert.equal(request.headers.get("authorization"), "Bearer at-1");
	if (url.pathname.includes("cal-fails")) return json({ error: "boom" }, 500);
	const id = url.pathname.split("/events/")[1] ?? `evt-${++nextEvent}`;
	if (request.method === "DELETE") { events.delete(id); return new Response(null, { status: 204 }); }
	events.set(id, JSON.parse(body));
	return json({ id });
}

const fernet = (plain) => {
	const key = Buffer.from(KEY, "base64url"), head = Buffer.alloc(9), iv = crypto.randomBytes(16);
	head[0] = 0x80; head.writeBigUInt64BE(BigInt(NOW), 1);
	const c = crypto.createCipheriv("aes-128-cbc", key.subarray(16), iv);
	const body = Buffer.concat([head, iv, c.update(plain, "utf8"), c.final()]);
	const token = Buffer.concat([body, crypto.createHmac("sha256", key.subarray(0, 16)).update(body).digest()]).toString("base64url");
	return token + "=".repeat(-token.length & 3);
};
const person = (id, zone, calendar, token) => [
	`INSERT INTO users_user (id,password,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind) VALUES (${id},'!',0,'p${id}','P${id}','',1,0,'2026-01-01T00:00:00Z','${zone}','human')`,
	`INSERT INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (${id},'Personal','personal','2026-01-01T00:00:00Z',${id})`,
	`INSERT INTO tasks_taskstatus (name,slug,"order",color,is_done,workspace_id) VALUES ('To Do','todo',0,'',0,${id}), ('Done','done',1,'',1,${id})`,
	`INSERT INTO integrations_googlecalendarconnection (id,calendar_id,refresh_token_encrypted,is_active,created_at,last_sync_error,user_id) VALUES (${id},'${calendar}','${fernet(token)}',1,'2026-01-01T00:00:00Z','',${id})`,
];
const task = (id, space, title, day, time = "NULL", minutes = "NULL", status = "todo") => `INSERT INTO tasks_task (id,title,notes,status,"order",due_date,tags,created_at,updated_at,is_archived,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,ical_uid,field_values,field_reasons) VALUES (${id},'${title}','','${status}',0,${day},'[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',0,'due','',${time},${minutes},${space},'uid-${id}','{}','{}')`;

const { mf, db } = await start({
	outside,
	env: { VTODO_PUBLIC_URL: "https://todo.crowder.cloud", HEARTBEAT_URL: "https://monitor.test/beat", VUPLOAD_URL: "https://vupload.internal", VUPLOAD_APP_KEY: "vup-key", INTEGRATIONS_ENCRYPTION_KEY: KEY, GOOGLE_CLIENT_ID: "cid", GOOGLE_CLIENT_SECRET: "sec", GOOGLE_TOKEN_URL: "https://google.test/token", GOOGLE_CALENDAR_API_BASE: "https://google.test/api" },
	rows: [
		"INSERT INTO jobs (name) VALUES ('google'), ('files'), ('clean-up'), ('export')",
		...person(1, "America/Denver", "cal-1", "rt-1"), ...person(2, "UTC", "cal-2", "rt-bad"), ...person(3, "UTC", "cal-fails", "rt-3"), ...person(4, "UTC", "cal-4", "rt-4"),
		task(100, 1, "Summer", "'2026-07-04'", "'09:00:00'", 45), task(101, 1, "All day", "'2026-08-01'"), task(102, 1, "Winter", "'2027-01-15'", "'09:00:00'"), task(103, 1, "Done", "'2026-07-04'", "NULL", "NULL", "done"), task(104, 1, "Undated", "NULL"),
		task(300, 3, "Never there", "'2026-07-04'"), task(400, 4, "Fine", "'2026-07-04'"),
	],
});
const all = async (sql) => (await db.prepare(sql).all()).results;
const minute = async (now) => { calls = []; await (await mf.dispatchFetch("https://todo.crowder.cloud/", { headers: { "x-clock": "1", "x-vtodo-now": String(now) } })).text(); return calls; };
/** Makes one job due, and does it. */
const run = async (name, now) => { await db.prepare("UPDATE jobs SET due = CASE name WHEN ? THEN 0 ELSE 99999999999 END").bind(name).run(); const made = await minute(now); return { made, job: (await all(`SELECT * FROM jobs WHERE name = '${name}'`))[0] }; };
const titled = (title) => [...events.values()].find((e) => e.summary === title);
const googles = (made) => made.filter((c) => c.includes("/api/"));

try {
	// Google Calendar: each connection by itself.
	let { made, job } = await run("google", NOW);
	assert.deepEqual([...events.values()].map((e) => e.summary), ["Summer", "All day", "Winter", "Fine"]);
	assert.deepEqual(titled("Summer").start, { dateTime: "2026-07-04T09:00:00-06:00", timeZone: "America/Denver" });
	assert.deepEqual(titled("Summer").end, { dateTime: "2026-07-04T09:45:00-06:00", timeZone: "America/Denver" });
	assert.deepEqual(titled("Winter").end, { dateTime: "2027-01-15T09:30:00-07:00", timeZone: "America/Denver" });
	assert.deepEqual(titled("All day").start, { date: "2026-08-01" });
	let connections = await all("SELECT * FROM integrations_googlecalendarconnection ORDER BY id");
	assert.deepEqual(connections.map((c) => [c.is_active, c.last_synced_at]), [[1, "2027-01-15T08:00:00Z"], [0, null], [1, null], [1, "2027-01-15T08:00:00Z"]]);
	assert.match(connections[1].last_sync_error, /^Google rejected the refresh token/);
	assert.match(connections[2].last_sync_error, /-> 500: /);
	assert.equal(made.filter((c) => c.endsWith("/token")).length, 4, "one token for each connection");
	assert.equal(made.at(-1), "POST monitor.test/beat");
	assert.deepEqual([job.due, job.failures, job.last_success], [NOW + 600, 0, "2027-01-15T08:00:00Z"]);

	await db.prepare("DELETE FROM integrations_googlecalendarconnection WHERE id IN (2, 3)").run();
	assert.deepEqual(googles((await run("google", NOW + 60)).made), [], "nothing changed, so nothing is sent");
	await db.batch(["UPDATE tasks_task SET tags = '[\"x\"]', revision = revision + 1 WHERE id = 100", "UPDATE tasks_task SET title = 'Autumn' WHERE id = 102", "UPDATE tasks_task SET is_archived = 1 WHERE id = 101"].map((s) => db.prepare(s)));
	assert.deepEqual(googles((await run("google", NOW + 120)).made), ["DELETE google.test/api/calendars/cal-1/events/evt-2", "PUT google.test/api/calendars/cal-1/events/evt-3"]);
	assert.equal(titled("Autumn").start.dateTime, "2027-01-15T09:00:00-07:00");
	await db.prepare("UPDATE users_user SET timezone = 'UTC' WHERE id = 1").run();
	assert.equal(googles((await run("google", NOW + 180)).made).length, 2, "another time zone moves them");
	assert.equal(titled("Autumn").start.dateTime, "2027-01-15T09:00:00+00:00");

	// Many events: some now, the rest with the next minutes, and each once.
	await db.batch(Array.from({ length: 130 }, (_, i) => db.prepare(task(1000 + i, 1, `Many ${i}`, "'2026-09-01'"))));
	({ made, job } = await run("google", NOW + 240));
	assert.deepEqual([googles(made).length, job.due], [100, NOW + 300]);
	({ made, job } = await run("google", NOW + 300));
	assert.deepEqual([googles(made).length, job.due], [30, NOW + 900]);
	assert.equal(events.size, 133);
	assert.equal((await all("SELECT count(*) n FROM integrations_externallink"))[0].n, 133);

	// Files: 25 at a time, and one that can't be deleted doesn't stop the others.
	await db.batch([...Array.from({ length: 29 }, (_, i) => ["file", `f${i}`]), ["owner", "ws-gone"]].map(([kind, target]) => db.prepare("INSERT INTO attachments_pendingdeletion (kind,target,attempts,last_error,created_at) VALUES (?,?,0,'','2026-01-01T00:00:00Z')").bind(kind, target)));
	broken.add("/v1/files/f0");
	assert.equal((await run("files", NOW)).made.filter((c) => c.includes("vupload")).length, 25);
	await run("files", NOW);
	assert.deepEqual((await all("SELECT target, attempts, last_error FROM attachments_pendingdeletion")), [{ target: "f0", attempts: 2, last_error: "500 error: nope" }]);
	broken.clear();
	await run("files", NOW);
	assert.deepEqual(await all("SELECT * FROM attachments_pendingdeletion"), []);

	// What has run out goes, and nothing else.
	await db.batch([["old", "2027-01-15T07:49:00.123Z"], ["new", "2027-01-15T07:51:00Z"]].map(([id, at]) => db.prepare("INSERT INTO request_receipts VALUES (?, 'kept', ?)").bind(id, at)));
	await db.batch([["a", "2027-01-15T07:59:59Z"], ["b", "2027-01-15T08:00:01Z"]].map(([code, at]) => db.prepare("INSERT INTO oauth2_provider_devicegrant (device_code,user_code,interval,expires,status,client_id,last_checked,scope) VALUES (?,?,5,?,'pending','c','2026-01-01T00:00:00Z','')").bind(code, code, at)));
	await run("clean-up", NOW);
	assert.deepEqual([await all("SELECT id FROM request_receipts"), await all("SELECT device_code FROM oauth2_provider_devicegrant")], [[{ id: "new" }], [{ device_code: "b" }]]);

	// The export, checked with the tool of the backup. That one knows the tables of an app by its name, so this has another.
	await db.batch(Array.from({ length: 12 }, (_, i) => db.prepare("UPDATE tasks_task SET notes = ? WHERE id = ?").bind(`${i} "ünï" \n`.repeat(8000), 1000 + i)));
	({ job } = await run("export", NOW));
	assert.deepEqual([job.due, job.last_error], [Date.parse("2027-01-16T03:00:00Z") / 1000, ""]);
	const bucket = await mf.getR2Bucket("EXPORTS");
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), "vtodo-export-"));
	const saved = (await bucket.list()).objects.map((o) => o.key);
	for (const key of saved) { const at = path.join(dir, key); fs.mkdirSync(path.dirname(at), { recursive: true }); fs.writeFileSync(at, Buffer.from(await (await bucket.get(key)).arrayBuffer())); }
	const tool = process.env.CHECK_EXPORT ?? path.resolve(import.meta.dirname, "../../../../vSuite-blood/common/backup/check_export.py");
	if (fs.existsSync(tool)) {
		const checked = spawnSync("python3", [tool, dir, "--prefix", "exports/", "--app", "vtodo-on-d1"], { encoding: "utf8" });
		assert.equal(checked.status, 0, checked.stdout + checked.stderr);
	} else console.log("the backup's own check is left out: vSuite-blood isn't next to this repository");
	const latest = JSON.parse(fs.readFileSync(path.join(dir, "exports/latest.json"))), manifest = JSON.parse(fs.readFileSync(path.join(dir, latest.manifest)));
	const names = (await all("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '_cf_%' ORDER BY name")).map((t) => t.name);
	assert.deepEqual(manifest.tables.map((t) => t.table), names);
	assert.ok(manifest.tables.find((t) => t.table === "tasks_task").pieces.length > 1);
	for (const t of manifest.tables) {
		if (t.table === "jobs") continue; // It says that the export is running.
		const rows = t.pieces.flatMap((p) => fs.readFileSync(path.join(dir, p.key), "utf8").trimEnd().split("\n").map((l) => JSON.parse(l)));
		assert.deepEqual(rows, t.table === "request_receipts" ? [] : await all(`SELECT * FROM "${t.table}" ORDER BY rowid`), t.table);
	}
	fs.rmSync(dir, { recursive: true });

	// A job that fails waits longer each time, and tells nobody that all is well.
	await db.prepare("ALTER TABLE attachments_pendingdeletion RENAME TO away").run();
	({ made, job } = await run("files", NOW));
	assert.deepEqual([made, job.due, job.failures], [[], NOW + 60, 1]);
	assert.match(job.last_error, /no such table/);
	assert.equal((await run("files", NOW)).job.due, NOW + 120);
	await db.prepare("ALTER TABLE away RENAME TO attachments_pendingdeletion").run();

	// Two minutes at once: each job goes to one of them.
	await db.batch([db.prepare("UPDATE jobs SET due = 99999999999"), db.prepare("DELETE FROM jobs WHERE name = 'files'")]);
	calls = [];
	await Promise.all(Array.from({ length: 5 }, () => mf.dispatchFetch("https://todo.crowder.cloud/", { headers: { "x-clock": "1", "x-vtodo-now": String(NOW) } }).then((r) => r.text())));
	assert.deepEqual(calls, ["POST monitor.test/beat"]);
	console.log("PASS jobs");
} finally { await mf.dispose(); }
