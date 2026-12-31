// The List and Board on D1: pages and their session changes, every island Ask this area owns, saved views and their
// sidebar load form, refusals, and a saved-view save raced by somebody else.
import assert from "node:assert/strict";
import fs from "node:fs";
import { createHash } from "node:crypto";
import { startD1, statementsOf } from "../d1.mjs";
import { askLoad, askFilter, askAddTag, askExcludeTag, askLayout, askGroupToggle, askLaneHide, askSavedSave, askSavedLoad, askSavedDelete, askArchiveDone, askMove, askDelete, askReorder, askBulk } from "../tasks_ask.mjs";

const ORIGIN = "https://todo.crowder.cloud", NOW = 1793519100;
const fixture = fs.readFileSync(new URL("../browser/fixture.sql", import.meta.url), "utf8");
const { mf, db } = await startD1({ env: { VTODO_PUBLIC_URL: ORIGIN, TIME_ZONE: "UTC" }, rows: statementsOf(fixture) });
const one = (sql, ...params) => db.prepare(sql).bind(...params).first();
const all = (sql, ...params) => db.prepare(sql).bind(...params).all();
const cookieOf = (who) => (who ? { cookie: `__Host-sessionid=browser-${who}` } : {});
const headersOf = (who, more = {}) => ({ "x-vtodo-now": String(NOW), origin: ORIGIN, "sec-fetch-site": "same-origin", ...cookieOf(who), ...more });
const get = (path, who, more = {}) => mf.dispatchFetch(`${ORIGIN}${path}`, { method: "GET", headers: headersOf(who, more), redirect: "manual" });
const postAsk = (path, who, body, more = {}) => mf.dispatchFetch(`${ORIGIN}${path}`, { method: "POST", body, headers: headersOf(who, { "content-type": "application/octet-stream", ...more }), redirect: "manual" });
const session = async (who) => JSON.parse((await one("SELECT session_data FROM django_session WHERE session_key = ?", (await import("node:crypto")).createHash("sha256").update(`browser-${who}`).digest("hex"))).session_data);
const refuseText = async (res) => Buffer.from(await res.arrayBuffer()).toString("latin1");
const P = (view, board_id = 14) => ({ view, board_id });

