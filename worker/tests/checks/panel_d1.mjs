// The task panel on D1: every flow, the refusals that protect people, and races that start over or write nothing.
import assert from "node:assert/strict";
import fs from "node:fs";
import http from "node:http";
import { startD1, statementsOf } from "../d1.mjs";
import { offline } from "../local.mjs";

const ORIGIN = "https://todo.crowder.cloud", NOW = 1793519100;
const fixture = fs.readFileSync(new URL("../browser/fixture.sql", import.meta.url), "utf8");

// vUpload stand-in: uploads start, finish, download, and delete through the panel.
let nextFile = 1;
const files = new Map();
for (const f of [
	["11111111-1111-4111-8111-111111111111", "workspace:14", "brief.txt", "text/plain", 120],
	["22222222-2222-4222-8222-222222222222", "workspace:14", "photo.png", "image/png", 4567],
	["33333333-3333-4333-8333-333333333333", "workspace:14", "launch.pdf", "application/pdf", 89012],
]) files.set(f[0], { id: f[0], owner: f[1], filename: f[2], content_type: f[3], size: f[4], status: "ready" });
const server = http.createServer(async (req, res) => {
	const chunks = [];
	for await (const c of req) chunks.push(c);
	const body = Buffer.concat(chunks);
	const url = new URL(req.url, "http://x");
	const reply = (status, obj) => { res.statusCode = status; if (obj === undefined) return res.end(); res.setHeader("content-type", "application/json"); res.end(JSON.stringify(obj)); };
	if (req.method === "POST" && url.pathname === "/v1/uploads") {
		const info = JSON.parse(body.toString("utf8"));
		const id = `aaaaaaaa-0000-4000-8000-${String(nextFile++).padStart(12, "0")}`;
		const file = { id, owner: info.owner, filename: info.filename, content_type: info.content_type, size: info.size, status: "pending" };
		files.set(id, file);
		return reply(201, { file, upload_url: `http://127.0.0.1:${server.address().port}/bucket/${id}`, upload_method: "PUT", upload_headers: { "Content-Type": info.content_type }, expires_at: "2030-01-01T00:00:00Z" });
	}
	let m = /^\/v1\/files\/([^/]+)$/.exec(url.pathname);
	if (m && req.method === "GET") {
		const f = files.get(m[1]);
		return f ? reply(200, f) : reply(404, { error: { code: "not_found", message: "gone" } });
	}
	m = /^\/v1\/files\/([^/]+)\/complete$/.exec(url.pathname);
	if (m && req.method === "POST") {
		const f = files.get(m[1]);
		if (!f) return reply(404, { error: { code: "not_found", message: "gone" } });
		f.status = "ready";
		return reply(200, f);
	}
	m = /^\/v1\/files\/([^/]+)\/url$/.exec(url.pathname);
	if (m && req.method === "GET") {
		if (!files.has(m[1])) return reply(404, { error: { code: "not_found", message: "gone" } });
		const disp = url.searchParams.get("disposition") ?? "attachment";
		return reply(200, { url: `https://download.test/${m[1]}?disposition=${disp}`, disposition: disp, expires_at: "2030-01-01T00:00:00Z" });
	}
	if (m && req.method === "DELETE") {
		files.delete(m[1]);
		return reply(204);
	}
	reply(404, { error: { code: "not_found", message: "no route" } });
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const base = `http://127.0.0.1:${server.address().port}`;
async function outside(request) {
	const url = new URL(request.url);
	if (url.hostname === "vupload.internal") {
		const body = request.method === "GET" || request.method === "HEAD" ? undefined : await request.arrayBuffer();
		return fetch(`${base}${url.pathname}${url.search}`, { method: request.method, headers: request.headers, body, redirect: "manual" });
	}
	return offline.outboundService.handler(request);
}
const { mf, db } = await startD1({
	env: { VTODO_PUBLIC_URL: ORIGIN, TIME_ZONE: "UTC", SECRET_KEY: "check-secret", VUPLOAD_URL: "https://vupload.internal", VUPLOAD_APP_KEY: "vup-key" },
	rows: statementsOf(fixture), outside,
});
const one = (sql, ...args) => db.prepare(sql).bind(...args).first();
const all = (sql, ...args) => db.prepare(sql).bind(...args).all();
async function send(method, path, { who = "", body, headers = {} } = {}) {
	const h = { origin: ORIGIN, "sec-fetch-site": "same-origin", "x-vtodo-now": String(NOW), ...(who ? { cookie: `__Host-sessionid=browser-${who}` } : {}), ...headers };
	const res = await mf.dispatchFetch(ORIGIN + path, { method, headers: h, body, redirect: "manual" });
	const buf = Buffer.from(await res.arrayBuffer());
	return { status: res.status, headers: res.headers, buf, text: buf.toString("utf8") };
}
const form = (path, who, fields, headers = {}) => send("POST", path, { who, body: new URLSearchParams(fields).toString(), headers: { "content-type": "application/x-www-form-urlencoded", referer: ORIGIN + "/board/", ...headers } });
const json = (path, who, value, headers = {}) => send("POST", path, { who, body: JSON.stringify(value), headers: { "content-type": "application/json", ...headers } });
const panel = `/board/tasks/100/panel/`;

try {
	// Pages and forms.
	let res = await send("GET", panel, { who: "owner" });
	assert.equal(res.status, 200);
	assert.match(res.headers.get("content-type") ?? "", /application\/octet-stream/);
	assert.ok(res.buf.includes(Buffer.from("Plan the week")));
	res = await send("GET", "/board/tasks/100/panel/edit/", { who: "member" });
	assert.equal(res.status, 200);
	res = await send("GET", "/board/tasks/panel/create/", { who: "owner", headers: { referer: ORIGIN + "/my-work/" } });
	assert.equal(res.status, 200);
	res = await send("GET", panel, { who: "outsider" });
	assert.equal(res.status, 404);
	res = await send("GET", panel, { who: "nobody" });
	assert.equal(res.status, 302);
	assert.match(res.headers.get("location") ?? "", /^\/login\//);
	res = await send("GET", panel);
	assert.equal(res.status, 302);
	res = await send("GET", panel, { who: "owner", headers: { "x-workspace-id": "10" } });
	assert.equal(res.status, 404);
	res = await send("OPTIONS", panel, { who: "owner" });
	assert.equal(res.status, 200);
	assert.equal(res.headers.get("allow"), "GET, HEAD, OPTIONS");
	res = await send("PUT", panel, { who: "owner" });
	assert.equal(res.status, 405);
	assert.equal(res.headers.get("allow"), "GET, HEAD, OPTIONS");
	res = await send("GET", "/board/tasks/100/panel", { who: "owner" });
	assert.equal(res.status, 200, "a missing trailing slash reaches the same panel");
	console.log("PASS the panel, edit and create forms open for people in the workspace and refuse others and bad inputs");

	// Creating a task: checks, refusals, fields, raw notes and order.
	const beforeCreate = (await one("SELECT COUNT(*) AS n FROM tasks_task")).n;
	res = await form("/board/tasks/panel/create/", "owner", {});
	assert.equal(res.status, 200);
	assert.ok(res.text.includes("Add a title before creating the task."));
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_task")).n, beforeCreate);
	res = await form("/board/tasks/panel/create/", "owner", { title: "Bad date", due_date: "11/1/2026" });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_task WHERE title = 'Bad date'")).n, 0);
	res = await form("/board/tasks/panel/create/", "viewer", { title: "Viewer try" });
	assert.equal(res.status, 403);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_task WHERE title = 'Viewer try'")).n, 0);
	res = await form("/board/tasks/panel/create/", "", { title: "Signed out try" });
	assert.equal(res.status, 302);
	res = await form("/board/tasks/panel/create/", "owner", { title: "Cross site try" }, { origin: "https://evil.test", "sec-fetch-site": "cross-site" });
	assert.equal(res.status, 403);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_task WHERE title = 'Cross site try'")).n, 0);
	res = await form("/board/tasks/panel/create/", "owner", {
		title: "Check made", notes: " raw notes ", tags: "a, b", due_date: "2026-12-24", recurrence_days: "3",
		recurrence_from: "due_date", project: "30", assignee: "2", field_f10: "opt-normal", field_f12: "2", field_reason_f12: "because",
	}, { referer: ORIGIN + "/my-work/" });
	assert.equal(res.status, 200);
	const made = await one("SELECT * FROM tasks_task WHERE title = 'Check made'");
	assert.ok(made);
	assert.equal(made.notes, " raw notes ");
	assert.equal(made.order, 0);
	assert.equal(made.due_date, "2026-12-24");
	assert.equal(made.recurrence_days, 3);
	assert.equal(made.recurrence_from, "due_date");
	assert.equal(made.project_id, 30);
	assert.equal(made.assignee_id, 2);
	assert.deepEqual(JSON.parse(made.tags), ["a", "b"]);
	assert.equal(JSON.parse(made.field_values).f10, "opt-normal");
	assert.equal(JSON.parse(made.field_values).f12, 2);
	assert.equal(JSON.parse(made.field_reasons).f12, "because");
	assert.ok((await one("SELECT COUNT(*) AS n FROM tasks_taskactivity WHERE task_pk = ? AND action = 'created'", made.id)).n === 1);
	res = await form("/board/tasks/panel/create/", "outsider", { title: "Outsider makes", notes: "own workspace" });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT workspace_id FROM tasks_task WHERE title = 'Outsider makes'")).workspace_id, 13);
	console.log("PASS creating a task validates the form, saves fields, raw notes and order, and keeps workspace roles");

	// Updating a task: fields, notes, was, validation, and roles.
	res = await form(`/board/tasks/${made.id}/panel/update/`, "owner", {
		title: "Check changed", notes: "  padded notes  ", tags: "x, y", due_date: "2026-12-31", recurrence_days: "5", recurrence_from: "due_date",
		assignee: "5", project: "32", field_f10: "opt-low", field_f12: "1", field_reason_f12: "waiting", field_f13: "7.5", field_f14: "yes", field_f15: "2027-01-02", field_f16: "some text",
	}, { referer: ORIGIN + "/calendar/?year=2026&month=11" });
	assert.equal(res.status, 200);
	let row = await one("SELECT * FROM tasks_task WHERE id = ?", made.id);
	assert.equal(row.title, "Check changed");
	assert.equal(row.notes, "  padded notes  ");
	assert.deepEqual(JSON.parse(row.tags), ["x", "y"]);
	assert.equal(row.due_date, "2026-12-31");
	assert.equal(row.recurrence_days, 5);
	assert.equal(row.assignee_id, 5);
	assert.equal(row.project_id, 32);
	assert.equal(JSON.parse(row.field_values).f10, "opt-low");
	assert.equal(JSON.parse(row.field_values).f13, 7.5);
	assert.equal(JSON.parse(row.field_reasons).f12, "waiting");
	const historyAfterUpdate = (await one("SELECT COUNT(*) AS n FROM tasks_taskactivity WHERE task_pk = ?", made.id)).n;
	const was = JSON.stringify({ title: row.title, notes: row.notes, tags: "x, y", due_date: row.due_date });
	res = await form(`/board/tasks/${made.id}/panel/update/`, "owner", { was, title: row.title, notes: row.notes, tags: "x,y", due_date: row.due_date });
	assert.equal(res.status, 200);
	row = await one("SELECT * FROM tasks_task WHERE id = ?", made.id);
	assert.equal(row.title, "Check changed");
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskactivity WHERE task_pk = ?", made.id)).n, historyAfterUpdate, "an unchanged form writes no history");
	res = await form(`/board/tasks/${made.id}/panel/update/`, "member", { title: "Member title", notes: "member notes", due_date: "2026-12-20", recurrence_days: "2", recurrence_from: "completion" }, { referer: ORIGIN + "/list/" });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT title FROM tasks_task WHERE id = ?", made.id)).title, "Member title");
	res = await form(`/board/tasks/${made.id}/panel/update/`, "owner", { due_date: "2026-13-01" });
	assert.equal(res.status, 422);
	assert.equal((await one("SELECT due_date FROM tasks_task WHERE id = ?", made.id)).due_date, "2026-12-20");
	res = await form(`/board/tasks/${made.id}/panel/update/`, "owner", { assignee: "9999" });
	assert.equal(res.status, 422);
	assert.equal((await one("SELECT assignee_id FROM tasks_task WHERE id = ?", made.id)).assignee_id, 5);
	res = await form(`/board/tasks/${made.id}/panel/update/`, "owner", { field_f12: "3" });
	assert.equal(res.status, 200);
	assert.ok(res.text.includes("waiting") || res.text.includes("reason") || res.text.includes("why"), "a person field that asks why shows the form error");
	assert.equal(JSON.parse((await one("SELECT field_values FROM tasks_task WHERE id = ?", made.id)).field_values).f12, 1);
	res = await form(`/board/tasks/${made.id}/panel/update/`, "viewer", { title: "Nope" });
	assert.equal(res.status, 403);
	res = await form(`/board/tasks/${made.id}/panel/update/`, "outsider", { title: "Nope" });
	assert.equal(res.status, 404);
	res = await form(`/board/tasks/999999/panel/update/`, "owner", { title: "Nope" });
	assert.equal(res.status, 404);
	console.log("PASS updating a task changes only the posted fields, keeps notes raw, and refuses bad input and roles");

	// Moving a task by status and by a field lane.
	res = await form(`/board/tasks/${made.id}/move/`, "owner", { new_status: "done", panel: "show" });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT status FROM tasks_task WHERE id = ?", made.id)).status, "done");
	res = await form(`/board/tasks/${made.id}/move/`, "member", { new_status: "todo" }, { referer: ORIGIN + "/list/" });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT status FROM tasks_task WHERE id = ?", made.id)).status, "todo");
	res = await form(`/board/tasks/${made.id}/move/`, "owner", { field_lane: "field:10:opt-normal", panel: "show" }, { referer: ORIGIN + "/board/" });
	assert.equal(res.status, 200);
	assert.equal(JSON.parse((await one("SELECT field_values FROM tasks_task WHERE id = ?", made.id)).field_values).f10, "opt-normal");
	res = await form(`/board/tasks/${made.id}/move/`, "owner", { new_status: "nope", panel: "show" });
	assert.equal(res.status, 422);
	res = await form(`/board/tasks/${made.id}/move/`, "viewer", { new_status: "done", panel: "show" });
	assert.equal(res.status, 403);
	res = await form(`/board/tasks/${made.id}/move/`, "outsider", { new_status: "done", panel: "show" });
	assert.equal(res.status, 404);
	res = await form(`/board/tasks/${made.id}/move/`, "owner", { field_lane: "field:999:yes", panel: "show" });
	assert.equal(res.status, 404);
	console.log("PASS moving a task by status or field lane checks the value and write role");

	// Moving a task to a project or workspace.
	res = await form("/board/tasks/114/workspace/", "owner", { destination: "project:32" });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT project_id FROM tasks_task WHERE id = 114")).project_id, 32);
	res = await form("/board/tasks/114/workspace/", "owner", { destination: "inbox:14" }, { referer: ORIGIN + "/my-work/" });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT project_id FROM tasks_task WHERE id = 114")).project_id, null);
	res = await form("/board/tasks/118/workspace/", "owner", { destination: "inbox:10" }, { referer: ORIGIN + "/list/" });
	assert.equal(res.status, 200);
	const movedOut = await one("SELECT workspace_id, project_id FROM tasks_task WHERE id = 118");
	assert.equal(movedOut.workspace_id, 10);
	assert.equal(movedOut.project_id, null);
	res = await form("/board/tasks/111/workspace/", "member", { destination: "inbox:10" });
	assert.equal(res.status, 404);
	res = await form("/board/tasks/111/workspace/", "owner", { destination: "inbox:15" });
	assert.equal(res.status, 403);
	res = await form("/board/tasks/111/workspace/", "viewer", { destination: "inbox:10" });
	assert.equal(res.status, 403);
	res = await form("/board/tasks/111/workspace/", "outsider", { destination: "inbox:10" });
	assert.equal(res.status, 404);
	res = await form("/board/tasks/111/workspace/", "owner", { destination: "project:9999" });
	assert.ok([400, 404].includes(res.status));
	res = await form("/board/tasks/111/workspace/", "owner", { destination: "nope:1" });
	assert.ok([400, 404].includes(res.status));
	assert.equal((await one("SELECT workspace_id FROM tasks_task WHERE id = 111")).workspace_id, 14);
	console.log("PASS moving a task between projects and workspaces follows destinations and roles");

	// Dependencies: add, duplicate, self, loop, remove, titles, roles.
	const depCount = (await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = ? AND blocker_id = 111", made.id)).n;
	res = await form(`/board/tasks/${made.id}/dependencies/`, "owner", { op: "add", direction: "blocked_by", task: "#111" });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = ? AND blocker_id = 111", made.id)).n, depCount + 1);
	res = await form(`/board/tasks/${made.id}/dependencies/`, "owner", { op: "add", direction: "blocked_by", task: "111" });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = ? AND blocker_id = 111", made.id)).n, depCount + 1);
	assert.ok(res.text.includes("already blocks"));
	res = await form(`/board/tasks/${made.id}/dependencies/`, "owner", { op: "add", direction: "blocked_by", task: `#${made.id}` });
	assert.equal(res.status, 200);
	assert.ok(res.text.includes("can't block itself"));
	res = await form(`/board/tasks/111/dependencies/`, "owner", { op: "add", direction: "blocked_by", task: `#${made.id}` });
	assert.equal(res.status, 200);
	assert.ok(res.text.includes("loop"));
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = 111 AND blocker_id = ?", made.id)).n, 0);
	res = await form(`/board/tasks/${made.id}/dependencies/`, "owner", { op: "add", direction: "sideways", task: "111" });
	assert.equal(res.status, 200);
	assert.ok(res.text.includes("blocked_by"));
	res = await form(`/board/tasks/${made.id}/dependencies/`, "owner", { op: "remove", direction: "blocked_by", task: "111" });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = ? AND blocker_id = 111", made.id)).n, depCount);
	res = await form(`/board/tasks/${made.id}/dependencies/`, "owner", { op: "add", direction: "blocks", task: "Overdue task" });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = 112 AND blocker_id = ?", made.id)).n, 1);
	res = await form(`/board/tasks/${made.id}/dependencies/`, "owner", { op: "remove", direction: "blocks", task: "Overdue task" });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = 112 AND blocker_id = ?", made.id)).n, 0);
	res = await form(`/board/tasks/${made.id}/dependencies/`, "viewer", { op: "add", direction: "blocked_by", task: "111" });
	assert.equal(res.status, 403);
	res = await form(`/board/tasks/${made.id}/dependencies/`, "outsider", { op: "add", direction: "blocked_by", task: "111" });
	assert.equal(res.status, 404);
	console.log("PASS dependencies add and remove by number or title, and refuse duplicates, loops, self links and roles");

	// Comments: create, validation, delete by author/admin, and roles.
	const commentCount = (await one("SELECT COUNT(*) AS n FROM tasks_taskcomment WHERE task_id = ?", made.id)).n;
	res = await form(`/board/tasks/${made.id}/comments/`, "owner", { body: "  A comment  " });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT body FROM tasks_taskcomment WHERE task_id = ? ORDER BY id DESC LIMIT 1", made.id)).body, "A comment");
	const createdComment = await one("SELECT id FROM tasks_taskcomment WHERE task_id = ? ORDER BY id DESC LIMIT 1", made.id);
	res = await form(`/board/tasks/${made.id}/comments/`, "owner", { body: "   " });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskcomment WHERE task_id = ?", made.id)).n, commentCount + 1);
	res = await form(`/board/tasks/${made.id}/comments/`, "viewer", { body: "Nope" });
	assert.equal(res.status, 403);
	res = await form(`/board/tasks/${made.id}/comments/`, "outsider", { body: "Nope" });
	assert.equal(res.status, 404);
	res = await form(`/board/tasks/${made.id}/comments/99999/delete/`, "owner");
	assert.equal(res.status, 404);
	res = await form(`/board/tasks/111/comments/600/delete/`, "owner");
	assert.equal(res.status, 404);
	res = await form(`/board/tasks/100/comments/600/delete/`, "viewer");
	assert.equal(res.status, 403);
	res = await form(`/board/tasks/100/comments/600/delete/`, "agent");
	assert.equal(res.status, 403);
	res = await form(`/board/tasks/100/comments/600/delete/`, "member");
	assert.equal(res.status, 200);
	assert.equal(await one("SELECT id FROM tasks_taskcomment WHERE id = 600"), null);
	res = await form(`/board/tasks/${made.id}/comments/${createdComment.id}/delete/`, "owner");
	assert.equal(res.status, 200);
	assert.equal(await one("SELECT id FROM tasks_taskcomment WHERE id = ?", createdComment.id), null);
	console.log("PASS comments trim their body, refuse empty ones and non-writers, and only the author or an owner deletes them");

	// Attachments: start, finish, download, delete, permissions and the delete queue.
	res = await json("/tasks/100/attachments/start/", "owner", { filename: "a.txt", content_type: "text/plain", size: 5 });
	assert.equal(res.status, 201);
	const started = JSON.parse(res.text);
	assert.ok(started.file_id);
	assert.equal(started.upload_method, "PUT");
	res = await json("/tasks/100/attachments/start/", "viewer", { filename: "a.txt", content_type: "text/plain", size: 5 });
	assert.equal(res.status, 403);
	res = await json("/tasks/100/attachments/start/", "outsider", { filename: "a.txt", content_type: "text/plain", size: 5 });
	assert.equal(res.status, 404);
	res = await json("/tasks/999999/attachments/start/", "owner", { filename: "a.txt", content_type: "text/plain", size: 5 });
	assert.equal(res.status, 404);
	res = await json("/tasks/100/attachments/start/", "owner", { filename: "a.zip", content_type: "application/zip", size: 3 });
	assert.equal(res.status, 415);
	res = await form("/tasks/100/attachments/finish/", "owner", { file_id: started.file_id });
	assert.equal(res.status, 200);
	const newAtt = await one("SELECT * FROM attachments_attachment WHERE file_id = ?", started.file_id);
	assert.ok(newAtt);
	assert.equal(newAtt.task_id, 100);
	assert.equal(newAtt.original_name, "a.txt");
	res = await form("/tasks/100/attachments/finish/", "owner", { file_id: started.file_id });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT COUNT(*) AS n FROM attachments_attachment WHERE file_id = ?", started.file_id)).n, 1);
	res = await form("/tasks/100/attachments/finish/", "viewer", { file_id: started.file_id });
	assert.equal(res.status, 403);
	res = await form("/tasks/100/attachments/finish/", "owner", { file_id: "nope" });
	assert.equal(res.status, 200);
	res = await send("GET", "/tasks/100/attachments/500/", { who: "owner" });
	assert.equal(res.status, 302);
	assert.match(res.headers.get("location") ?? "", /^https:\/\/download\.test\/11111111-1111-4111-8111-111111111111/);
	res = await send("GET", "/tasks/100/attachments/500/", { who: "outsider" });
	assert.equal(res.status, 404);
	res = await send("GET", "/tasks/111/attachments/500/", { who: "owner" });
	assert.equal(res.status, 404);
	res = await send("GET", "/tasks/100/attachments/500/", { who: "" });
	assert.equal(res.status, 302);
	res = await send("GET", "/tasks/100/attachments/500", { who: "owner" });
	assert.equal(res.status, 301);
	assert.match(res.headers.get("location") ?? "", /^\/tasks\/100\/attachments\/500\/$/);
	res = await form("/tasks/100/attachments/500/delete/", "member");
	assert.equal(res.status, 403);
	res = await form("/tasks/100/attachments/500/delete/", "viewer");
	assert.equal(res.status, 403);
	res = await form("/tasks/100/attachments/500/delete/", "outsider");
	assert.equal(res.status, 404);
	res = await form("/tasks/100/attachments/500/delete/", "owner");
	assert.equal(res.status, 200);
	assert.equal(await one("SELECT id FROM attachments_attachment WHERE id = 500"), null);
	assert.equal((await one("SELECT COUNT(*) AS n FROM attachments_pendingdeletion WHERE kind = 'file' AND target = '11111111-1111-4111-8111-111111111111'")).n, 1);
	res = await send("GET", "/tasks/100/attachments/500/", { who: "owner" });
	assert.equal(res.status, 404);
	// A comment can finish and hold a file, and a task delete queues all its files.
	res = await json("/tasks/100/attachments/start/", "owner", { filename: "comment.txt", content_type: "text/plain", size: 4 });
	assert.equal(res.status, 201);
	const commentFile = JSON.parse(res.text).file_id;
	res = await form("/board/tasks/100/comments/", "owner", { body: "With a file", file_ids: commentFile });
	assert.equal(res.status, 200);
	const commentAtt = await one("SELECT * FROM attachments_attachment WHERE file_id = ?", commentFile);
	assert.ok(commentAtt && commentAtt.comment_id);
	console.log("PASS attachment start, finish, download and delete check their rights and queue deleted files");

	// Deleting tasks.
	res = await form("/board/tasks/100/delete/", "viewer");
	assert.equal(res.status, 403);
	res = await form("/board/tasks/100/delete/", "outsider");
	assert.equal(res.status, 404);
	res = await form("/board/tasks/999999/delete/", "owner");
	assert.equal(res.status, 404);
	res = await form("/board/tasks/113/delete/", "owner", {}, { referer: ORIGIN + "/my-work/" });
	assert.equal(res.status, 200);
	assert.equal(await one("SELECT id FROM tasks_task WHERE id = 113"), null);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskactivity WHERE task_pk = 113 AND action = 'deleted'")).n, 1);
	res = await form("/board/tasks/100/delete/", "owner");
	assert.equal(res.status, 200);
	assert.equal(await one("SELECT id FROM tasks_task WHERE id = 100"), null);
	assert.equal((await one("SELECT COUNT(*) AS n FROM attachments_attachment WHERE task_id = 100")).n, 0);
	assert.ok((await one("SELECT COUNT(*) AS n FROM attachments_pendingdeletion WHERE target = '22222222-2222-4222-8222-222222222222'")).n >= 1);
	console.log("PASS deleting a task checks the write role, removes it, records history and queues its files");

	// Races: an update, a move, a link and a delete start over or write nothing.
	const raceId = (await one("SELECT id FROM tasks_task WHERE title = 'Outsider makes'")).id;
	res = await form(`/board/tasks/${raceId}/panel/update/`, "outsider", { title: "Race target" });
	assert.equal(res.status, 200);
	const bumpTask = `UPDATE tasks_task SET revision = revision + 1 WHERE id = ${raceId}`;
	const activityOf = async () => (await one("SELECT COUNT(*) AS n FROM tasks_taskactivity WHERE task_pk = ?", raceId)).n;
	let h0 = await activityOf();
	res = await form(`/board/tasks/${raceId}/panel/update/`, "outsider", { title: "Never written" }, { "x-meanwhile": bumpTask, "x-meanwhile-times": "9" });
	assert.equal(res.status, 503);
	assert.equal(res.headers.get("retry-after"), "30");
	assert.equal((await one("SELECT title FROM tasks_task WHERE id = ?", raceId)).title, "Race target");
	assert.equal(await activityOf(), h0);
	res = await form(`/board/tasks/${raceId}/panel/update/`, "outsider", { title: "Written once" }, { "x-meanwhile": bumpTask });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT title FROM tasks_task WHERE id = ?", raceId)).title, "Written once");
	assert.equal(await activityOf(), h0 + 1);
	console.log("PASS an update changed under it starts over or writes nothing");

	const statusBefore = (await one("SELECT status FROM tasks_task WHERE id = ?", raceId)).status;
	res = await form(`/board/tasks/${raceId}/move/`, "outsider", { new_status: "done", panel: "show" }, { "x-meanwhile": bumpTask, "x-meanwhile-times": "9" });
	assert.equal(res.status, 503);
	assert.equal((await one("SELECT status FROM tasks_task WHERE id = ?", raceId)).status, statusBefore);
	res = await form(`/board/tasks/${raceId}/move/`, "outsider", { new_status: "done", panel: "show" }, { "x-meanwhile": bumpTask });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT status FROM tasks_task WHERE id = ?", raceId)).status, "done");
	console.log("PASS a move changed under it starts over or writes nothing");

	res = await form("/board/tasks/111/dependencies/", "owner", { op: "add", direction: "blocked_by", task: "#112" }, { "x-meanwhile": "UPDATE workspaces_workspace SET revision = revision + 1 WHERE id = 14", "x-meanwhile-times": "9" });
	assert.equal(res.status, 503);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = 111 AND blocker_id = 112")).n, 0);
	res = await form("/board/tasks/111/dependencies/", "owner", { op: "add", direction: "blocked_by", task: "#112" }, { "x-meanwhile": "UPDATE workspaces_workspace SET revision = revision + 1 WHERE id = 14" });
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = 111 AND blocker_id = 112")).n, 1);
	console.log("PASS a link changed under its workspace starts over or writes nothing");

	res = await form(`/board/tasks/${raceId}/delete/`, "outsider", {}, { "x-meanwhile": bumpTask, "x-meanwhile-times": "9" });
	assert.equal(res.status, 503);
	assert.ok(await one("SELECT id FROM tasks_task WHERE id = ?", raceId));
	res = await form(`/board/tasks/${raceId}/delete/`, "outsider", {}, { "x-meanwhile": bumpTask });
	assert.equal(res.status, 200);
	assert.equal(await one("SELECT id FROM tasks_task WHERE id = ?", raceId), null);
	console.log("PASS a delete changed under it starts over or writes nothing");
} finally {
	await mf.dispose();
	server.close();
}
