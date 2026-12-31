// The REST API on D1: what protects somebody, what a repeated request does, and each flow once.
import assert from "node:assert/strict";
import fs from "node:fs";
import crypto from "node:crypto";
import { startD1, statementsOf } from "../d1.mjs";

const ORIGIN = "https://todo.crowder.cloud", NOW = 1793519100;
const fixture = fs.readFileSync(new URL("../browser/fixture.sql", import.meta.url), "utf8");
const { publicKey, privateKey } = crypto.generateKeyPairSync("rsa", { modulusLength: 2048 });
const jwk = { ...publicKey.export({ format: "jwk" }), use: "sig", alg: "RS256", kid: "test-key" };
const b64 = (x) => Buffer.from(x).toString("base64url");
function idToken(claims) {
	const head = b64(JSON.stringify({ alg: "RS256", typ: "JWT", kid: "test-key" }));
	const body = b64(JSON.stringify({ iss: "https://accounts.google.com", aud: "test-client", iat: NOW, exp: NOW + 3600, sub: "sub-" + (claims.email ?? ""), ...claims }));
	const sig = crypto.sign("RSA-SHA256", Buffer.from(`${head}.${body}`), privateKey).toString("base64url");
	return `${head}.${body}.${sig}`;
}
const env = { VTODO_PUBLIC_URL: ORIGIN, TIME_ZONE: "UTC", SECRET_KEY: "check-secret", GOOGLE_CLIENT_ID: "test-client" };
const outside = async (request) => {
	const url = new URL(request.url);
	if (url.hostname === "www.googleapis.com" && url.pathname === "/oauth2/v3/certs") return new Response(JSON.stringify({ keys: [jwk] }), { headers: { "content-type": "application/json" } });
	return new Response("offline", { status: 503 });
};
const { mf, db } = await startD1({ env, rows: statementsOf(fixture), outside });
const one = (sql, ...args) => db.prepare(sql).bind(...args).first();
const all = async (sql, ...args) => (await db.prepare(sql).bind(...args).all()).results;
const tok = (who) => `Token ${`token-${who}-`.padEnd(40, "a")}`;
async function call(method, path, { who = "", token = "", cookie = "", body, headers = {} } = {}) {
	const h = { origin: ORIGIN, "x-vtodo-now": String(NOW), "sec-fetch-site": "same-origin", ...headers };
	if (token) h.authorization = token === true && who ? tok(who) : token;
	else if (who) h.authorization = tok(who);
	if (cookie) h.cookie = cookie;
	let sent;
	if (body !== undefined) {
		if (typeof body === "string") sent = body;
		else { sent = JSON.stringify(body); h["content-type"] ??= "application/json"; }
		if (h["content-type"] === undefined && typeof body === "string") h["content-type"] = "application/json";
	}
	const res = await mf.dispatchFetch(ORIGIN + path, { method, headers: h, body: sent, redirect: "manual" });
	const text = await res.text();
	let json = null; try { json = JSON.parse(text); } catch {}
	return { status: res.status, text, json, headers: res.headers };
}
function bodyHas(text, pieces) { for (const p of pieces) assert.ok(text.includes(p), `expected ${JSON.stringify(p)} in ${text.slice(0, 300)}`); }
async function checkRefusals() {
	const cases = [
		["no credential is refused", "GET", "/api/v1/tasks/", {}, 401, '{"detail":"Authentication credentials were not provided."}'],
		["an invalid token is refused by name", "GET", "/api/v1/me/", { token: "Token bad" }, 401, '{"detail":"Invalid token."}'],
		["an unknown address is refused before auth", "GET", "/api/v1/nope/", {}, 404, '{"detail":"Not found."}'],
		["another method is refused before auth", "POST", "/api/v1/agents/", {}, 405, '{"detail":"Method \\"POST\\" not allowed."}'],
		["a viewer cannot make a task", "POST", "/api/v1/tasks/", { who: "viewer", body: { title: "Nope" }, headers: { "x-workspace-id": "14" } }, 403, '{"detail":"You can\'t change this workspace."}'],
		["a viewer cannot change a task", "PATCH", "/api/v1/tasks/100/", { who: "viewer", body: { title: "Nope" }, headers: { "x-workspace-id": "14" } }, 403, '{"detail":"You can\'t change this workspace."}'],
		["a viewer cannot delete a task", "DELETE", "/api/v1/tasks/100/", { who: "viewer", headers: { "x-workspace-id": "14" } }, 403, '{"detail":"You can\'t change this workspace."}'],
		["a viewer cannot comment", "POST", "/api/v1/tasks/100/comments/", { who: "viewer", body: { body: "Nope" }, headers: { "x-workspace-id": "14" } }, 403, '{"detail":"You can\'t change this workspace."}'],
		["a viewer cannot link", "POST", "/api/v1/tasks/100/blocked-by/", { who: "viewer", body: { task: 101 }, headers: { "x-workspace-id": "14" } }, 403, '{"detail":"You can\'t change this workspace."}'],
		["a viewer cannot claim", "POST", "/api/v1/tasks/100/claim/", { who: "viewer", body: {}, headers: { "x-workspace-id": "14" } }, 403, '{"detail":"You can\'t change this workspace."}'],
		["a viewer cannot reorder", "POST", "/api/v1/tasks/reorder/", { who: "viewer", body: { order: [100] }, headers: { "x-workspace-id": "14" } }, 403, '{"detail":"You can\'t change this workspace."}'],
		["a viewer cannot move tasks out", "POST", "/api/v1/tasks/move-workspace/", { who: "viewer", body: { ids: [100], workspace: 10 }, headers: { "x-workspace-id": "14" } }, 403, '{"detail":"You can\'t change this workspace."}'],
		["a viewer cannot create a project", "POST", "/api/v1/projects/", { who: "viewer", body: { name: "Nope" }, headers: { "x-workspace-id": "14" } }, 403, '{"detail":"You can\'t change this workspace."}'],
		["a member cannot patch a status", "PATCH", "/api/v1/statuses/done/", { who: "member", headers: { "x-workspace-id": "14" }, body: { color: "#123456" } }, 403, '{"detail":"You can\'t change this workspace."}'],
		["an agent is not an owner there", "PATCH", "/api/v1/statuses/done/", { who: "agent", headers: { "x-workspace-id": "14" }, body: { color: "#123456" } }, 403, '{"detail":"You can\'t change this workspace."}'],
		["a member outside the workspace is refused", "GET", "/api/v1/tasks/", { who: "member", headers: { "x-workspace-id": "16" } }, 404, '{"detail":"No such workspace."}'],
		["an outsider is refused", "GET", "/api/v1/tasks/100/", { who: "outsider", headers: { "x-workspace-id": "14" } }, 404, '{"detail":"No such workspace."}'],
		["another workspace's task is not found", "GET", "/api/v1/tasks/500/", { who: "member", headers: { "x-workspace-id": "14" } }, 404, '{"detail":"No Task matches the given query."}'],
		["another workspace's task cannot be patched", "PATCH", "/api/v1/tasks/500/", { who: "member", headers: { "x-workspace-id": "14" }, body: { title: "Nope" } }, 404, '{"detail":"No Task matches the given query."}'],
		["a cross-site form with a session is refused", "POST", "/api/v1/tasks/", { cookie: "__Host-sessionid=browser-owner; sessionid=browser-owner", body: { title: "Nope" }, headers: { origin: "https://evil.example", "sec-fetch-site": "cross-site" } }, 403, '{"detail":"A browser\'s request has to come from a page of vTodo."}'],
		["a bad act-as is refused", "GET", "/api/v1/tasks/", { who: "owner", headers: { "x-vtodo-act-as": "x" }, body: undefined }, 400, '{"detail":"X-Vtodo-Act-As must be an agent\'s id."}'],
		["an agent cannot act as another agent", "GET", "/api/v1/tasks/", { who: "agent", headers: { "x-vtodo-act-as": "5" } }, 403, '{"detail":"An agent can\'t act as another agent."}'],
		["a bad task id is refused before asking who calls first", "GET", "/api/v1/tasks/0/", { token: "Token bad" }, 404, '{"detail":"No Task matches the given query."}'],
		["a zero task id is not a task", "GET", "/api/v1/tasks/0/", { who: "owner" }, 404, '{"detail":"No Task matches the given query."}'],
		["a non-numeric task id is not found", "GET", "/api/v1/tasks/abc/", { who: "owner" }, 404, '{"detail":"Not found."}'],
		["a bad task id on another method is refused before asking first", "PUT", "/api/v1/tasks/0/", { token: "Token bad" }, 404, '{"detail":"No Task matches the given query."}'],
		["a bad task id on another method has no task", "PUT", "/api/v1/tasks/0/", { who: "owner" }, 404, '{"detail":"No Task matches the given query."}'],
		["a bad activity task id is not found", "GET", "/api/v1/tasks/0/activity/", { who: "owner" }, 404, '{"detail":"Not found."}'],
		["a zero comment id has no comment", "DELETE", "/api/v1/comments/0/", { who: "owner" }, 404, '{"detail":"No TaskComment matches the given query."}'],
		["a comment id that isn't a number is not found", "DELETE", "/api/v1/comments/abc/", { who: "owner" }, 404, '{"detail":"Not found."}'],
		["a project id that isn't a number is not found", "GET", "/api/v1/projects/abc/", { who: "owner" }, 404, '{"detail":"Not found."}'],
		["a zero project id has no project", "GET", "/api/v1/projects/0/", { who: "owner" }, 404, '{"detail":"No Project matches the given query."}'],
		["a zero link target is not a task", "DELETE", "/api/v1/tasks/100/blocked-by/0/", { who: "owner", headers: { "x-workspace-id": "14" } }, 400, '{"task":["No task #0 in this workspace."]}'],
		["a non-numeric link target is not found", "DELETE", "/api/v1/tasks/100/blocked-by/abc/", { who: "owner", headers: { "x-workspace-id": "14" } }, 404, '{"detail":"Not found."}'],
		["the wrong method names what is allowed", "PATCH", "/api/v1/agents/", { who: "owner" }, 405, '{"detail":"Method \\"PATCH\\" not allowed."}'],
	];
	for (const [name, method, path, opts, status, detail] of cases) {
		const r = await call(method, path, opts);
		assert.equal(r.status, status, `${name}: ${r.text}`);
		assert.equal(r.text, detail, `${name}: ${r.text}`);
		if (status === 405) assert.ok(r.headers.get("allow"));
		console.log("PASS", name);
	}
	// A member of a workspace can read it, and a viewer may read but not write.
	const list = await call("GET", "/api/v1/tasks/", { who: "viewer", headers: { "x-workspace-id": "14" } });
	assert.equal(list.status, 200);
	assert.ok(Array.isArray(list.json) && list.json.length > 0);
	console.log("PASS a viewer can still read the task list");
}