try {
	// Pages: signed-in people see them, signed out and unknown workspace go to sign-in.
	let res = await get("/list/", "owner");
	assert.equal(res.status, 200);
	assert.match(res.headers.get("content-type") ?? "", /text\/html/);
	let html = Buffer.from(await res.arrayBuffer()).toString("utf8");
	assert.match(html, /<title>Team · List — vTodo<\/title>/);
	res = await get("/board/", "member");
	assert.equal(res.status, 200);
	html = Buffer.from(await res.arrayBuffer()).toString("utf8");
	assert.match(html, /<title>Team · Board — vTodo<\/title>/);
	res = await get("/list/", "");
	assert.equal(res.status, 302);
	assert.equal(res.headers.get("location"), "/login/?next=/list/");
	res = await get("/list/", "owner", { "x-workspace-id": "999" });
	assert.equal(res.status, 302);
	assert.equal(res.headers.get("location"), "/login/?next=/list/");
	console.log("PASS the pages open for people in a workspace and send others to sign-in");

	// A GET fixes the last view and the day's search in the session, keeps messages shown, and falls back to the own workspace.
	await db.prepare("UPDATE django_session SET session_data = json_set(session_data, '$._messages', json('[{\"message\":\"Hi\"}]')) WHERE session_key = ?").bind((await import("node:crypto")).createHash("sha256").update("browser-owner").digest("hex")).run();
	res = await get("/board/", "owner");
	assert.equal(res.status, 200);
	let s = await session("owner");
	assert.equal(s.vtodo_last_view, "board");
	assert.equal(s._messages, undefined);
	assert.ok(res.headers.get("set-cookie")?.includes("browser-owner"), "a changed session renews the cookie");
	res = await get("/list/?q=milk", "member");
	assert.equal(res.status, 200);
	s = await session("member");
	assert.equal(s.vtodo_last_view, "list");
	assert.equal(s.board_filter["14"].q, "milk");
	assert.equal(s._messages, undefined);
	const viewerKey = (await import("node:crypto")).createHash("sha256").update("browser-viewer").digest("hex");
	await db.prepare("UPDATE django_session SET session_data = json_set(session_data, '$.active_workspace_id', 99999) WHERE session_key = ?").bind(viewerKey).run();
	res = await get("/list/", "viewer");
	assert.equal(res.status, 200);
	s = await session("viewer");
	assert.equal(s.active_workspace_id, 12);
	assert.equal(s.vtodo_last_view, "list");
	console.log("PASS a GET keeps the last view, search and fallback workspace in the session and uses up messages");

	// Filter changes keep the session config, answer with a new page, and renew the cookie only when it changed.
	res = await postAsk("/board/", "owner", askAddTag(P("board"), "work"));
	assert.equal(res.status, 200);
	assert.match(res.headers.get("content-type") ?? "", /application\/octet-stream/);
	assert.ok(res.headers.get("set-cookie")?.includes("browser-owner"));
	s = await session("owner");
	assert.deepEqual(s.board_filter["14"].tags, ["work"]);
	res = await postAsk("/board/", "owner", askAddTag(P("board"), "work"));
	assert.equal(res.status, 200);
	assert.equal(res.headers.get("set-cookie"), null, "the same tag again changes nothing");
	res = await postAsk("/list/", "owner", askExcludeTag(P("list"), "work"));
	assert.equal(res.status, 200);
	s = await session("owner");
	assert.deepEqual(s.board_filter["14"].exclude_tags, ["work"]);
	res = await postAsk("/list/", "owner", askFilter(P("list"), { tags: ["home"], q: "task", show_done: false }));
	assert.equal(res.status, 200);
	s = await session("owner");
	assert.deepEqual(s.board_filter["14"].tags, ["home"]);
	assert.equal(s.board_filter["14"].q, "task");
	assert.equal(s.board_filter["14"].show_done, false);
	res = await postAsk("/list/", "owner", askLayout(P("list"), "group", "status"));
	assert.equal(res.status, 200);
	res = await postAsk("/list/", "owner", askLayout(P("list"), "sort", "title"));
	assert.equal(res.status, 200);
	s = await session("owner");
	assert.equal(s.board_filter["14"].sort, "title");
	res = await postAsk("/list/", "owner", askGroupToggle(P("list"), "status:todo"));
	assert.equal(res.status, 200);
	s = await session("owner");
	assert.ok(s.board_filter["14"].collapsed_groups.includes("status:todo"));
	res = await postAsk("/list/", "owner", askLayout(P("list"), "columns", "field:10"));
	assert.equal(res.status, 200);
	res = await postAsk("/board/", "owner", askLaneHide(P("board"), "field:10:opt-low"));
	assert.equal(res.status, 200);
	s = await session("owner");
	assert.ok(s.board_filter["14"].hidden_lanes.includes("field:10:opt-low"));
	console.log("PASS filter, tag, layout, group and lane changes live in the session and answer with a page");

	// Refusals name what was not found or not allowed.
	for (const [who, msg] of [["outsider", "No such board."], ["agent", "No such board."]]) {
		res = await postAsk("/board/", who, askFilter(P("board"), {}));
		assert.equal(res.status, 200);
		assert.ok((await refuseText(res)).includes(msg), `${who} filter refused`);
	}
	res = await postAsk("/board/", "owner", askFilter(P("board"), {}), {});
	res = await postAsk("/board/", "owner", askFilter({ view: "board", board_id: 0 }, {}));
	assert.ok((await refuseText(res)).includes("No such board."));
	res = await postAsk("/list/", "owner", askGroupToggle(P("list"), "no-colon"));
	assert.ok((await refuseText(res)).includes("No such group."));
	res = await postAsk("/board/", "owner", askLaneHide(P("board"), "status:999999"));
	assert.ok((await refuseText(res)).includes("No such lane."));
	res = await postAsk("/board/", "outsider", askLaneHide(P("board"), "status:19"));
	assert.ok((await refuseText(res)).includes("No such lane."));
	console.log("PASS unknown boards, groups, lanes and boards outside the caller are refused");

	// Saved views: only an owner saves or deletes; a member and viewer load; outsiders and agents get not found.
	res = await postAsk("/board/", "viewer", askSavedSave(P("board", 14), "Viewer view"));
	assert.ok((await refuseText(res)).includes("You can't change this workspace."));
	res = await postAsk("/board/", "member", askSavedSave(P("board", 14), "Member view"));
	assert.ok((await refuseText(res)).includes("You can't change this workspace."));
	res = await postAsk("/board/", "outsider", askSavedSave(P("board", 14), "Outsider view"));
	assert.ok((await refuseText(res)).includes("No such saved view."));
	res = await postAsk("/board/", "agent", askSavedSave(P("board", 14), "Agent view"));
	assert.ok((await refuseText(res)).includes("No such saved view."));
	res = await postAsk("/list/", "owner", askAddTag(P("list"), "saved-tag"));
	assert.equal(res.status, 200);
	res = await postAsk("/board/", "owner", askSavedSave(P("board", 14), "  Check view  "));
	assert.equal(res.status, 200);
	let row = await one("SELECT id, name, filter_config, board_id FROM boards_savedfilter WHERE name = 'Check view'");
	assert.ok(row && row.board_id === 14);
	assert.ok(JSON.parse(row.filter_config).tags.includes("saved-tag"));
	assert.equal("project" in JSON.parse(row.filter_config), true);
	res = await postAsk("/board/", "owner", askSavedSave(P("board", 14), "Urgent"));
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT COUNT(*) AS n FROM boards_savedfilter WHERE name = 'Urgent' AND board_id = 14")).n, 1);
	res = await postAsk("/list/", "viewer", askSavedLoad(P("list"), 31));
	assert.equal(res.status, 200);
	s = await session("viewer");
	assert.deepEqual(s.board_filter["14"].tags, ["saved-tag"]);
	assert.ok(s.board_filter["14"].hidden_lanes.includes("field:10:opt-low"));
	res = await postAsk("/board/", "agent", askSavedLoad(P("board"), 31));
	assert.ok((await refuseText(res)).includes("No such saved view."));
	res = await postAsk("/board/", "outsider", askSavedDelete(P("board"), 31));
	assert.ok((await refuseText(res)).includes("No such saved view."));
	res = await postAsk("/board/", "viewer", askSavedDelete(P("board"), 31));
	assert.ok((await refuseText(res)).includes("You can't change this workspace."));
	res = await postAsk("/list/", "owner", askSavedDelete(P("list"), row.id));
	assert.equal(res.status, 200);
	assert.equal(await one("SELECT id FROM boards_savedfilter WHERE id = ?", row.id), null);
	console.log("PASS saved views save, load and delete with the right refusals");

	// The sidebar's saved-view load form redirects to the page that sent it, and refuses outsiders.
	await db.prepare("UPDATE django_session SET session_data = json_set(session_data, '$.board_filter.\"14\"', json('{\"tags\":[\"old\"]}')) WHERE session_key = ?").bind((await import("node:crypto")).createHash("sha256").update("browser-owner").digest("hex")).run();
	res = await mf.dispatchFetch(`${ORIGIN}/board/filters/30/load/`, { method: "POST", headers: headersOf("owner", { referer: `${ORIGIN}/list/` }), redirect: "manual" });
	assert.equal(res.status, 302);
	assert.equal(res.headers.get("location"), "/list/");
	assert.ok(res.headers.get("set-cookie")?.includes("browser-owner"));
	res = await mf.dispatchFetch(`${ORIGIN}/board/filters/30/load`, { method: "POST", headers: headersOf("owner", { referer: `${ORIGIN}/board/` }), redirect: "manual" });
	assert.equal(res.status, 302);
	assert.equal(res.headers.get("location"), "/board/");
	res = await mf.dispatchFetch(`${ORIGIN}/board/filters/30/load/`, { method: "POST", headers: headersOf("outsider"), redirect: "manual" });
	assert.equal(res.status, 404);
	res = await mf.dispatchFetch(`${ORIGIN}/board/filters/30/load/`, { method: "GET", headers: headersOf("owner"), redirect: "manual" });
	assert.equal(res.status, 405);
	assert.equal(res.headers.get("allow"), "POST");
	res = await mf.dispatchFetch(`${ORIGIN}/board/filters/999/load/`, { method: "POST", headers: headersOf("owner"), redirect: "manual" });
	assert.equal(res.status, 404);
	res = await mf.dispatchFetch(`${ORIGIN}/board/filters/30/load/`, { method: "POST", headers: headersOf(""), redirect: "manual" });
	assert.equal(res.status, 302);
	assert.equal(res.headers.get("location"), "/login/?next=/board/filters/30/load/");
	console.log("PASS the sidebar saved-view form loads a view and redirects, with refusals");

	// Bad input: bad bytes, signed out, unknown workspace, cross-site, a stale filter in the session.
	res = await postAsk("/list/", "owner", Buffer.from([1, 2, 3]));
	assert.equal(res.status, 400);
	assert.equal(await res.text(), "Bad request");
	res = await postAsk("/list/", "", Buffer.from([1, 2, 3]));
	assert.equal(res.status, 302);
	assert.equal(res.headers.get("location"), "/login/?next=/list/");
	res = await postAsk("/list/", "owner", askLoad(P("list")), { "x-workspace-id": "999" });
	assert.equal(res.status, 200);
	assert.ok((await refuseText(res)).includes("No such workspace."));
	res = await postAsk("/list/", "owner", askLoad(P("list")), { origin: "https://evil.example", "sec-fetch-site": "cross-site" });
	assert.equal(res.status, 403);
	res = await mf.dispatchFetch(`${ORIGIN}/list/`, { method: "OPTIONS", headers: headersOf("owner") });
	assert.equal(res.status, 200);
	assert.equal(res.headers.get("allow"), "GET, HEAD, POST, OPTIONS");
	const ownerKey = (await import("node:crypto")).createHash("sha256").update("browser-owner").digest("hex");
	await db.prepare("UPDATE django_session SET session_data = json_set(session_data, '$.board_filter.\"14\"', json('{\"tags\":[\"gone\"],\"exclude_tags\":[\"old\"],\"due\":[\"this_week\"],\"q\":\"x\",\"show_done\":false,\"sort\":\"field:999\",\"sort_dir\":\"desc\",\"group\":\"field:999\",\"collapsed_groups\":[\"field:999:x\"],\"project\":\"9999\",\"fields\":{\"f999\":[\"old\"],\"f10\":[\"opt-normal\"]},\"hidden_props\":[\"id\"],\"columns\":\"field:999\",\"hidden_lanes\":[\"field:10:gone\"]}')) WHERE session_key = ?").bind(ownerKey).run();
	res = await get("/list/", "owner");
	assert.equal(res.status, 200);
	res = await postAsk("/list/", "owner", askFilter(P("list"), { q: "task" }));
	assert.equal(res.status, 200);
	console.log("PASS bad bytes, signed-out, unknown-workspace, cross-site and stale session filters");

	// Somebody else saves the same new name between the read and the write: the write starts over and updates theirs.
	await postAsk("/list/", "owner", askFilter(P("list"), { tags: ["race-tag"] }));
	const race = await mf.dispatchFetch(`${ORIGIN}/list/`, {
		method: "POST",
		headers: headersOf("owner", { "content-type": "application/octet-stream", "x-meanwhile": "INSERT INTO boards_savedfilter (name, filter_config, created_at, board_id) VALUES ('Race view', '{}', '2026-11-01T07:45:00Z', 14)" }),
		body: askSavedSave(P("list", 14), "Race view"),
	});
	assert.equal(race.status, 200);
	const rows = (await all("SELECT filter_config FROM boards_savedfilter WHERE name = 'Race view' AND board_id = 14")).results;
	assert.equal(rows.length, 1);
	assert.deepEqual(JSON.parse(rows[0].filter_config).tags, ["race-tag"], "the retry saves the filter the first run read");
	console.log("PASS a saved-view save raced by another insert starts over and updates the one row");
	// The five task asks: rights, refusals, their writes, and races with somebody else's change.
	const NOW_ISO = "2026-11-01T07:45:00Z";
	const keyOf = (who) => createHash("sha256").update(`browser-${who}`).digest("hex");
	const bodyText = async (res) => Buffer.from(await res.arrayBuffer()).toString("latin1");
	const refusedAs = async (res, words, label) => {
		assert.equal(res.status, 200, label);
		const body = await bodyText(res);
		assert.ok(body.includes(words), `${label}: ${body.slice(0, 160)}`);
	};
	const setActive = (who, ws) => db.prepare("UPDATE django_session SET session_data = json_set(session_data, '$.active_workspace_id', CAST(? AS INTEGER)) WHERE session_key = ?").bind(ws, keyOf(who)).run();
	const actsOf = async (task) => (await all("SELECT action, field, old_value, new_value, actor_id, user_id, source FROM tasks_taskactivity WHERE task_pk = ? ORDER BY id", task)).results;
	let newTaskId = 990000;
	const newTask = async (title) => {
		newTaskId++;
		const id = newTaskId;
		await db.prepare(`INSERT INTO tasks_task (id,title,notes,status,"order",tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values)
			VALUES (?,?,'','todo',?,'[]','2026-11-01T00:00:00Z','2026-11-01T00:00:00Z',NULL,1,0,NULL,'completion','',NULL,NULL,14,NULL,NULL,NULL,?,NULL,'{}','{}')`)
			.bind(id, title, 500 + id, `race-${id}`).run();
		return id;
	};

	// A viewer cannot change anything, and every ask is refused without a write.
	await setActive("viewer", 12);
	const task100Before = await one("SELECT field_values, updated_at FROM tasks_task WHERE id = 100");
	const task102Before = await one("SELECT status, completed_at, updated_at FROM tasks_task WHERE id = 102");
	const orderBefore = (await all("SELECT id, \"order\" FROM tasks_task WHERE workspace_id = 14 AND id IN (100, 102) ORDER BY id")).results;
	const activityBefore = (await one("SELECT COUNT(*) AS n FROM tasks_taskactivity")).n;
	const viewerAsks = [
		["viewer archive", askArchiveDone(P("board", 14))],
		["viewer move", askMove(P("board", 14), 102, "done")],
		["viewer move field", askMove(P("board", 14), 100, "", "field:10:opt-low")],
		["viewer delete", askDelete(P("board", 14), 100)],
		["viewer reorder", askReorder(P("board", 14), [100, 102])],
		["viewer bulk due", askBulk(P("list", 14), [100], "due", { due: "today" })],
		["viewer bulk status", askBulk(P("list", 14), [102], "status", { status: "todo" })],
		["viewer bulk complete", askBulk(P("list", 14), [102], "complete")],
		["viewer bulk move", askBulk(P("list", 14), [100], "move", { destination: "project:32" })],
	];
	for (const [label, askBody] of viewerAsks) {
		assert.equal(askBody.length > 0, true);
		const res = await postAsk("/board/", "viewer", askBody, { "x-workspace-id": "14" });
		await refusedAs(res, "You can't change this workspace.", label);
	}
	assert.deepEqual(await one("SELECT field_values, updated_at FROM tasks_task WHERE id = 100"), task100Before);
	assert.deepEqual(await one("SELECT status, completed_at, updated_at FROM tasks_task WHERE id = 102"), task102Before);
	assert.deepEqual((await all("SELECT id, \"order\" FROM tasks_task WHERE workspace_id = 14 AND id IN (100, 102) ORDER BY id")).results, orderBefore);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskactivity")).n, activityBefore);
	console.log("PASS a viewer's archive, move, field move, delete, reorder and bulk asks change nothing");

	// Outsiders see no team work: their own workspace is all they can reorder.
	const outsiderBefore = (await all("SELECT id, \"order\" FROM tasks_task WHERE workspace_id = 14 AND id IN (100, 102) ORDER BY id")).results;
	await refusedAs(await postAsk("/board/", "outsider", askArchiveDone(P("board", 14))), "No such board.", "outsider archive");
	await refusedAs(await postAsk("/board/", "outsider", askBulk(P("list", 14), [100], "due", { due: "today" })), "No such board.", "outsider bulk");
	await refusedAs(await postAsk("/board/", "outsider", askMove(P("board", 14), 100, "done")), "No Task matches the given query.", "outsider move");
	await refusedAs(await postAsk("/board/", "outsider", askMove(P("board", 14), 100, "", "field:10:opt-low")), "No Task matches the given query.", "outsider field move");
	await refusedAs(await postAsk("/board/", "outsider", askDelete(P("board", 14), 100)), "No Task matches the given query.", "outsider delete");
	await refusedAs(await postAsk("/board/", "outsider", askReorder(P("board", 14), [100, 102]), { "x-workspace-id": "14" }), "No such workspace.", "outsider wrong workspace");
	res = await postAsk("/board/", "outsider", askReorder(P("board", 14), [100, 102]));
	assert.equal(res.status, 200);
	assert.deepEqual((await all("SELECT id, \"order\" FROM tasks_task WHERE workspace_id = 14 AND id IN (100, 102) ORDER BY id")).results, outsiderBefore);
	assert.deepEqual(await one("SELECT field_values FROM tasks_task WHERE id = 100"), { field_values: task100Before.field_values });
	console.log("PASS outsiders cannot change another workspace's tasks, and reordering their own touches nothing here");

	// An agent acts through its owner for moves, deletes and order, but is not a raw board member.
	await setActive("agent", 14);
	await refusedAs(await postAsk("/board/", "agent", askArchiveDone(P("board", 14))), "No such board.", "agent archive");
	await refusedAs(await postAsk("/board/", "agent", askBulk(P("list", 14), [100], "complete")), "No such board.", "agent bulk");
	res = await postAsk("/board/", "agent", askMove(P("board", 14), 107, "todo"));
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT status FROM tasks_task WHERE id = 107")).status, "todo");
	let agentActs = await actsOf(107);
	assert.equal(agentActs.length, 1);
	assert.deepEqual(agentActs[0], { action: "moved", field: "status", old_value: "backlog", new_value: "todo", actor_id: 5, user_id: 1, source: "web" });
	res = await postAsk("/board/", "agent", askDelete(P("board", 14), 107));
	assert.equal(res.status, 200);
	assert.equal(await one("SELECT id FROM tasks_task WHERE id = 107"), null);
	agentActs = await actsOf(107);
	assert.equal(agentActs.at(-1).action, "deleted");
	assert.equal(agentActs.at(-1).actor_id, 5);
	console.log("PASS an agent moves and deletes through its owner, and gets no board membership for archive or bulk");

	// Signed out or unknown sessions go to sign-in without changing a task.
	for (const who of ["", "nobody"]) {
		res = await postAsk("/board/", who, askMove(P("board", 14), 102, "done"));
		assert.equal(res.status, 302);
		assert.equal(res.headers.get("location"), "/login/?next=/board/");
	}
	console.log("PASS signed-out and unknown sessions are sent to sign-in before a task ask");

	// ArchiveDone archives done tasks in the board's project scope, with one archived line each and no toast.
	await db.prepare("UPDATE django_session SET session_data = json_set(session_data, '$.board_filter.\"14\".project', '30') WHERE session_key = ?").bind(keyOf("owner")).run();
	const doneUpdatedBefore = await all("SELECT id, updated_at FROM tasks_task WHERE workspace_id = 14 AND id IN (101, 115) ORDER BY id");
	res = await postAsk("/board/", "owner", askArchiveDone(P("board", 14)));
	assert.equal(res.status, 200);
	const doneUpdatedAfter = await all("SELECT id, updated_at FROM tasks_task WHERE workspace_id = 14 AND id IN (101, 115) ORDER BY id");
	assert.deepEqual(doneUpdatedAfter.results, doneUpdatedBefore.results);
	for (const id of [101, 115]) {
		const row = await one("SELECT is_archived FROM tasks_task WHERE id = ?", id);
		assert.equal(row.is_archived, 1);
		const archived = (await all("SELECT action, source, actor_id, workspace_id FROM tasks_taskactivity WHERE task_pk = ? AND action = 'archived'", id)).results;
		assert.equal(archived.length, 1);
		assert.deepEqual(archived[0], { action: "archived", source: "web", actor_id: 1, workspace_id: 14 });
	}
	res = await postAsk("/list/", "owner", askArchiveDone(P("board", 0)));
	await refusedAs(res, "No such board.", "archive missing board");
	await db.prepare("UPDATE django_session SET session_data = json_set(session_data, '$.board_filter.\"14\".project', '') WHERE session_key = ?").bind(keyOf("owner")).run();
	console.log("PASS archiving done tasks writes one archived line each, and a missing board is refused");

	// A status move writes its status, completion, claim and history; moving back reopens it.
	res = await postAsk("/board/", "owner", askMove(P("board", 14), 102, "done"));
	assert.equal(res.status, 200);
	let moved = await one("SELECT status, completed_at, previous_status, claimed_by_id, claim_expires_at, updated_at FROM tasks_task WHERE id = 102");
	assert.deepEqual(moved, { status: "done", completed_at: NOW_ISO, previous_status: "in_progress", claimed_by_id: null, claim_expires_at: null, updated_at: NOW_ISO });
	res = await postAsk("/board/", "owner", askMove(P("board", 14), 102, "todo"));
	assert.equal(res.status, 200);
	moved = await one("SELECT status, completed_at, previous_status, updated_at FROM tasks_task WHERE id = 102");
	assert.deepEqual(moved, { status: "todo", completed_at: null, previous_status: "", updated_at: NOW_ISO });
	await refusedAs(await postAsk("/board/", "owner", askMove(P("board", 14), 102, "bogus")), "That task can't have that date.", "bad status");
	await refusedAs(await postAsk("/board/", "owner", askMove(P("board", 14), 999999, "todo")), "No Task matches the given query.", "missing task move");
	// Completing a repeating task makes its next copy.
	const copiesBefore = (await one("SELECT COUNT(*) AS n FROM tasks_task WHERE title = 'Recurring completion' AND workspace_id = 14")).n;
	res = await postAsk("/board/", "owner", askMove(P("board", 14), 108, "done"));
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_task WHERE title = 'Recurring completion' AND workspace_id = 14")).n, copiesBefore + 1);
	const copy108 = await one("SELECT id, status, due_date, created_at, updated_at, completed_at, \"order\" AS ord, assignee_id, project_id, recurrence_days, recurrence_from, workspace_id FROM tasks_task WHERE title = 'Recurring completion' AND workspace_id = 14 ORDER BY id DESC LIMIT 1");
	assert.deepEqual({ ...copy108, id: 108 }, { id: 108, status: "backlog", due_date: "2026-11-03", created_at: NOW_ISO, updated_at: NOW_ISO, completed_at: null, ord: 0, assignee_id: null, project_id: 32, recurrence_days: 2, recurrence_from: "completion", workspace_id: 14 });
	const copyActs = await actsOf(copy108.id);
	assert.equal(copyActs.length, 1);
	assert.deepEqual(copyActs[0], { action: "created", field: "", old_value: "", new_value: "Recurring completion", actor_id: null, user_id: 1, source: "system" });
	console.log("PASS moving a task writes its status and history, reopens it, and makes a repeating copy");

	// A field move updates a custom field and its history; bad fields and a missing reason are refused.
	res = await postAsk("/board/", "owner", askMove(P("board", 14), 100, "", "field:10:opt-low"));
	assert.equal(res.status, 200);
	assert.equal(JSON.parse((await one("SELECT field_values FROM tasks_task WHERE id = 100")).field_values).f10, "opt-low");
	assert.equal((await one("SELECT updated_at FROM tasks_task WHERE id = 100")).updated_at, NOW_ISO);
	let acts = await actsOf(100);
	assert.deepEqual(acts.at(-1), { action: "updated", field: "field:10", old_value: "Critical", new_value: "Low", actor_id: 1, user_id: 1, source: "web" });
	await refusedAs(await postAsk("/board/", "owner", askMove(P("board", 14), 100, "", "field:999:x")), "No TaskField matches the given query.", "missing field move");
	const fieldReasonCount = (await actsOf(100)).length;
	await refusedAs(await postAsk("/board/", "owner", askMove(P("board", 14), 100, "", "field:12:1")), "Say why when you set Waiting on", "reason needed field move");
	await refusedAs(await postAsk("/board/", "owner", askMove(P("board", 14), 100, "", "field:12:1")), " Open the task to set it.", "reason needed field move suffix");
	assert.equal(JSON.parse((await one("SELECT field_values FROM tasks_task WHERE id = 100")).field_values).f12, 2);
	assert.equal((await actsOf(100)).length, fieldReasonCount);
	res = await postAsk("/board/", "member", askMove(P("board", 14), 118, "", "field:10:opt-normal"));
	assert.equal(res.status, 200);
	assert.equal(JSON.parse((await one("SELECT field_values FROM tasks_task WHERE id = 118")).field_values).f10, "opt-normal");
	assert.deepEqual((await actsOf(118)).at(-1), { action: "updated", field: "field:10", old_value: "Low", new_value: "Normal", actor_id: 2, user_id: 1, source: "web" });
	console.log("PASS field moves update a field and its history, and refuse an unknown field or missing reason");

	// Reorder writes only the workspace's named tasks, last repeat wins, and missing IDs are ignored.
	res = await postAsk("/board/", "owner", askReorder(P("board", 14), [104, 103, 102, 104, 999999]));
	assert.equal(res.status, 200);
	for (const [id, ord] of [[104, 3], [103, 1], [102, 2]]) assert.equal((await one("SELECT \"order\" AS ord FROM tasks_task WHERE id = ?", id)).ord, ord);
	const orderAfter = (await all("SELECT id, \"order\" FROM tasks_task WHERE workspace_id = 14 AND id IN (102, 103, 104) ORDER BY id")).results;
	res = await postAsk("/board/", "owner", askReorder(P("list", 14), []));
	assert.equal(res.status, 200);
	assert.deepEqual((await all("SELECT id, \"order\" FROM tasks_task WHERE workspace_id = 14 AND id IN (102, 103, 104) ORDER BY id")).results, orderAfter);
	console.log("PASS reordering writes the named tasks in workspace order and ignores missing IDs");

	// Bulk due dates use one update and history in board order; clearing also clears the time.
	res = await postAsk("/list/", "owner", askBulk(P("list", 14), [100, 102], "due", { due: "next_week" }));
	assert.equal(res.status, 200);
	assert.ok((await bodyText(res)).includes("Set 2 tasks due Nov 8."));
	const dueRows = (await all("SELECT id, due_date, due_time, updated_at FROM tasks_task WHERE id IN (100, 102) ORDER BY id")).results;
	assert.deepEqual(dueRows, [
		{ id: 100, due_date: "2026-11-08", due_time: "09:15:30.123456", updated_at: NOW_ISO },
		{ id: 102, due_date: "2026-11-08", due_time: null, updated_at: NOW_ISO },
	]);
	const dueActs = (await all("SELECT task_pk, field, old_value, new_value FROM tasks_taskactivity WHERE task_pk IN (100, 102) AND field = 'due_date' ORDER BY id DESC LIMIT 2")).results.reverse();
	assert.deepEqual(dueActs, [
		{ task_pk: 100, field: "due_date", old_value: "2026-11-02", new_value: "2026-11-08" },
		{ task_pk: 102, field: "due_date", old_value: "2026-11-01", new_value: "2026-11-08" },
	]);
	res = await postAsk("/board/", "owner", askBulk(P("board", 14), [100], "due", { due: "none" }));
	assert.equal(res.status, 200);
	assert.ok((await bodyText(res)).includes("Cleared the due date on 1 task."));
	assert.deepEqual({ ...(await one("SELECT due_date, due_time FROM tasks_task WHERE id = 100")) }, { due_date: null, due_time: null });
	const clearActs = (await all("SELECT field, old_value, new_value FROM tasks_taskactivity WHERE task_pk = 100 ORDER BY id DESC LIMIT 2")).results.reverse();
	assert.deepEqual(clearActs, [
		{ field: "due_date", old_value: "2026-11-08", new_value: "" },
		{ field: "due_time", old_value: "09:15:30.123456", new_value: "" },
	]);
	await refusedAs(await postAsk("/list/", "owner", askBulk(P("list", 14), [100], "due", { due: "pick", dueDate: "2025-02-29" })), "Pick a due date.", "bad picked date");
	await refusedAs(await postAsk("/list/", "owner", askBulk(P("list", 14), [], "due", { due: "today" })), "None of those tasks are here any more.", "empty bulk");
	console.log("PASS bulk due dates update tasks and history, clear the time with the date, and refuse bad dates or empty ids");

	// Bulk status and complete move all selected tasks, skipping those already there and counting all.
	res = await postAsk("/list/", "owner", askBulk(P("list", 14), [102, 104], "status", { status: "in_progress" }));
	assert.equal(res.status, 200);
	assert.ok((await bodyText(res)).includes("Moved 2 tasks to In Progress."));
	assert.deepEqual((await all("SELECT status, updated_at FROM tasks_task WHERE id IN (102, 104) ORDER BY id")).results, [
		{ status: "in_progress", updated_at: NOW_ISO }, { status: "in_progress", updated_at: NOW_ISO },
	]);
	await refusedAs(await postAsk("/list/", "owner", askBulk(P("list", 14), [102, 104], "status", { status: "nope" })), "Pick a status.", "bad bulk status");
	const weeklyCopies = (await one("SELECT COUNT(*) AS n FROM tasks_task WHERE title = 'Recurring weekly' AND workspace_id = 14")).n;
	res = await postAsk("/list/", "owner", askBulk(P("list", 14), [102, 106], "complete"));
	assert.equal(res.status, 200);
	assert.ok((await bodyText(res)).includes("Completed 2 tasks."));
	assert.deepEqual((await all("SELECT status, completed_at, previous_status FROM tasks_task WHERE id IN (102, 106) ORDER BY id")).results, [
		{ status: "done", completed_at: NOW_ISO, previous_status: "in_progress" },
		{ status: "done", completed_at: NOW_ISO, previous_status: "todo" },
	]);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_task WHERE title = 'Recurring weekly' AND workspace_id = 14")).n, weeklyCopies + 1);
	const copy106 = await one("SELECT status, due_date, created_at, project_id FROM tasks_task WHERE title = 'Recurring weekly' AND workspace_id = 14 ORDER BY id DESC LIMIT 1");
	assert.deepEqual(copy106, { status: "backlog", due_date: "2026-11-12", created_at: NOW_ISO, project_id: 32 });
	console.log("PASS bulk status and complete update the chosen tasks, count them all, and make a repeating copy");

	// Bulk move files tasks within the workspace and across workspaces through shared rules.
	res = await postAsk("/list/", "owner", askBulk(P("list", 14), [109, 110], "move", { destination: "project:32" }));
	assert.equal(res.status, 200);
	assert.ok((await bodyText(res)).includes("Moved 2 tasks to House."));
	assert.deepEqual((await all("SELECT project_id, workspace_id, updated_at FROM tasks_task WHERE id IN (109, 110) ORDER BY id")).results, [
		{ project_id: 32, workspace_id: 14, updated_at: NOW_ISO },
		{ project_id: 32, workspace_id: 14, updated_at: NOW_ISO },
	]);
	await refusedAs(await postAsk("/list/", "owner", askBulk(P("list", 14), [111], "move", { destination: "project:31" })), "No such project.", "archived project move");
	await refusedAs(await postAsk("/list/", "owner", askBulk(P("list", 14), [111], "move", { destination: "inbox:15" })), "You can't add tasks to that workspace.", "viewer destination move");
	await refusedAs(await postAsk("/list/", "owner", askBulk(P("list", 14), [999999], "move", { destination: "project:32" })), "None of those tasks are here any more.", "missing bulk move");
	const depsBefore = (await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = 109")).n;
	res = await postAsk("/list/", "member", askBulk(P("list", 14), [109, 110], "move", { destination: "inbox:15" }));
	assert.equal(res.status, 200);
	const movedBody = await bodyText(res);
	assert.ok(movedBody.includes('Moved 2 tasks to allotment <&> "Garden"'));
	assert.ok(movedBody.includes("Inbox."));
	assert.deepEqual((await all("SELECT workspace_id, project_id, updated_at FROM tasks_task WHERE id IN (109, 110) ORDER BY id")).results, [
		{ workspace_id: 15, project_id: null, updated_at: NOW_ISO },
		{ workspace_id: 15, project_id: null, updated_at: NOW_ISO },
	]);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskdependency WHERE blocked_id = 109")).n, 0);
	assert.ok(depsBefore > 0);
	assert.equal((await one("SELECT workspace_id FROM attachments_attachment WHERE task_id = 110")).workspace_id, 15);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskactivity WHERE task_pk = 109 AND action = 'unlinked'")).n, depsBefore);
	console.log("PASS bulk move files tasks in place and across workspaces, carrying files and unlinking cross-workspace links");

	// Delete removes the row, records its title and queues its files; a missing task is refused.
	res = await postAsk("/board/", "owner", askDelete(P("board", 14), 103));
	assert.equal(res.status, 200);
	assert.equal(await one("SELECT id FROM tasks_task WHERE id = 103"), null);
	assert.equal((await actsOf(103)).at(-1).action, "deleted");
	assert.equal((await actsOf(103)).at(-1).old_value, "Lapsed claim task");
	await refusedAs(await postAsk("/board/", "owner", askDelete(P("board", 14), 103)), "No Task matches the given query.", "delete missing");
	const pendingBefore = (await one("SELECT COUNT(*) AS n FROM attachments_pendingdeletion")).n;
	res = await postAsk("/board/", "owner", askDelete(P("board", 14), 100));
	assert.equal(res.status, 200);
	assert.equal(await one("SELECT id FROM tasks_task WHERE id = 100"), null);
	assert.equal((await one("SELECT COUNT(*) AS n FROM attachments_attachment WHERE task_id = 100")).n, 0);
	assert.equal((await one("SELECT COUNT(*) AS n FROM attachments_pendingdeletion")).n, pendingBefore + 2);
	const queued = (await all("SELECT target FROM attachments_pendingdeletion ORDER BY id DESC LIMIT 2")).results.map((r) => r.target).sort();
	assert.deepEqual(queued, ["11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"].sort());
	console.log("PASS deleting a task records its title, removes it and queues its files");

	// A change by somebody else between the read and the write starts the ask over on the new rows.
	const moveRace = await newTask("Race move");
	res = await postAsk("/board/", "owner", askMove(P("board", 14), moveRace, "done"), {
		"x-meanwhile": `UPDATE tasks_task SET status = 'in_progress', revision = revision + 1 WHERE id = ${moveRace}`,
	});
	assert.equal(res.status, 200);
	assert.deepEqual({ ...(await one("SELECT status, completed_at, previous_status, updated_at FROM tasks_task WHERE id = ?", moveRace)) },
		{ status: "done", completed_at: NOW_ISO, previous_status: "in_progress", updated_at: NOW_ISO });
	const moveRaceActs = await actsOf(moveRace);
	assert.equal(moveRaceActs.length, 1);
	assert.equal(moveRaceActs[0].old_value, "in_progress");
	const moveBusy = await newTask("Busy move");
	const moveBusyActs = (await actsOf(moveBusy)).length;
	res = await postAsk("/board/", "owner", askMove(P("board", 14), moveBusy, "done"), {
		"x-meanwhile": `UPDATE tasks_task SET revision = revision + 1 WHERE id = ${moveBusy}`, "x-meanwhile-times": "9",
	});
	assert.equal(res.status, 503);
	assert.equal(res.headers.get("retry-after"), "30");
	assert.deepEqual({ ...(await one("SELECT status, completed_at FROM tasks_task WHERE id = ?", moveBusy)) }, { status: "todo", completed_at: null });
	assert.equal((await actsOf(moveBusy)).length, moveBusyActs);
	console.log("PASS a move changed under it reads again, and one changed every time writes nothing");

	const dueRace = await newTask("Race due");
	const dueRaceTwo = await newTask("Race due two");
	res = await postAsk("/list/", "owner", askBulk(P("list", 14), [dueRace, dueRaceTwo], "due", { due: "tomorrow" }), {
		"x-meanwhile": `UPDATE tasks_task SET due_date = '2026-12-20', revision = revision + 1 WHERE id = ${dueRace}`,
	});
	assert.equal(res.status, 200);
	assert.deepEqual((await all("SELECT id, due_date FROM tasks_task WHERE id IN (?, ?) ORDER BY id", dueRace, dueRaceTwo)).results, [
		{ id: dueRace, due_date: "2026-11-02" }, { id: dueRaceTwo, due_date: "2026-11-02" },
	]);
	let raceActs = (await all("SELECT task_pk, old_value, new_value FROM tasks_taskactivity WHERE task_pk IN (?, ?) AND field = 'due_date' ORDER BY id", dueRace, dueRaceTwo)).results;
	assert.equal(raceActs.find((a) => a.task_pk === dueRace).old_value, "2026-12-20");
	const bulkBusy = await newTask("Busy bulk");
	const bulkBusyActs = (await actsOf(bulkBusy)).length;
	res = await postAsk("/list/", "owner", askBulk(P("list", 14), [bulkBusy], "complete"), {
		"x-meanwhile": `UPDATE tasks_task SET revision = revision + 1 WHERE id = ${bulkBusy}`, "x-meanwhile-times": "9",
	});
	assert.equal(res.status, 503);
	assert.equal((await one("SELECT status FROM tasks_task WHERE id = ?", bulkBusy)).status, "todo");
	assert.equal((await actsOf(bulkBusy)).length, bulkBusyActs);
	const bulkStatusRace = await newTask("Race bulk status");
	res = await postAsk("/list/", "owner", askBulk(P("list", 14), [bulkStatusRace], "complete"), {
		"x-meanwhile": `UPDATE tasks_task SET status = 'in_progress', revision = revision + 1 WHERE id = ${bulkStatusRace}`,
	});
	assert.equal(res.status, 200);
	raceActs = await actsOf(bulkStatusRace);
	assert.equal(raceActs.length, 1);
	assert.equal(raceActs[0].old_value, "in_progress");
	assert.equal(raceActs[0].new_value, "done");
	const bulkMoveRace = await newTask("Race bulk move");
	res = await postAsk("/list/", "owner", askBulk(P("list", 14), [bulkMoveRace], "move", { destination: "project:32" }), {
		"x-meanwhile": `UPDATE tasks_task SET project_id = 30, revision = revision + 1 WHERE id = ${bulkMoveRace}`,
	});
	assert.equal(res.status, 200);
	assert.equal((await one("SELECT project_id FROM tasks_task WHERE id = ?", bulkMoveRace)).project_id, 32);
	raceActs = await actsOf(bulkMoveRace);
	assert.equal(raceActs.length, 1);
	assert.equal(raceActs[0].field, "project");
	assert.equal(raceActs[0].old_value, "Chores");
	assert.equal(raceActs[0].new_value, "House");
	console.log("PASS bulk due, status, complete and move changed under them read again, or write nothing");

	const deleteRace = await newTask("Race delete");
	res = await postAsk("/board/", "owner", askDelete(P("board", 14), deleteRace), {
		"x-meanwhile": `UPDATE tasks_task SET revision = revision + 1 WHERE id = ${deleteRace}`,
	});
	assert.equal(res.status, 200);
	assert.equal(await one("SELECT id FROM tasks_task WHERE id = ?", deleteRace), null);
	const deleteRaceActs = await actsOf(deleteRace);
	assert.equal(deleteRaceActs.length, 1);
	assert.equal(deleteRaceActs[0].action, "deleted");
	assert.equal(deleteRaceActs[0].old_value, "Race delete");
	const deleteBusy = await newTask("Busy delete");
	res = await postAsk("/board/", "owner", askDelete(P("board", 14), deleteBusy), {
		"x-meanwhile": `UPDATE tasks_task SET revision = revision + 1 WHERE id = ${deleteBusy}`, "x-meanwhile-times": "9",
	});
	assert.equal(res.status, 503);
	assert.ok(await one("SELECT id FROM tasks_task WHERE id = ?", deleteBusy));
	assert.equal((await actsOf(deleteBusy)).length, 0);
	assert.equal((await one("SELECT COUNT(*) AS n FROM vtodo_sure")).n, 0);
	console.log("PASS a delete changed under it reads again once, and one changed every time writes nothing");

} finally { await mf.dispose(); }
