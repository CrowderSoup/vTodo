// iCalendar import on D1: files as large as the app promises, dry runs, a repeated file and two imports at once.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import { startD1 } from "../d1.mjs";

const ORIGIN = "https://todo.crowder.cloud", NOW = 1793519100;
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const seed = [
	`INSERT INTO users_user (id,password,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',0,'owner','Owner','',1,0,'2026-01-01T00:00:00Z','America/Denver','human',NULL)`,
	`INSERT INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (10,'Personal','personal','2026-01-01T00:00:00Z',1)`,
	`INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner','2026-01-01T00:00:00Z',1,10)`,
	`INSERT INTO tasks_taskstatus (name,slug,"order",color,is_done,workspace_id) VALUES ('To Do','todo',0,'',0,10),('Done','done',1,'',1,10)`,
	`INSERT INTO django_session (session_key,session_data,expire_date) VALUES ('${sha("sess")}','{"user_id":1,"active_workspace_id":10}','2030-01-01T00:00:00Z')`,
];
const { mf, db } = await startD1({ env: { VTODO_PUBLIC_URL: ORIGIN }, rows: seed });
const send = (method, path, body, headers = {}) => mf.dispatchFetch(ORIGIN + path, {
	method, body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body), redirect: "manual",
	headers: { "x-vtodo-now": String(NOW), origin: ORIGIN, "sec-fetch-site": "same-origin", cookie: "__Host-sessionid=sess", ...(body && typeof body !== "string" ? { "content-type": "application/json" } : {}), ...headers },
});
const wrap = (todos) => `BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//check//EN\r\n${todos}END:VCALENDAR\r\n`;
const todo = (uid, title, extra = "") => `BEGIN:VTODO\r\n${uid ? `UID:${uid}\r\n` : ""}SUMMARY:${title}\r\n${extra}END:VTODO\r\n`;
const countTasks = async () => (await db.prepare("SELECT COUNT(*) AS n FROM tasks_task").first()).n;
try {
	// Dry run says what would happen and writes nothing.
	const two = wrap(todo("a", "First") + todo("b", "Second"));
	let r = await send("POST", "/api/v1/tasks/import/", { ics: two, dry_run: true });
	assert.equal(r.status, 200);
	let j = await r.json();
	assert.deepEqual([j.dry_run, j.created, j.updated, j.skipped, j.summary], [true, 2, 0, 0, "2 new, 0 updated, 0 skipped"]);
	assert.equal(await countTasks(), 0);

	// A real import creates them in file order, and repeating it adds nothing.
	r = await send("POST", "/api/v1/tasks/import/", { ics: two });
	j = await r.json();
	assert.deepEqual([j.created, j.updated, j.skipped], [2, 0, 0]);
	const rows = (await db.prepare("SELECT title, \"order\" FROM tasks_task ORDER BY \"order\"").all()).results;
	assert.deepEqual(rows, [{ title: "First", order: 0 }, { title: "Second", order: 1 }]);
	r = await send("POST", "/api/v1/tasks/import/", { ics: two });
	j = await r.json();
	assert.deepEqual([j.created, j.updated, j.skipped], [0, 0, 2]);
	console.log("PASS dry runs, ordered creates and a repeated file");

	// Updating a task is visible in the export.
	r = await send("POST", "/api/v1/tasks/import/", { ics: wrap(todo("a", "First renamed", "DUE;VALUE=DATE:20261224\r\nX-VTODO-DURATION:PT1H\r\n")) });
	j = await r.json();
	assert.deepEqual([j.created, j.updated, j.skipped], [0, 1, 0]);
	const exported = await (await send("GET", "/api/v1/tasks/export/")).text();
	assert.ok(exported.includes("SUMMARY:First renamed") && exported.includes("DUE;VALUE=DATE:20261224") && exported.includes("X-VTODO-DURATION:PT1H"));
	console.log("PASS an update changes the task and the export");

	// A task that is too long for D1 is left out, and the rest of the file still comes in.
	j = await (await send("POST", "/api/v1/tasks/import/", { ics: wrap(todo("huge", "Huge", `DESCRIPTION:${"n".repeat(1_500_000)}\r\n`) + todo("beside", "Beside it")) })).json();
	assert.equal(j.summary, "1 new, 0 updated, 1 skipped");
	assert.ok(j.warnings.some((w) => w.includes("too long")));
	console.log("PASS a task over 1 MB is skipped with a warning");

	// Files up to the 2 MB that the app promises.
	const files = [
		["long notes", 2097152, (i) => todo(`long-${i}`, `Long ${i}`, `DESCRIPTION:${"n".repeat(20500)}\r\n`)],
		["many small tasks", 2097152, (i) => todo(`tiny-${i}`, `T ${i}`)],
		["notes that JSON writes longer", 1_900_000, (i) => todo(`esc-${i}`, `Quoted ${i}`, `DESCRIPTION:${'"\\n'.repeat(5000)}\r\n`)],
		["notes in Japanese", 1_900_000, (i) => todo(`ja-${i}`, `買い物 ${i}`, `DESCRIPTION:${"牛乳".repeat(3000)}\r\n`)],
	];
	for (const [name, size, one] of files) {
		const parts = [];
		for (let i = 0, n = Buffer.byteLength(wrap("")); (n += Buffer.byteLength(one(i))) <= size; i++) parts.push(one(i));
		const ics = wrap(parts.join("")), before = await countTasks(), began = performance.now();
		r = await send("POST", "/api/v1/tasks/import/", { ics });
		assert.equal(r.status, 200, `${name}: ${r.status}`);
		assert.equal((await r.json()).created, parts.length, name);
		assert.equal((await countTasks()) - before, parts.length);
		const took = Math.round(performance.now() - began);
		j = await (await send("POST", "/api/v1/tasks/import/", { ics })).json();
		assert.deepEqual([j.created, j.updated, j.skipped], [0, 0, parts.length]);
		console.log(`PASS ${name}: ${parts.length} tasks in one file (${took} ms, ${r.headers.get("x-trips")} trips), and the same file again changes nothing`);
	}

	// Many tasks without UIDs: every one is kept, and a second import makes another set.
	const noUid = wrap(Array.from({ length: 120 }, (_, i) => todo("", `No uid ${i}`)).join(""));
	r = await send("POST", "/api/v1/tasks/import/", { ics: noUid });
	j = await r.json();
	assert.equal(j.created, 120);
	r = await send("POST", "/api/v1/tasks/import/", { ics: noUid });
	j = await r.json();
	assert.equal(j.created, 120);
	console.log("PASS tasks without UIDs are each created again");

	// Two imports of the same file at once: each task is made once.
	const twice = wrap(Array.from({ length: 80 }, (_, i) => todo(`race-${i}`, `Race ${i}`)).join(""));
	const beforeRace = await countTasks();
	const answers = await Promise.all([send("POST", "/api/v1/tasks/import/", { ics: twice }), send("POST", "/api/v1/tasks/import/", { ics: twice })]);
	const results = await Promise.all(answers.map((a) => a.json()));
	assert.ok(answers.every((a) => a.status === 200), JSON.stringify(answers.map((a) => a.status)));
	assert.equal(results.reduce((n, x) => n + x.created, 0), 80);
	assert.equal((await countTasks()) - beforeRace, 80);
	console.log("PASS two imports of one file at once make each task once");
} finally { await mf.dispose(); }