async function checkReceiptsAndRaces() {
	const before = await one("SELECT COUNT(*) AS n FROM request_receipts");
	const refused = await call("POST", "/api/v1/tasks/", { who: "owner", headers: { "x-workspace-id": "14", "idempotency-key": "refuse-1" }, body: { title: "" } });
	assert.equal(refused.status, 400);
	assert.equal(refused.text, '{"title":["This field may not be blank."]}');
	assert.equal((await one("SELECT COUNT(*) AS n FROM request_receipts")).n, before.n, "a refusal leaves no receipt");
	console.log("PASS a refusal is not kept as a receipt");

	// The same key and body at once: one task, both get its answer.
	const headers = { "x-workspace-id": "14", "idempotency-key": "at-once-1" };
	const [a, b] = await Promise.all([
		call("POST", "/api/v1/tasks/", { who: "owner", headers, body: { title: "At once" } }),
		call("POST", "/api/v1/tasks/", { who: "owner", headers, body: { title: "At once" } }),
	]);
	assert.equal(a.status, 201); assert.equal(b.status, 201);
	assert.equal(a.text, b.text);
	assert.equal((await all("SELECT id FROM tasks_task WHERE title = 'At once'")).length, 1);
	assert.equal((await one("SELECT COUNT(*) AS n FROM request_receipts")).n, before.n + 1);
	console.log("PASS the same request twice at once writes once and gets one answer");

	const other = await call("POST", "/api/v1/tasks/", { who: "owner", headers, body: { title: "At once other" } });
	assert.equal(other.status, 201);
	assert.notEqual(other.json.id, a.json.id);
	assert.equal((await all("SELECT id FROM tasks_task WHERE title LIKE 'At once%'")).length, 2);
	console.log("PASS another body with the same key is another request");

	// A change that is read old starts over; if it keeps changing, it writes nothing.
	const made = await call("POST", "/api/v1/tasks/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { title: "Race task" } });
	assert.equal(made.status, 201);
	const id = made.json.id;
	const bump = `UPDATE tasks_task SET revision = revision + 1 WHERE id = ${id}`;
	const history = async () => (await one("SELECT COUNT(*) AS n FROM tasks_taskactivity WHERE task_pk = ?", id)).n;
	const h0 = await history();
	const busy = await call("PATCH", `/api/v1/tasks/${id}/`, { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bump, "x-meanwhile-times": "9" }, body: { title: "Never written" } });
	assert.equal(busy.status, 503);
	assert.equal((await one("SELECT title FROM tasks_task WHERE id = ?", id)).title, "Race task");
	assert.equal(await history(), h0);
	const once = await call("PATCH", `/api/v1/tasks/${id}/`, { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bump }, body: { title: "Written once" } });
	assert.equal(once.status, 200);
	assert.equal(once.json.title, "Written once");
	assert.equal(await history(), h0 + 1);
	console.log("PASS a task edited under it starts over or writes nothing");

	// A link checks the workspace revision: a change under it starts over or writes nothing.
	const linkTarget = await call("POST", "/api/v1/tasks/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { title: "Race link target" } });
	assert.equal(linkTarget.status, 201);
	const linkId = linkTarget.json.id;
	const bumpSpace = "UPDATE workspaces_workspace SET revision = revision + 1 WHERE id = 14";
	const linkBusy = await call("POST", `/api/v1/tasks/${id}/blocked-by/`, { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bumpSpace, "x-meanwhile-times": "9" }, body: { task: linkId } });
	assert.equal(linkBusy.status, 503);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = ? AND blocker_id = ?", id, linkId)).n, 0);
	const linkOnce = await call("POST", `/api/v1/tasks/${id}/blocked-by/`, { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bumpSpace }, body: { task: linkId } });
	assert.equal(linkOnce.status, 201);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = ? AND blocker_id = ?", id, linkId)).n, 1);
	console.log("PASS a link written under a workspace change starts over or writes nothing");

	// Comments and their deletion check the task revision.
	const commentsBefore = (await one("SELECT COUNT(*) AS n FROM tasks_taskcomment WHERE task_id = ?", id)).n;
	const commentBusy = await call("POST", `/api/v1/tasks/${id}/comments/`, { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bump, "x-meanwhile-times": "9" }, body: { body: "Never kept" } });
	assert.equal(commentBusy.status, 503);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskcomment WHERE task_id = ?", id)).n, commentsBefore);
	const commentOnce = await call("POST", `/api/v1/tasks/${id}/comments/`, { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bump }, body: { body: "Kept once" } });
	assert.equal(commentOnce.status, 201);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskcomment WHERE task_id = ?", id)).n, commentsBefore + 1);
	const commentId = commentOnce.json.id;
	const deleteBusy = await call("DELETE", `/api/v1/comments/${commentId}/`, { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bump, "x-meanwhile-times": "9" } });
	assert.equal(deleteBusy.status, 503);
	assert.equal((await one("SELECT id FROM tasks_taskcomment WHERE id = ?", commentId)).id, commentId);
	const deleteOnce = await call("DELETE", `/api/v1/comments/${commentId}/`, { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bump } });
	assert.equal(deleteOnce.status, 204);
	assert.equal(await one("SELECT id FROM tasks_taskcomment WHERE id = ?", commentId), null);
	console.log("PASS a comment and its deletion check the task's revision");

	// Creating a task and changing project, assignee or custom fields check the workspace revision.
	const title = "Race space create";
	const createBusy = await call("POST", "/api/v1/tasks/", { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bumpSpace, "x-meanwhile-times": "9" }, body: { title } });
	assert.equal(createBusy.status, 503);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_task WHERE title = ?", title)).n, 0);
	const createOnce = await call("POST", "/api/v1/tasks/", { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bumpSpace }, body: { title } });
	assert.equal(createOnce.status, 201);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_task WHERE title = ?", title)).n, 1);
	const spaceTask = createOnce.json.id;
	const spaceBusy = await call("PATCH", `/api/v1/tasks/${spaceTask}/`, { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bumpSpace, "x-meanwhile-times": "9" }, body: { project: 32 } });
	assert.equal(spaceBusy.status, 503);
	assert.equal((await one("SELECT project_id FROM tasks_task WHERE id = ?", spaceTask)).project_id, null);
	const spaceOnce = await call("PATCH", `/api/v1/tasks/${spaceTask}/`, { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bumpSpace }, body: { project: 32 } });
	assert.equal(spaceOnce.status, 200);
	assert.equal((await one("SELECT project_id FROM tasks_task WHERE id = ?", spaceTask)).project_id, 32);
	const customBusy = await call("PATCH", `/api/v1/tasks/${spaceTask}/`, { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bumpSpace, "x-meanwhile-times": "9" }, body: { custom_fields: { Priority: "Critical" } } });
	assert.equal(customBusy.status, 503);
	assert.equal((await one("SELECT field_values FROM tasks_task WHERE id = ?", spaceTask)).field_values, "{}");
	const assigneeBusy = await call("PATCH", `/api/v1/tasks/${spaceTask}/`, { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bumpSpace, "x-meanwhile-times": "9" }, body: { assignee: 2 } });
	assert.equal(assigneeBusy.status, 503);
	assert.equal((await one("SELECT assignee_id FROM tasks_task WHERE id = ?", spaceTask)).assignee_id, null);
	const plainEdit = await call("PATCH", `/api/v1/tasks/${spaceTask}/`, { who: "owner", headers: { "x-workspace-id": "14", "x-meanwhile": bumpSpace }, body: { notes: "Only my own fields" } });
	assert.equal(plainEdit.status, 200);
	assert.equal(plainEdit.json.notes, "Only my own fields");
	console.log("PASS task creation and space-reading edits check the workspace revision; a plain edit does not");

	// Two claims at once by two people: one wins.
	await db.prepare("UPDATE tasks_task SET claimed_by_id = NULL, claim_expires_at = NULL WHERE id = ?").bind(id).run();
	const [c1, c2] = await Promise.all([
		call("POST", `/api/v1/tasks/${id}/claim/`, { who: "owner", headers: { "x-workspace-id": "14" }, body: { lease_seconds: 60 } }),
		call("POST", `/api/v1/tasks/${id}/claim/`, { who: "member", headers: { "x-workspace-id": "14" }, body: { lease_seconds: 60 } }),
	]);
	assert.deepEqual([c1.status, c2.status].sort(), [200, 409]);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskactivity WHERE task_pk = ? AND action = 'claimed'", id)).n, 1);
	console.log("PASS two people claiming a task at once leave one holder");

	// The same keyed change at once: one change, both get the same answer.
	const holdBefore = await history();
	const patchKey = { "x-workspace-id": "14", "idempotency-key": "patch-at-once" };
	const [p1, p2] = await Promise.all([
		call("PATCH", `/api/v1/tasks/${id}/`, { who: "owner", headers: patchKey, body: { notes: "Both see this" } }),
		call("PATCH", `/api/v1/tasks/${id}/`, { who: "owner", headers: patchKey, body: { notes: "Both see this" } }),
	]);
	assert.equal(p1.status, 200); assert.equal(p2.status, 200);
	assert.equal(p1.text, p2.text);
	assert.equal(await history(), holdBefore + 1);
	assert.equal((await one("SELECT COUNT(*) AS n FROM vtodo_sure")).n, 0);
	console.log("PASS the same keyed change twice at once writes once");
}

