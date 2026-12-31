// The MCP server on D1: every tool once, every refusal that protects somebody, repeated calls and two people at once.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import { startD1, statementsOf } from "../d1.mjs";

const ORIGIN = "https://todo.crowder.cloud", MCP = "https://mcp.vtodo.crowdersoup.com", NOW = 1793519100;
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const fixture = fs.readFileSync(new URL("../browser/fixture.sql", import.meta.url), "utf8");
const app = (id, grant) => `INSERT INTO "oauth2_provider_application" ("id","redirect_uris","client_type","authorization_grant_type","client_secret","name","user_id","skip_authorization","created","updated","algorithm","post_logout_redirect_uris","hash_client_secret","allowed_origins","registration_source","cimd_expires_at","client_id") VALUES (${id},'https://client.example.test/cb','public','${grant}','','App ${id}',1,0,'2025-01-01T00:00:00.000000Z','2025-01-01T00:00:00.000000Z','','',0,'','manual',NULL,'app-${id}')`;
const access = (id, token, userId, appId, scope, resource, expires = "2030-01-01T00:00:00.000000Z") => `INSERT INTO "oauth2_provider_accesstoken" ("id","token","expires","scope","application_id","user_id","created","updated","source_refresh_token_id","id_token_id","token_checksum","resource") VALUES (${id},'${token}','${expires}','${scope}',${appId},${userId},'2025-01-01T00:00:00.000000Z','2025-01-01T00:00:00.000000Z',NULL,NULL,'${sha(token)}','${resource.replaceAll("'", "''")}')`;

const OWNER = "owner-at-1", MEMBER = "member-at-1", VIEWER = "viewer-at", OUTSIDER = "outsider-at", AGENT = "agent-at";
const API_KEY = "token-owner-aaaaaaaaaaaaaaaaaaaaaaaaaaaa", PHONE = "vtd_mcp_check_phone";
const rows = [
	...statementsOf(fixture),
	`INSERT INTO "users_user" ("id","password","last_login","is_superuser","username","display_name","avatar_url","is_active","is_staff","date_joined","timezone","kind","parent_id") VALUES (990,'!',NULL,0,'inactive-mcp','Inactive MCP','',0,0,'2024-01-01T00:00:00.000000Z','UTC','human',NULL)`,
	app(720, "urn:ietf:params:oauth:grant-type:device_code"),
	access(763, VIEWER, 3, 710, "tasks", `["${ORIGIN}/mcp"]`),
	access(764, OUTSIDER, 4, 710, "tasks", `["${ORIGIN}/mcp"]`),
	access(765, AGENT, 5, 710, "tasks", `["${ORIGIN}/mcp"]`),
	access(766, "owner-old-resource", 1, 710, "tasks", `["${MCP}/mcp"]`),
	access(767, "owner-wrong-resource", 1, 710, "tasks", '["https://elsewhere.example/mcp"]'),
	access(768, "owner-api-resource", 1, 710, "tasks", `["${ORIGIN}/api/v1/"]`),
	access(769, "owner-no-scope", 1, 710, "", `["${ORIGIN}/mcp"]`),
	access(770, "owner-expired", 1, 710, "tasks", `["${ORIGIN}/mcp"]`, "2020-01-01T00:00:00.000000Z"),
	access(771, "owner-device-grant", 1, 720, "tasks", `["${ORIGIN}/mcp"]`),
	access(772, "owner-inactive", 990, 710, "tasks", `["${ORIGIN}/mcp"]`),
	`INSERT INTO "api_devicetoken" ("id","name","key_hash","created_at","last_used_at","user_id") VALUES (704,'MCP phone','${sha(PHONE)}','2025-01-01T00:00:00.000000Z',NULL,1)`,
];

