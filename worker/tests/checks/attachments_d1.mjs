// Attachments on D1: direct uploads, multipart uploads, idempotent finishes, deletion through the clock and disabled uploads.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import http from "node:http";
import { startD1 } from "../d1.mjs";

const ORIGIN = "https://todo.crowder.cloud", NOW = 1793519100;
let nextId = 1;
const files = new Map();
const state = { failDelete: false, deleted: [] };
const server = http.createServer(async (req, res) => {
	const chunks = [];
	for await (const c of req) chunks.push(c);
	const body = Buffer.concat(chunks);
	const url = new URL(req.url, "http://x");
	const reply = (status, obj) => { res.statusCode = status; if (obj === undefined) return res.end(); res.setHeader("content-type", "application/json"); res.end(JSON.stringify(obj)); };
	const err = (status, code, message) => reply(status, { error: { code, message } });
	if (url.pathname === "/v1/uploads" && req.method === "POST") {
		assert.equal(req.headers.authorization, "Bearer vup-key");
		const info = JSON.parse(body.toString("utf8"));
		const id = `00000000-0000-4000-8000-${String(nextId++).padStart(12, "0")}`;
		const file = { id, owner: info.owner, filename: info.filename, content_type: info.content_type, size: info.size, status: "pending", uploaded: false };
		files.set(id, file);
		return reply(201, { file, upload_url: `http://127.0.0.1:${server.address().port}/bucket/${id}`, upload_method: "PUT", upload_headers: { "Content-Type": info.content_type }, expires_at: "2030-01-01T00:00:00Z" });
	}
	if (url.pathname.startsWith("/bucket/") && req.method === "PUT") {
		const f = files.get(url.pathname.slice("/bucket/".length));
		if (!f) return reply(404, {});
		f.uploaded = body.length === f.size;
		return reply(200, { ok: true });
	}
	let m = /^\/v1\/files\/([^/]+)$/.exec(url.pathname);
	if (m && req.method === "GET") {
		const f = files.get(m[1]);
		return f ? reply(200, { id: f.id, owner: f.owner, filename: f.filename, content_type: f.content_type, size: f.size, status: f.uploaded ? "ready" : "pending" }) : err(404, "not_found", "gone");
	}
	if (m && req.method === "DELETE") {
		if (state.failDelete) return err(500, "error", "nope");
		if (!files.has(m[1])) return err(404, "not_found", "gone");
		files.delete(m[1]);
		state.deleted.push(m[1]);
		return reply(204);
	}
	m = /^\/v1\/files\/([^/]+)\/complete$/.exec(url.pathname);
	if (m && req.method === "POST") {
		const f = files.get(m[1]);
		if (!f) return err(404, "not_found", "gone");
		if (!f.uploaded) return err(409, "upload_missing", "nothing uploaded");
		f.status = "ready";
		return reply(200, { id: f.id, owner: f.owner, filename: f.filename, content_type: f.content_type, size: f.size, status: "ready" });
	}
	m = /^\/v1\/files\/([^/]+)\/url$/.exec(url.pathname);
	if (m && req.method === "GET") {
		const f = files.get(m[1]);
		if (!f) return err(404, "not_found", "gone");
		return reply(200, { url: `https://download.test/${m[1]}?disposition=${url.searchParams.get("disposition") ?? "attachment"}` });
	}
	err(404, "not_found", "no route");
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const base = `http://127.0.0.1:${server.address().port}`;
async function outside(request) {
	const url = new URL(request.url);
	if (url.hostname === "vupload.internal") {
		const headers = {}; for (const [k, v] of request.headers) if (k !== "host") headers[k] = v;
		const body = request.method === "GET" || request.method === "HEAD" ? undefined : Buffer.from(await request.arrayBuffer());
		return fetch(`${base}${url.pathname}${url.search}`, { method: request.method, headers, body, redirect: "manual" });
	}
	// The PUT to an upload address goes straight to the stand-in.
	const body = request.method === "GET" || request.method === "HEAD" ? undefined : Buffer.from(await request.arrayBuffer());
	return fetch(request.url, { method: request.method, headers: request.headers, body, redirect: "manual" });
}
const seed = [
	`INSERT INTO users_user (id,password,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',0,'owner','Owner','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)`,
	`INSERT INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (10,'Personal','personal','2026-01-01T00:00:00Z',1)`,
	`INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner','2026-01-01T00:00:00Z',1,10)`,
	`INSERT INTO tasks_taskstatus (name,slug,"order",color,is_done,workspace_id) VALUES ('To Do','todo',0,'',0,10),('Done','done',1,'',1,10)`,
	`INSERT INTO tasks_task (id,title,notes,status,"order",tags,created_at,updated_at,is_archived,recurrence_from,previous_status,workspace_id,ical_uid,field_values,field_reasons) VALUES (100,'Task','','todo',0,'[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',0,'completion','',10,'u100','{}','{}')`,
	`INSERT INTO tasks_taskcomment (id,body,created_at,task_id,author_id) VALUES (600,'Comment','2026-01-01T00:00:00Z',100,1)`,
	`INSERT INTO authtoken_token (key,created,user_id) VALUES ('tok1','2026-01-01T00:00:00Z',1)`,
	`INSERT INTO attachments_attachment (id,file_id,original_name,content_type,size,created_at,task_id,uploaded_by_id,workspace_id,vupload_owner) VALUES (500,'11111111-1111-4111-8111-111111111111','seed.txt','text/plain',10,'2026-01-01T00:00:00Z',100,1,10,'workspace:10')`,
];
const { mf, db } = await startD1({ env: { VTODO_PUBLIC_URL: ORIGIN, VUPLOAD_URL: "https://vupload.internal", VUPLOAD_APP_KEY: "vup-key" }, rows: seed, outside });
const send = (method, path, body, headers = {}) => mf.dispatchFetch(ORIGIN + path, {
	method, body: body === undefined ? undefined : typeof body === "string" || Buffer.isBuffer(body) ? body : JSON.stringify(body), redirect: "manual",
	headers: { "x-vtodo-now": String(NOW), origin: ORIGIN, "sec-fetch-site": "same-origin", authorization: "Token tok1", ...(body && typeof body !== "string" && !Buffer.isBuffer(body) ? { "content-type": "application/json" } : {}), ...headers },
});
const one = async (sql) => db.prepare(sql).first();
const startUpload = async (filename, data, comment) => {
	let r = await send("POST", "/api/v1/tasks/100/attachments/start/", { filename: `${filename}.txt`, content_type: "text/plain", size: data.length });
	assert.equal(r.status, 201);
	const up = await r.json();
	assert.equal(up.upload_method, "PUT");
	r = await fetch(up.upload_url, { method: "PUT", headers: up.upload_headers, body: data });
	assert.equal(r.status, 200);
	if (comment === undefined) return up.file_id;
	return { file_id: up.file_id, comment };
};
try {
	// Direct upload: start, the browser's PUT, finish, then finish again and check history has one line.
	const fileId = await startUpload("a", "hello");
	let r = await send("POST", "/api/v1/tasks/100/attachments/finish/", { file_id: fileId });
	assert.equal(r.status, 201);
	const att = await r.json();
	assert.equal(att.filename, "a.txt");
	assert.equal(att.size, 5);
	assert.equal(att.uploaded_by, 1);
	assert.equal(att.is_image, false);
	r = await send("POST", "/api/v1/tasks/100/attachments/finish/", { file_id: fileId });
	assert.equal(r.status, 201);
	assert.equal((await r.json()).id, att.id);
	assert.equal((await one(`SELECT COUNT(*) AS n FROM attachments_attachment WHERE task_id = 100 AND file_id = '${fileId}'`)).n, 1);
	assert.equal((await one(`SELECT COUNT(*) AS n FROM tasks_taskactivity WHERE action = 'attached' AND task_id = 100`)).n, 1);
	r = await send("GET", "/api/v1/tasks/100/attachments/");
	assert.equal(r.status, 200);
	assert.equal((await r.json()).length, 2);
	r = await send("GET", `/api/v1/attachments/${att.id}/`);
	assert.equal(r.status, 200);
	r = await send("GET", `/api/v1/attachments/${att.id}/download/?redirect=false`);
	assert.equal(r.status, 200);
	assert.match((await r.json()).url, /^https:\/\/download\.test\//);
	r = await send("GET", `/api/v1/attachments/${att.id}/download/`);
	assert.equal(r.status, 302);
	assert.match(r.headers.get("location"), /^https:\/\/download\.test\//);
	console.log("PASS a direct upload attaches once, is listed, found and downloaded");

	// A comment attachment carries the comment id.
	const cFile = await startUpload("b", "abc", 600);
	r = await send("POST", "/api/v1/tasks/100/attachments/finish/", { file_id: cFile.file_id, comment: cFile.comment });
	assert.equal(r.status, 201);
	const cAtt = await r.json();
	assert.equal(cAtt.comment, 600);
	r = await send("GET", "/api/v1/tasks/100/attachments/");
	assert.ok((await r.json()).some((a) => a.id === cAtt.id && a.comment === 600));
	console.log("PASS a finished upload can belong to one of the task's comments");

	// An uploaded file whose row can't be written stays pending: vUpload sweeps pending uploads itself.
	const orphanId = await startUpload("orphan", "abc");
	assert.equal(files.get(orphanId).status, "pending");
	r = await send("POST", "/api/v1/tasks/100/attachments/finish/", { file_id: orphanId, comment: 99999 });
	assert.equal(r.status, 400);
	assert.equal(files.get(orphanId).status, "pending");
	assert.equal(files.get(orphanId).uploaded, true);
	console.log("PASS a file whose row can't be written is left pending for vUpload to sweep");

	// Multipart upload, including one large enough to matter, creates the row and relays the bytes.
	const boundary = "----vtodo-attach-check";
	const big = Buffer.alloc(1024 * 1024, 97);
	const mpBody = Buffer.concat([
		Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="file"; filename="big.txt"\r\nContent-Type: text/plain\r\n\r\n`),
		big, Buffer.from(`\r\n--${boundary}--\r\n`),
	]);
	r = await send("POST", "/api/v1/tasks/100/attachments/", mpBody, { "content-type": `multipart/form-data; boundary=${boundary}` });
	const bigText = await r.text();
	assert.equal(r.status, 201, bigText);
	const bigAtt = JSON.parse(bigText);
	assert.deepEqual([bigAtt.filename, bigAtt.size], ["big.txt", 1048576]);
	assert.equal((await one(`SELECT COUNT(*) AS n FROM attachments_attachment WHERE id = ${bigAtt.id}`)).n, 1);
	console.log("PASS multipart upload relays the bytes and saves the file");

	// Two finishes at once make one attachment and one history line.
	const raceFile = await startUpload("race", "hello");
	const finishes = await Promise.all([send("POST", "/api/v1/tasks/100/attachments/finish/", { file_id: raceFile }), send("POST", "/api/v1/tasks/100/attachments/finish/", { file_id: raceFile })]);
	const raceTexts = await Promise.all(finishes.map((x) => x.text()));
	const raceBodies = raceTexts.map((t) => JSON.parse(t));
	assert.ok(finishes.every((x) => x.status === 201), JSON.stringify(finishes.map((x) => x.status)));
	assert.equal(raceBodies[0].id, raceBodies[1].id);
	assert.equal((await one(`SELECT COUNT(*) AS n FROM attachments_attachment WHERE file_id = '${raceFile}'`)).n, 1);
	assert.equal((await one(`SELECT COUNT(*) AS n FROM tasks_taskactivity WHERE action = 'attached' AND new_value = 'race.txt'`)).n, 1);
	console.log("PASS two finishes at once make one attachment");

	// Deleting queues the file; while queued a finish is refused; the clock then removes the bytes and the queue row.
	r = await send("DELETE", `/api/v1/attachments/${att.id}/`);
	assert.equal(r.status, 204);
	assert.equal((await one(`SELECT COUNT(*) AS n FROM attachments_pendingdeletion WHERE kind = 'file' AND target = '${fileId}'`)).n, 1);
	r = await send("POST", "/api/v1/tasks/100/attachments/finish/", { file_id: fileId });
	assert.equal(r.status, 404);
	await db.prepare("INSERT INTO jobs (name, due) VALUES ('files', 0), ('google', 99999999999), ('clean-up', 99999999999), ('export', 99999999999) ON CONFLICT (name) DO UPDATE SET due = excluded.due").run();
	await send("GET", "/clock", undefined, { "x-clock": "1" });
	assert.equal((await one(`SELECT COUNT(*) AS n FROM attachments_pendingdeletion WHERE target = '${fileId}'`)).n, 0);
	assert.ok(state.deleted.includes(fileId));
	r = await send("POST", "/api/v1/tasks/100/attachments/finish/", { file_id: fileId });
	assert.equal(r.status, 404);
	console.log("PASS deleting queues the file, the clock deletes it, and finishing it stays refused");

	// An upload whose owner is another workspace is refused without completing it.
	const foreign = await startUpload("other", "hello");
	files.get(foreign).owner = "workspace:99";
	r = await send("POST", "/api/v1/tasks/100/attachments/finish/", { file_id: foreign });
	assert.equal(r.status, 404);
	assert.equal((await r.json()).detail, "That upload wasn't found.");
} finally { await mf.dispose(); }

// Uploads off: lists and metadata still answer, creating and downloading don't.
const off = await startD1({ env: { VTODO_PUBLIC_URL: ORIGIN }, rows: seed, outside });
try {
	const sendOff = (method, path, body, headers = {}) => off.mf.dispatchFetch(ORIGIN + path, { method, body: body === undefined ? undefined : JSON.stringify(body), redirect: "manual", headers: { "x-vtodo-now": String(NOW), origin: ORIGIN, "sec-fetch-site": "same-origin", authorization: "Token tok1", ...(body ? { "content-type": "application/json" } : {}), ...headers } });
	let r = await sendOff("GET", "/api/v1/tasks/100/attachments/");
	assert.equal(r.status, 200);
	r = await sendOff("POST", "/api/v1/tasks/100/attachments/start/", { filename: "a.txt", content_type: "text/plain", size: 3 });
	assert.equal(r.status, 400);
	assert.equal((await r.json()).detail, "Attachments aren't available on this server.");
	r = await sendOff("GET", "/api/v1/attachments/500/download/");
	assert.equal(r.status, 503);
	assert.equal((await r.json()).detail, "Attachments aren't available right now.");
	console.log("PASS with uploads off metadata still answers and uploads and downloads are refused");
} finally { await off.mf.dispose(); server.close(); }
