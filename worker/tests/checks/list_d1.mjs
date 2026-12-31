// The List and Board on D1: pages and their session changes, every island Ask this area owns, saved views and their
// sidebar load form, refusals, and a saved-view save raced by somebody else.
import assert from "node:assert/strict";
import fs from "node:fs";
import { startD1, statementsOf } from "../d1.mjs";
import { askLoad, askFilter, askAddTag, askExcludeTag, askLayout, askGroupToggle, askLaneHide, askSavedSave, askSavedLoad, askSavedDelete } from "../tasks_ask.mjs";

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
} finally { await mf.dispose(); }