// A tiny vUpload: uploads, completion, downloads and deletes, with the bytes kept in memory.
const uploads = new Map();
let nextFile = 1;
const json = (status, body) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
async function outside(request) {
	const url = new URL(request.url);
	if (url.hostname === "vupload.internal") {
		const path = url.pathname;
		if (path === "/v1/uploads" && request.method === "POST") {
			const body = await request.json();
			const id = `00000000-0000-4000-8000-${String(nextFile++).padStart(12, "0")}`;
			uploads.set(id, { ...body, data: Buffer.alloc(body.size ?? 0, 120) });
			return json(201, { file: { id }, upload_url: `https://uploads.test/${id}`, upload_method: "PUT", upload_headers: { "Content-Type": body.content_type }, expires_at: "2027-01-01T00:00:00.000000Z" });
		}
		const m = /^\/v1\/files\/([^/]+)(\/complete|\/url)?$/.exec(path);
		if (m) {
			const up = uploads.get(m[1]);
			if (!up) return json(404, { error: { code: "not_found", message: "not found" } });
			if (m[2] === "/complete" && request.method === "POST") return json(200, { owner: up.owner, filename: up.filename, content_type: up.content_type, size: up.size });
			if (m[2] === "/url" && request.method === "GET") return json(200, { url: `https://files.test/${m[1]}` });
			if (!m[2] && request.method === "GET") return json(200, { owner: up.owner, filename: up.filename, content_type: up.content_type, size: up.size });
			if (!m[2] && request.method === "DELETE") { uploads.delete(m[1]); return new Response(null, { status: 204 }); }
		}
		return json(404, { error: { code: "not_found", message: "not found" } });
	}
	if (url.hostname === "uploads.test" && request.method === "PUT") {
		const up = uploads.get(url.pathname.slice(1));
		if (up) up.data = Buffer.from(await request.arrayBuffer());
		return new Response(null, { status: 200 });
	}
	if (url.hostname === "files.test" && request.method === "GET") {
		const up = uploads.get(url.pathname.slice(1));
		return new Response(up?.data ?? Buffer.from("hello from storage"), { status: 200, headers: { "content-type": up?.content_type ?? "text/plain" } });
	}
	return new Response("refused: tests stay on this laptop", { status: 599 });
}

const { mf, db } = await startD1({ env: { VTODO_PUBLIC_URL: ORIGIN, TIME_ZONE: "UTC", SECRET_KEY: "check-secret", VUPLOAD_URL: "https://vupload.internal", VUPLOAD_APP_KEY: "x" }, rows, outside });
const one = (sql, ...args) => db.prepare(sql).bind(...args).first();
const all = async (sql, ...args) => (await db.prepare(sql).bind(...args).all()).results;
let nextId = 1;

async function mcp(token, body, headers = {}, host = ORIGIN) {
	const h = { origin: ORIGIN, "x-vtodo-now": String(NOW), accept: "application/json, text/event-stream", "content-type": "application/json", ...headers };
	if (token) h.authorization = `Bearer ${token}`;
	const res = await mf.dispatchFetch(host + "/mcp", { method: "POST", headers: h, body: typeof body === "string" ? body : JSON.stringify(body) });
	const text = await res.text();
	let value = null;
	try { value = JSON.parse(text); } catch {}
	return { status: res.status, text, json: value, headers: res.headers };
}

async function callTool(token, name, args, headers = {}) {
	const r = await mcp(token, { jsonrpc: "2.0", id: nextId++, method: "tools/call", params: { name, arguments: args } }, headers);
	assert.equal(r.status, 200, `${name}: ${r.text.slice(0, 300)}`);
	assert.ok(r.json?.result, `${name}: ${r.text.slice(0, 300)}`);
	const result = r.json.result;
	return { text: result.content?.[0]?.text ?? "", isError: result.isError, result };
}

async function good(token, name, args, headers = {}) {
	const r = await callTool(token, name, args, headers);
	assert.equal(r.isError, false, `${name}: ${r.text.slice(0, 300)}`);
	assert.ok(!r.text.startsWith("Error "), `${name}: ${r.text.slice(0, 300)}`);
	return r;
}

async function refused(token, name, args, status, part) {
	const r = await callTool(token, name, args);
	assert.equal(r.isError, false, `${name}: ${r.text.slice(0, 300)}`);
	assert.ok(r.text.startsWith(`Error ${status}: `), `${name}: ${r.text.slice(0, 200)}`);
	assert.ok(r.text.includes(part), `${name} should say ${JSON.stringify(part)}: ${r.text.slice(0, 200)}`);
}