async function checkFlows() {
	// Every read flow.
	const reads = [
		["me", "/api/v1/me/", "owner"], ["whoami", "/api/v1/mcp/whoami/", "Bearer owner-at-1"], ["root", "/api/v1/", "owner"], ["agents", "/api/v1/agents/", "owner"],
		["workspaces", "/api/v1/workspaces/", "owner"], ["assignees", "/api/v1/assignees/", "owner"], ["fields", "/api/v1/fields/", "owner"],
		["statuses", "/api/v1/statuses/", "owner"], ["status", "/api/v1/statuses/done/", "owner"], ["projects", "/api/v1/projects/", "owner"],
		["project", "/api/v1/projects/30/", "owner"], ["tasks", "/api/v1/tasks/", "owner"], ["task", "/api/v1/tasks/100/", "owner"],
		["activity", "/api/v1/tasks/100/activity/", "owner"], ["comments", "/api/v1/tasks/100/comments/", "owner"],
		["blocked-by", "/api/v1/tasks/109/blocked-by/", "owner"], ["blocks", "/api/v1/tasks/100/blocks/", "owner"],
	];
	for (const [name, path, auth] of reads) {
		const r = await call("GET", path, { who: auth === "Bearer owner-at-1" ? "" : auth, token: auth === "Bearer owner-at-1" ? auth : "", headers: { "x-workspace-id": "14" } });
		assert.equal(r.status, 200, `${name}: ${r.text}`);
		console.log("PASS reads", name);
	}
	for (const path of ["/api/schema/", "/api/docs/", "/api/redoc/"]) {
		const r = await call("GET", path);
		assert.ok([200, 302, 303].includes(r.status), `${path}: ${r.status}`);
		console.log("PASS docs", path);
	}

	// Task create, read, edit, comment, activity, delete.
	const state = {};
	const steps = [
		["create task", "POST", "/api/v1/tasks/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { title: "Flow task", notes: " start ", status: "todo", due_date: "2026-12-24", due_time: "09:30", duration_minutes: 45, tags: ["home"], project: 30, assignee: 2, custom_fields: { Priority: "Normal" }, field_reasons: { Priority: "because" } } }, 201, (r) => { state.task = r.json.id; assert.equal(r.json.title, "Flow task"); assert.equal(r.json.project, 30); assert.equal(r.json.assignee, 2); assert.equal(r.json.custom_fields.Priority, "Normal"); }],
		["read task", "GET", () => `/api/v1/tasks/${state.task}/`, { who: "member", headers: { "x-workspace-id": "14" } }, 200, (r) => assert.equal(r.json.id, state.task)],
		["edit task", "PATCH", () => `/api/v1/tasks/${state.task}/`, { who: "owner", headers: { "x-workspace-id": "14" }, body: { title: "Flow edited", status: "in_progress", assignee: null, project: 32, custom_fields: { Priority: "Critical" }, field_reasons: { Priority: "now urgent" } } }, 200, (r) => { assert.equal(r.json.title, "Flow edited"); assert.equal(r.json.status, "in_progress"); assert.equal(r.json.assignee, null); assert.equal(r.json.project, 32); assert.equal(r.json.custom_fields.Priority, "Critical"); }],
		["comment", "POST", () => `/api/v1/tasks/${state.task}/comments/`, { who: "member", headers: { "x-workspace-id": "14" }, body: { body: " A comment " } }, 201, (r) => { state.comment = r.json.id; assert.equal(r.json.body, "A comment"); }],
		["list comments", "GET", () => `/api/v1/tasks/${state.task}/comments/`, { who: "owner", headers: { "x-workspace-id": "14" } }, 200, (r) => assert.ok(r.json.some((c) => c.id === state.comment))],
		["delete comment", "DELETE", () => `/api/v1/comments/${state.comment}/`, { who: "member", headers: { "x-workspace-id": "14" } }, 204, null],
		["activity", "GET", () => `/api/v1/tasks/${state.task}/activity/`, { who: "owner", headers: { "x-workspace-id": "14" } }, 200, (r) => assert.ok(r.json.some((a) => a.action === "commented") && r.json.some((a) => a.action === "updated"))],
		["delete task", "DELETE", () => `/api/v1/tasks/${state.task}/`, { who: "owner", headers: { "x-workspace-id": "14" } }, 204, null],
		["deleted task is gone", "GET", () => `/api/v1/tasks/${state.task}/`, { who: "owner", headers: { "x-workspace-id": "14" } }, 404, null],
	];
	for (const [name, method, path, opts, status, check] of steps) {
		const r = await call(method, typeof path === "function" ? path() : path, opts);
		assert.equal(r.status, status, `${name}: ${r.text}`);
		if (check) check(r);
		console.log("PASS flow", name);
	}

	// Move a status, with a repeating task's next copy.
	const made = await call("POST", "/api/v1/tasks/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { title: "Repeat flow", due_date: "2026-12-01", recurrence_days: 7, recurrence_from: "due_date" } });
	assert.equal(made.status, 201);
	const moved = await call("POST", `/api/v1/tasks/${made.json.id}/move/`, { who: "owner", headers: { "x-workspace-id": "14" }, body: { new_status: "done" } });
	assert.equal(moved.status, 200, moved.text);
	assert.equal(moved.json.status, "done");
	const copy = await one("SELECT id, status, due_date FROM tasks_task WHERE title = 'Repeat flow' AND id <> ?", made.json.id);
	assert.deepEqual({ status: copy.status, due_date: copy.due_date }, { status: "backlog", due_date: "2026-12-08" });
	const badMove = await call("POST", `/api/v1/tasks/${made.json.id}/move/`, { who: "owner", headers: { "x-workspace-id": "14" }, body: { new_status: "nope" } });
	assert.equal(badMove.status, 422);
	assert.equal(badMove.text, '{"detail":"Invalid status slug."}');
	console.log("PASS moving a task and making the next copy");

	// Reorder and claim/release/claim-next.
	const reordered = await call("POST", "/api/v1/tasks/reorder/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { order: [110, 109] } });
	assert.equal(reordered.status, 204);
	assert.deepEqual(await all("SELECT id, \"order\" FROM tasks_task WHERE id IN (109, 110) ORDER BY id"), [{ id: 109, order: 1 }, { id: 110, order: 0 }]);
	await db.prepare("UPDATE tasks_task SET assignee_id = NULL WHERE id = 107").run();
	const claimTask = await call("POST", "/api/v1/tasks/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { title: "Claim me", assignee: 5 } });
	assert.equal(claimTask.status, 201);
	const next = await call("POST", "/api/v1/tasks/claim-next/", { who: "agent", headers: { "x-workspace-id": "14" }, body: { lease_seconds: 60 } });
	assert.equal(next.status, 200, next.text);
	assert.equal(next.json.id, claimTask.json.id);
	assert.equal(next.json.claimed_by, 5);
	const conflict = await call("POST", `/api/v1/tasks/${claimTask.json.id}/claim/`, { who: "owner", headers: { "x-workspace-id": "14" }, body: { lease_seconds: 60 } });
	assert.equal(conflict.status, 409);
	assert.ok(conflict.json.detail.startsWith("Claimed by Aaron's Helper until "));
	assert.equal(conflict.json.claimed_by, 5);
	const agentReleaseOther = await call("POST", `/api/v1/tasks/${claimTask.json.id}/release/`, { who: "agent", headers: { "x-workspace-id": "14" }, body: {} });
	assert.equal(agentReleaseOther.status, 200);
	const released = await call("POST", `/api/v1/tasks/${claimTask.json.id}/release/`, { who: "owner", headers: { "x-workspace-id": "14" }, body: {} });
	assert.equal(released.status, 200);
	assert.equal(released.json.claimed_by, null);
	const claimed = await call("POST", `/api/v1/tasks/${claimTask.json.id}/claim/`, { who: "member", headers: { "x-workspace-id": "14" }, body: { lease_seconds: 60 } });
	assert.equal(claimed.status, 200);
	assert.equal(claimed.json.claimed_by, 2);
	const agentRelease = await call("POST", `/api/v1/tasks/${claimTask.json.id}/release/`, { who: "agent", headers: { "x-workspace-id": "14" }, body: {} });
	assert.equal(agentRelease.status, 409);
	console.log("PASS claiming, releasing and picking up the next task");

	// Links and dependency loops.
	const linkA = await call("POST", "/api/v1/tasks/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { title: "Link A" } });
	const linkB = await call("POST", "/api/v1/tasks/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { title: "Link B" } });
	const A = linkA.json.id, B = linkB.json.id;
	const linked = await call("POST", `/api/v1/tasks/${A}/blocked-by/`, { who: "owner", headers: { "x-workspace-id": "14" }, body: { task: B } });
	assert.equal(linked.status, 201);
	assert.ok(linked.json.blocked_by.some((x) => x.id === B));
	const listLinks = await call("GET", `/api/v1/tasks/${B}/blocks/`, { who: "owner", headers: { "x-workspace-id": "14" } });
	assert.ok(listLinks.json.some((x) => x.id === A));
	const loop = await call("POST", `/api/v1/tasks/${B}/blocked-by/`, { who: "owner", headers: { "x-workspace-id": "14" }, body: { task: A } });
	assert.equal(loop.status, 400);
	assert.ok(loop.json.detail.includes("would make a loop"));
	const self = await call("POST", `/api/v1/tasks/${A}/blocked-by/`, { who: "owner", headers: { "x-workspace-id": "14" }, body: { task: A } });
	assert.equal(self.status, 400);
	assert.equal(self.json.detail, "A task can't block itself.");
	const again = await call("POST", `/api/v1/tasks/${A}/blocked-by/`, { who: "owner", headers: { "x-workspace-id": "14" }, body: { task: B } });
	assert.equal(again.status, 400);
	assert.ok(again.json.detail.includes("already blocks"));
	const unlinked = await call("DELETE", `/api/v1/tasks/${A}/blocked-by/${B}/`, { who: "owner", headers: { "x-workspace-id": "14" } });
	assert.equal(unlinked.status, 200);
	const unlinkedAgain = await call("DELETE", `/api/v1/tasks/${A}/blocked-by/${B}/`, { who: "owner", headers: { "x-workspace-id": "14" } });
	assert.equal(unlinkedAgain.status, 404);
	assert.ok(unlinkedAgain.json.detail.includes("doesn't block"));
	console.log("PASS links, dependency loops, and unlinking");

	// Moving tasks to another workspace carries fields by name, refuses or drops assignees, and unlinks.
	await call("POST", `/api/v1/tasks/${A}/blocked-by/`, { who: "owner", headers: { "x-workspace-id": "14" }, body: { task: B } });
	const moveTask = await call("POST", "/api/v1/tasks/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { title: "Move me", project: 30, assignee: 2, custom_fields: { "Waiting on": 2 }, field_reasons: { "Waiting on": "why carried" } } });
	assert.equal(moveTask.status, 201);
	const movedWs = await call("POST", "/api/v1/tasks/move-workspace/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { ids: [moveTask.json.id], workspace: 10 } });
	assert.equal(movedWs.status, 200, movedWs.text);
	assert.deepEqual({ moved: movedWs.json.moved, workspace: movedWs.json.workspace, project: movedWs.json.project }, { moved: [moveTask.json.id], workspace: 10, project: null });
	const carried = await one("SELECT workspace_id, project_id, assignee_id, field_values, field_reasons FROM tasks_task WHERE id = ?", moveTask.json.id);
	assert.deepEqual(carried, { workspace_id: 10, project_id: null, assignee_id: null, field_values: '{"f21":2}', field_reasons: '{"f21":"why carried"}' });
	const movedTogether = await call("POST", "/api/v1/tasks/move-workspace/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { ids: [A], workspace: 10 } });
	assert.equal(movedTogether.status, 200, movedTogether.text);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = ? AND blocker_id = ?", A, B)).n, 0);
	const projectMove = await call("POST", "/api/v1/tasks/move-workspace/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { ids: [B], project: 32 } });
	assert.equal(projectMove.status, 200, projectMove.text);
	assert.equal((await one("SELECT project_id FROM tasks_task WHERE id = ?", B)).project_id, 32);
	const missingTask = await call("POST", "/api/v1/tasks/move-workspace/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { ids: [999999], workspace: 10 } });
	assert.equal(missingTask.status, 404);
	console.log("PASS moving tasks between projects and workspaces");

	// Projects and statuses.
	const project = await call("POST", "/api/v1/projects/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { name: "Flow Project", color: "plum" } });
	assert.equal(project.status, 201, project.text);
	const pid = project.json.id;
	const patchedProject = await call("PATCH", `/api/v1/projects/${pid}/`, { who: "owner", headers: { "x-workspace-id": "14" }, body: { name: "Flow Project Two", is_archived: true } });
	assert.equal(patchedProject.status, 200);
	assert.equal(patchedProject.json.is_archived, true);
	const statusPatch = await call("PATCH", "/api/v1/statuses/done/", { who: "owner", headers: { "x-workspace-id": "14" }, body: { color: "#123456" } });
	assert.equal(statusPatch.status, 200);
	assert.equal(statusPatch.json.color, "#123456");
	const deleteProject = await call("DELETE", `/api/v1/projects/${pid}/`, { who: "owner", headers: { "x-workspace-id": "14" } });
	assert.equal(deleteProject.status, 204);
	assert.equal(await one("SELECT id FROM tasks_project WHERE id = ?", pid), null);
	console.log("PASS projects and status colors");

	// Google sign-in: config, refusals, an existing email, and a new account.
	const cfg = await call("GET", "/api/v1/auth/google/");
	assert.equal(cfg.status, 200);
	assert.deepEqual(cfg.json, { client_id: "test-client" });
	const badToken = await call("POST", "/api/v1/auth/google/", { body: { id_token: idToken({ email: "owner@example.test", email_verified: true }).slice(0, -2) + "AA" } });
	assert.equal(badToken.status, 401);
	const unverified = await call("POST", "/api/v1/auth/google/", { body: { id_token: idToken({ email: "owner@example.test", email_verified: false }) } });
	assert.equal(unverified.status, 403);
	assert.equal(unverified.json.detail, "Your account's email isn't verified.");
	const signedIn = await call("POST", "/api/v1/auth/google/", { body: { id_token: idToken({ email: "owner@example.test", email_verified: true, name: "Aaron" }), device_name: "Phone" } });
	assert.equal(signedIn.status, 200, signedIn.text);
	assert.ok(signedIn.json.token.startsWith("vtd_"));
	const meDevice = await call("GET", "/api/v1/me/", { token: `Bearer ${signedIn.json.token}` });
	assert.equal(meDevice.status, 200);
	assert.deepEqual(meDevice.json, { id: 1, username: "owner", display_name: "Aaron O'Crowder 🚀" });
	const signedOut = await call("POST", "/api/v1/auth/sign-out/", { token: `Bearer ${signedIn.json.token}` });
	assert.equal(signedOut.status, 204);
	const goneDevice = await call("GET", "/api/v1/me/", { token: `Bearer ${signedIn.json.token}` });
	assert.equal(goneDevice.status, 401);
	const fresh = await call("POST", "/api/v1/auth/google/", { body: { id_token: idToken({ email: "invited@example.test", email_verified: true, name: "New Person", sub: "new-sub" }), device_name: "New Phone" } });
	assert.equal(fresh.status, 200, fresh.text);
	const newUser = await one("SELECT id, username, display_name, kind FROM users_user WHERE display_name = 'New Person'");
	assert.ok(newUser && newUser.kind === "human");
	assert.equal((await one("SELECT COUNT(*) AS n FROM workspaces_workspace WHERE owner_id = ?", newUser.id)).n, 1);
	assert.equal((await one("SELECT COUNT(*) AS n FROM boards_board WHERE user_id = ?", newUser.id)).n, 1);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskstatus WHERE user_id = ?", newUser.id)).n, 4);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskfield WHERE workspace_id = (SELECT id FROM workspaces_workspace WHERE owner_id = ?)", newUser.id)).n, 3);
	assert.equal((await one("SELECT COUNT(*) AS n FROM emailauth_emailidentity WHERE lower(email) = 'invited@example.test' AND user_id = ?", newUser.id)).n, 1);
	assert.equal((await one("SELECT accepted_at FROM siteadmin_siteinvite WHERE id = 722")).accepted_at, "2026-11-01T07:45:00Z");
	const closedSignup = await call("POST", "/api/v1/auth/google/", { body: { id_token: idToken({ email: "nobody@example.test", email_verified: true, sub: "nobody" }) } });
	assert.equal(closedSignup.status, 403);
	assert.equal(closedSignup.json.detail, "vtodo isn't open for signups right now.");
	const newMe = await call("GET", "/api/v1/me/", { token: `Bearer ${fresh.json.token}` });
	assert.equal(newMe.status, 200);
	assert.equal(newMe.json.username, newUser.username);
	console.log("PASS Google sign-in for an existing and a new account");
}

try {
	await checkRefusals();
	await checkReceiptsAndRaces();
	await checkFlows();
	assert.equal((await one("SELECT COUNT(*) AS n FROM vtodo_sure")).n, 0);
	console.log("PASS the API checks");
} finally {
	await mf.dispose();
}
