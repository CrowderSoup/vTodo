// Calendar imports up to the 2 MB the app promises, through the API as a person sends them. One value or
// row in the object's SQLite can be at most 2,000,000 bytes, and a file's tasks as JSON are larger than the file.
import crypto from "node:crypto";
import { start } from "../local.mjs";

const NOW = "'2026-01-01T00:00:00Z'";
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const ctx = await start({ env: { TEST_MODE: "1", SECRET_KEY: "import-check-secret-key-0123456789" } });
let checks = 0, failed = 0;
const ok = (cond, msg, more = "") => { checks++; if (!cond) { failed++; console.error("FAIL", msg, String(more).slice(0, 400)); } };
const LIMIT = 2097152;
const auth = { authorization: "Token import-token", "x-vtodo-now": "1800000000" };
const wrap = (todos) => `BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//check//EN\r\n${todos}END:VCALENDAR\r\n`;
const todo = (uid, title, notes = "") => `BEGIN:VTODO\r\nUID:${uid}\r\nSUMMARY:${title}\r\n${notes ? `DESCRIPTION:${notes}\r\n` : ""}END:VTODO\r\n`;
/** As many tasks as fit in `size` bytes. */
function fill(size, one) {
	const parts = [];
	let n = Buffer.byteLength(wrap(""));
	for (let i = 0; ; i++) {
		const t = one(i), b = Buffer.byteLength(t);
		if (n + b > size) return { ics: wrap(parts.join("")), count: i };
		parts.push(t);
		n += b;
	}
}
async function send(ics, { workspace } = {}) {
	const began = performance.now();
	const r = await ctx.call("POST", "api/v1/tasks/import/", { ics }, workspace ? { ...auth, "x-workspace-id": String(workspace) } : auth);
	return { ...r, ms: Math.round(performance.now() - began) };
}
try {
	const seed = [
		`INSERT INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',NULL,0,'alice','Alice','',1,0,${NOW},'UTC','human',NULL)`,
		`INSERT INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (14,'Personal','personal',${NOW},1),(15,'Ideas','shared',${NOW},NULL)`,
		`INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner',${NOW},1,14),(2,'owner',${NOW},1,15)`,
		`INSERT INTO tasks_taskstatus (id,name,slug,"order",color,is_done,workspace_id,user_id) VALUES (1,'To Do','todo',0,'',0,14,1),(2,'Done','done',1,'',1,14,1),(3,'Later','later',0,'',0,15,1)`,
		`INSERT INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (1,'Board',${NOW},14,1)`,
		`INSERT INTO authtoken_token (key,created,user_id) VALUES ('import-token',${NOW},1)`,
	];
	let r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: 98001, name: "import_seed", statements: seed }]) });
	ok(r.status === 200, "seed", r.text);
	const count = async () => {
		const x = await ctx.call("GET", "_load/sequences");
		return Number((x.json?.sequences ?? []).find((s) => s.name === "tasks_task")?.seq ?? 0);
	};

	const read = async (workspace) => {
		const x = await ctx.call("GET", "api/v1/tasks/", undefined, { ...auth, ...(workspace ? { "x-workspace-id": String(workspace) } : {}) });
		return x.json?.results ?? x.json ?? [];
	};

	r = await send(wrap(todo("a", "First") + todo("b", "Second")));
	ok(r.json?.summary === "2 new, 0 updated, 0 skipped", "two new tasks", r.text);
	r = await send(wrap(todo("a", "Renamed") + todo("b", "Second") + todo("c", "Third") + todo("c", "Twice") + todo("d", "Fourth")));
	ok(r.json?.summary === "2 new, 1 updated, 2 skipped", "new, changed, unchanged and repeated tasks in one file", r.text);
	const titles = (await read()).sort((a, b) => a.order - b.order).map((t) => t.title).join();
	ok(titles === "Renamed,Second,Third,Fourth", "they are saved in the file's order", titles);

	// A task too long for the object's SQLite is left out, and the rest of the file still comes in.
	r = await send(wrap(todo("huge", "Huge", "n".repeat(1_500_000)) + todo("beside", "Beside it")));
	ok(r.ms < 5000, "a very long note is read in one go, not once for each letter", `${r.ms} ms`);
	ok(r.json?.summary === "1 new, 0 updated, 1 skipped" && r.json.warnings.some((w) => w.includes("too long")), "a task over 1 MB is skipped with a warning", r.text);

	// Where no status means done, completed tasks come in as open ones.
	r = await send(wrap(todo("open", "Was completed").replace("END:VTODO", "STATUS:COMPLETED\r\nCOMPLETED:20260101T100000Z\r\nEND:VTODO")), { workspace: 15 });
	const [open] = await read(15);
	ok(r.json?.created === 1 && open?.status === "later" && !open.completed_at, "a completed task is open where nothing is done", `${r.text} ${JSON.stringify(open)}`);

	const files = [
		["long notes, just under 2 MB", fill(LIMIT, (i) => todo(`long-${i}`, `Long ${i}`, "n".repeat(20500)))],
		["many small tasks, 1 MB", fill(1_000_000, (i) => todo(`small-${i}`, `Task ${i}`))],
		["many small tasks, just under 2 MB", fill(LIMIT, (i) => todo(`tiny-${i}`, `T ${i}`))],
		["notes that JSON writes longer", fill(1_900_000, (i) => todo(`esc-${i}`, `Quoted ${i}`, '"\\n'.repeat(5000)))],
		["notes in Japanese", fill(1_900_000, (i) => todo(`ja-${i}`, `買い物 ${i}`, "牛乳".repeat(3000)))],
	];
	for (const [name, { ics, count: want }] of files) {
		const before = await count();
		r = await send(ics);
		ok(r.status === 200 && r.json?.created === want, `${name}: ${want} tasks from ${ics.length} characters`, `${r.status} created=${r.json?.created} ${r.text}`);
		ok((await count()) - before === want, `${name}: every task is stored`);
		console.log(`${name}: ${want} tasks, ${r.status}, ${r.ms} ms`);
	}
	r = await send(files[2][1].ics);
	ok(r.json?.created === 0 && r.json.skipped === files[2][1].count, "the same big file again changes nothing", r.json?.summary ?? r.text);
	console.log(`the same ${files[2][1].count} tasks again: ${r.status}, ${r.ms} ms`);
} finally {
	await ctx.mf.dispose();
}
console.log(`${checks} import checks, ${failed} failed`);
if (failed) process.exitCode = 1;