try {
	// Every tool once, with valid arguments.
	const task = JSON.parse((await good(OWNER, "create_task", { title: "MCP task", workspace: 14 })).text);
	const tid = task.id;
	const project = JSON.parse((await good(OWNER, "create_project", { name: "MCP Project", color: "plum", workspace: 14 })).text);
	const pid = project.id;
	await good(OWNER, "list_workspaces", {});
	await good(OWNER, "list_tasks", { workspace: 14 });
	await good(OWNER, "get_task", { id: tid, workspace: 14 });
	await good(OWNER, "update_task", { id: tid, title: "MCP task edited", workspace: 14 });
	await good(OWNER, "list_projects", { workspace: 14, include_archived: true });
	await good(OWNER, "update_project", { project: pid, name: "MCP Project Two", archived: true, workspace: 14 });
	await good(OWNER, "delete_project", { project: pid, workspace: 14 });
	await good(OWNER, "move_task", { id: tid, new_status: "in_progress", workspace: 14 });
	await good(OWNER, "reorder_tasks", { ids: [100, 101], workspace: 14 });
	const exported = await good(OWNER, "export_tasks", { workspace: 14 });
	assert.ok(exported.text.startsWith("BEGIN:VCALENDAR"), exported.text.slice(0, 80));
	await good(OWNER, "import_tasks", { ics: "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VTODO\r\nUID:mcp-check-1\r\nSUMMARY:MCP import\r\nEND:VTODO\r\nEND:VCALENDAR\r\n", dry_run: true, workspace: 14 });
	await good(OWNER, "list_agents", {});
	await good(OWNER, "list_fields", { workspace: 14 });
	await good(OWNER, "list_assignees", { workspace: 14 });
	await good(OWNER, "list_statuses", { workspace: 14 });
	await good(OWNER, "update_status", { slug: "done", color: "#123456", workspace: 14 });
	const comment = JSON.parse((await good(OWNER, "add_comment", { task_id: tid, body: "MCP comment", workspace: 14 })).text);
	await good(OWNER, "list_comments", { task_id: tid, workspace: 14 });
	await good(OWNER, "list_activity", { task_id: tid, workspace: 14 });
	await good(OWNER, "delete_comment", { comment_id: comment.id, workspace: 14 });
	const upload = JSON.parse((await good(OWNER, "create_attachment_upload", { task_id: tid, filename: "note.txt", size: 5, content_type: "text/plain", workspace: 14 })).text);
	const attached = JSON.parse((await good(OWNER, "attach", { task_id: tid, upload_id: upload.upload_id, workspace: 14 })).text);
	await good(OWNER, "list_attachments", { task_id: tid, workspace: 14 });
	const gotAttachment = await good(OWNER, "get_attachment", { id: attached.id, workspace: 14 });
	assert.ok(gotAttachment.text.includes("text"), gotAttachment.text.slice(0, 200));
	const inline = await good(OWNER, "add_attachment", { task_id: tid, filename: "inline.txt", content_base64: Buffer.from("inline!").toString("base64"), content_type: "text/plain", workspace: 14 });
	const inlineId = JSON.parse(inline.text).id;
	await good(OWNER, "delete_attachment", { id: attached.id, workspace: 14 });
	await good(OWNER, "claim_task", { id: tid, lease_seconds: 60, workspace: 14 });
	await good(OWNER, "release_task", { id: tid, workspace: 14 });
	const assigned = JSON.parse((await good(OWNER, "create_task", { title: "Agent next", workspace: 14, assignee: 5 })).text);
	const next = await good(AGENT, "claim_next_task", { lease_seconds: 60, workspace: 14 });
	assert.ok(next.text.startsWith("{") || next.text === "No assigned tasks are waiting.", next.text.slice(0, 120));
	await good(OWNER, "move_to_workspace", { ids: [tid], to: 10, workspace: 14 });
	assert.equal((await one("SELECT workspace_id FROM tasks_task WHERE id = ?", tid)).workspace_id, 10);
	await good(OWNER, "delete_task", { id: tid, workspace: 10 });
	assert.equal(await one("SELECT id FROM tasks_task WHERE id = ?", tid), null);
	await good(OWNER, "claim_task", { id: assigned.id, lease_seconds: 60, workspace: 14 });
	assert.ok(inlineId > 0);
	console.log("PASS every tool once");

	// Every refusal that protects somebody.
	const challenge = await mcp("", { jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "list_workspaces", arguments: {} } });
	assert.equal(challenge.status, 401);
	assert.equal(challenge.headers.get("www-authenticate"), `Bearer error="invalid_token", error_description="Authentication required", resource_metadata="${ORIGIN}/.well-known/oauth-protected-resource/mcp"`);
	for (const t of [API_KEY, PHONE, "owner-wrong-resource", "owner-api-resource", "owner-no-scope", "owner-expired", "owner-device-grant", "owner-inactive", "not-a-token"]) {
		const r = await mcp(t, { jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "list_workspaces", arguments: {} } });
		assert.equal(r.status, 401, `${t}: ${r.status} ${r.text.slice(0, 120)}`);
	}
	const oldResource = await mcp("owner-old-resource", { jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "list_workspaces", arguments: {} } });
	assert.equal(oldResource.status, 200);
	const otherHost = await mcp("", { jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "list_workspaces", arguments: {} } }, {}, MCP);
	assert.equal(otherHost.status, 401);
	assert.ok(otherHost.headers.get("www-authenticate").includes(`${MCP}/.well-known/oauth-protected-resource/mcp`));
	await good(VIEWER, "list_tasks", { workspace: 14 });
	await refused(VIEWER, "create_task", { title: "No", workspace: 14 }, 403, "You can't change this workspace.");
	await refused(VIEWER, "update_task", { id: 100, title: "No", workspace: 14 }, 403, "You can't change this workspace.");
	await refused(VIEWER, "delete_task", { id: 100, workspace: 14 }, 403, "You can't change this workspace.");
	await refused(VIEWER, "move_task", { id: 100, new_status: "done", workspace: 14 }, 403, "You can't change this workspace.");
	await refused(VIEWER, "add_comment", { task_id: 100, body: "No", workspace: 14 }, 403, "You can't change this workspace.");
	await refused(VIEWER, "claim_task", { id: 100, workspace: 14 }, 403, "You can't change this workspace.");
	await refused(VIEWER, "release_task", { id: 100, workspace: 14 }, 403, "You can't change this workspace.");
	await refused(VIEWER, "reorder_tasks", { ids: [100], workspace: 14 }, 403, "You can't change this workspace.");
	await refused(VIEWER, "update_status", { slug: "done", color: "#ffffff", workspace: 14 }, 403, "You can't change this workspace.");
	await refused(VIEWER, "create_project", { name: "No", workspace: 14 }, 403, "You can't change this workspace.");
	await refused(VIEWER, "delete_project", { project: 30, workspace: 14 }, 403, "You can't change this workspace.");
	await refused(VIEWER, "delete_attachment", { id: 500, workspace: 14 }, 403, "You can't change this workspace.");
	await refused(OUTSIDER, "list_tasks", { workspace: 14 }, 404, "No such workspace.");
	await refused(OUTSIDER, "get_task", { id: 100, workspace: 14 }, 404, "No such workspace.");
	await refused(OUTSIDER, "create_task", { title: "No", workspace: 14 }, 404, "No such workspace.");
	await refused(MEMBER, "list_tasks", { workspace: 13 }, 404, "No such workspace.");
	await refused(MEMBER, "update_status", { slug: "done", color: "#ffffff", workspace: 14 }, 403, "You can't change this workspace.");
	await refused(AGENT, "update_status", { slug: "done", color: "#ffffff", workspace: 14 }, 403, "You can't change this workspace.");
	await refused(AGENT, "list_tasks", { workspace: 14, act_as: 8 }, 403, "An agent can't act as another agent.");
	await good(OWNER, "list_tasks", { workspace: 14, act_as: 5 });
	await good(OWNER, "list_tasks", { workspace: "Team" });
	await refused(OWNER, "list_tasks", { workspace: 14, act_as: 999 }, 403, "You have no agent with id 999.");
	await refused(OWNER, "list_tasks", { workspace: 14, act_as: "Missing" }, 404, 'You have no agent named "Missing".');
	await refused(MEMBER, "delete_attachment", { id: 500, workspace: 14 }, 403, "Only its uploader or an owner can delete this file.");
	const mine = JSON.parse((await good(OWNER, "add_comment", { task_id: 100, body: "Mine", workspace: 14 })).text);
	await refused(MEMBER, "delete_comment", { comment_id: mine.id, workspace: 14 }, 403, "Only its author or an owner can delete this comment.");
	const badArgs = await callTool(OWNER, "create_task", { workspace: 14 });
	assert.equal(badArgs.isError, true);
	assert.equal(badArgs.text, "Error executing tool create_task: title is required.");
	const twoBad = await callTool(OWNER, "update_task", { title: 5, workspace: 14 });
	assert.equal(twoBad.isError, true);
	assert.equal(twoBad.text, "Error executing tool update_task: id is required; title has to be text.");
	const unknown = await callTool(OWNER, "no_such_tool", {});
	assert.equal(unknown.isError, true);
	assert.equal(unknown.text, "Unknown tool: no_such_tool");
	console.log("PASS every refusal that protects somebody");

	// A repeated request with a client key changes things only once.
	const taskCount = async () => (await one("SELECT COUNT(*) AS n FROM tasks_task")).n;
	let before = await taskCount();
	const key = { "idempotency-key": "mcp-check-once" };
	const first = await good(OWNER, "create_task", { title: "Once", workspace: 14 }, key);
	const second = await good(OWNER, "create_task", { title: "Once", workspace: 14 }, key);
	assert.equal(first.text, second.text);
	assert.equal(await taskCount(), before + 1);
	const other = await good(OWNER, "create_task", { title: "Once other", workspace: 14 }, key);
	assert.notEqual(JSON.parse(other.text).id, JSON.parse(first.text).id);
	assert.equal(await taskCount(), before + 2);
	const parallelKey = { "idempotency-key": "mcp-check-parallel" };
	const body = { title: "Parallel once", workspace: 14 };
	const [p1, p2] = await Promise.all([
		mcp(OWNER, { jsonrpc: "2.0", id: 901, method: "tools/call", params: { name: "create_task", arguments: body } }, parallelKey),
		mcp(OWNER, { jsonrpc: "2.0", id: 902, method: "tools/call", params: { name: "create_task", arguments: body } }, parallelKey),
	]);
	assert.equal(p1.status, 200);
	assert.equal(p2.status, 200);
	assert.equal(p1.json.result.content[0].text, p2.json.result.content[0].text);
	assert.equal(await taskCount(), before + 3);
	const refusedKey = { "idempotency-key": "mcp-check-refused" };
	const rbad = await callTool(OWNER, "create_task", { title: "", workspace: 14 }, refusedKey);
	assert.equal(rbad.text, "Error 400: title: This field may not be blank.");
	assert.equal(await taskCount(), before + 3);
	await good(OWNER, "create_task", { title: "Valid after", workspace: 14 }, refusedKey);
	assert.equal(await taskCount(), before + 4);
	console.log("PASS a repeated request with a client key changes things only once");

	// Two people at once: a claim has one holder, and two comments are both kept.
	const claimTask = JSON.parse((await good(OWNER, "create_task", { title: "Claim race", workspace: 14 })).text);
	const [c1, c2] = await Promise.all([
		callTool(OWNER, "claim_task", { id: claimTask.id, lease_seconds: 60, workspace: 14 }),
		callTool(MEMBER, "claim_task", { id: claimTask.id, lease_seconds: 60, workspace: 14 }),
	]);
	const claimTexts = [c1.text, c2.text];
	assert.equal(claimTexts.filter((t) => t.startsWith("Error 409: Claimed by ")).length, 1, claimTexts.join(" | "));
	assert.equal(claimTexts.filter((t) => t.startsWith("{")).length, 1);
	const holder = await one("SELECT claimed_by_id FROM tasks_task WHERE id = ?", claimTask.id);
	assert.ok([1, 2].includes(holder.claimed_by_id), String(holder.claimed_by_id));
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskactivity WHERE task_pk = ? AND action = 'claimed'", claimTask.id)).n, 1);
	const beforeComments = (await one("SELECT COUNT(*) AS n FROM tasks_taskcomment WHERE task_id = 100")).n;
	const [m1, m2] = await Promise.all([
		callTool(OWNER, "add_comment", { task_id: 100, body: "At once owner", workspace: 14 }),
		callTool(MEMBER, "add_comment", { task_id: 100, body: "At once member", workspace: 14 }),
	]);
	assert.equal(m1.isError, false);
	assert.equal(m2.isError, false);
	assert.ok(!m1.text.startsWith("Error "), m1.text.slice(0, 120));
	assert.ok(!m2.text.startsWith("Error "), m2.text.slice(0, 120));
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskcomment WHERE task_id = 100")).n, beforeComments + 2);
	assert.equal((await one("SELECT COUNT(*) AS n FROM vtodo_sure")).n, 0);
	console.log("PASS two people at once");
} finally {
	await mf.dispose();
}
