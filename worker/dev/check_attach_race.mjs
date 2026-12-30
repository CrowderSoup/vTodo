// Point 7: attach -> delete attachment -> finish the same upload before the outbox
// runs must not leave attachment metadata whose file bytes are gone.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import http from "node:http";
import { start } from "./local.mjs";

let checks = 0;
const ok = (cond, msg, more = "") => {
  checks++;
  if (!cond) { console.error("FAIL", msg, typeof more === "string" ? more : JSON.stringify(more)); throw new Error(msg); }
};
const state = { deleteFails: true, files: new Map(), complete: new Set(), next: 1 };
const server = http.createServer(async (req, res) => {
  let body = "";
  for await (const c of req) body += c;
  const send = (st, obj) => { res.statusCode = st; if (obj === undefined) { res.end(); return; } res.setHeader("content-type", "application/json"); res.end(JSON.stringify(obj)); };
  if (req.url === "/v1/uploads" && req.method === "POST") {
    const info = JSON.parse(body);
    const id = `11111111-1111-4111-8111-${String(state.next++).padStart(12, "0")}`;
    state.files.set(id, { id, owner: info.owner, filename: info.filename, content_type: info.content_type, size: info.size });
    send(201, { file: { id, owner: info.owner, filename: info.filename, content_type: info.content_type, size: info.size }, upload_url: "https://upload.invalid/put", upload_method: "PUT", upload_headers: { "Content-Type": info.content_type }, expires_at: "2030-01-01T00:00:00Z" });
    return;
  }
  let m = /^\/v1\/files\/([^/]+)$/.exec(req.url);
  if (m && req.method === "GET") {
    const f = state.files.get(m[1]);
    if (!f) { send(404, { error: { code: "not_found", message: "gone" } }); return; }
    send(200, f); return;
  }
  m = /^\/v1\/files\/([^/]+)\/complete$/.exec(req.url);
  if (m && req.method === "POST") {
    const f = state.files.get(m[1]);
    if (!f) { send(404, { error: { code: "not_found", message: "gone" } }); return; }
    state.complete.add(m[1]);
    send(200, f); return;
  }
  m = /^\/v1\/files\/([^/]+)$/.exec(req.url);
  if (m && req.method === "DELETE") {
    if (state.deleteFails) { send(500, { error: { code: "error", message: "temporary" } }); return; }
    state.files.delete(m[1]); state.complete.delete(m[1]);
    send(204); return;
  }
  send(404, { error: "no route" });
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const base = `http://127.0.0.1:${server.address().port}`;
const ctx = await start({
  autoOpen: true,
  env: { TEST_MODE: "1", VUPLOAD_FAKE_URL: base, VUPLOAD_URL: "https://vupload.internal", VUPLOAD_APP_KEY: "vup-test" },
});
try {
  const statements = [
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',NULL,0,'alice','Alice','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (14,'Personal','personal','2026-01-01T00:00:00Z',1)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner','2026-01-01T00:00:00Z',1,14)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (1,'To Do','todo',0,'',0,14,1)",
    "INSERT OR REPLACE INTO authtoken_token (key,created,user_id) VALUES ('tok1','2026-01-01T00:00:00Z',1)",
  ];
  let r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: 99600, name: "attach_seed", statements }]) }, { "x-vtodo-now": "1800000000" });
  ok(r.status === 200 && r.json.ok, "seed attach race data", r.text);
  const auth = { authorization: "Token tok1", "x-vtodo-now": "1800000000" };
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Attach target" }, auth);
  ok(r.status === 201, "create task", r.text);
  const taskId = r.json.id;
  r = await ctx.call("POST", `api/v1/tasks/${taskId}/attachments/start/`, { filename: "a.txt", content_type: "text/plain", size: 5 }, auth);
  ok(r.status === 201 && r.json.file_id, "start upload", r.text);
  const fileId = r.json.file_id;
  r = await ctx.call("POST", `api/v1/tasks/${taskId}/attachments/finish/`, { file_id: fileId }, auth);
  ok(r.status === 201 && r.json.id, "first finish attaches", r.text);
  const attId = r.json.id;
  r = await ctx.call("POST", `api/v1/tasks/${taskId}/attachments/finish/`, { file_id: fileId }, auth);
  ok(r.status === 201 && r.json.id === attId, "idempotent finish returns same attachment", r.text);
  r = await ctx.call("DELETE", `api/v1/attachments/${attId}/`, undefined, auth);
  ok(r.status === 204, "delete attachment queues outbox", r.text);
  const pending = await ctx.call("POST", "_load/dump", { table: "attachments_pendingdeletion", after: "", limit: 10 }, { "x-loader-token": "test-loader-secret" });
  ok(pending.json.rows.some((row) => row[1] === "file" && row[2] === fileId), "outbox still pending after failed delete", pending.text);
  r = await ctx.call("POST", `api/v1/tasks/${taskId}/attachments/finish/`, { file_id: fileId }, auth);
  ok(r.status === 404, "finish after delete is refused while outbox pending", `${r.status} ${r.text}`);
  let list = await ctx.call("GET", `api/v1/tasks/${taskId}/attachments/`, undefined, auth);
  ok(list.status === 200 && list.json.length === 0, "no attachment metadata resurrected", list.text);
  // Outbox succeeds later and removes the bytes; finishing still cannot resurrect metadata.
  state.deleteFails = false;
  r = await ctx.call("POST", "_test/outbox", {}, { "x-loader-token": "test-loader-secret" });
  ok(r.status === 200 && r.json.processed === 1, "outbox deletion processed", r.text);
  r = await ctx.call("POST", `api/v1/tasks/${taskId}/attachments/finish/`, { file_id: fileId }, auth);
  ok(r.status === 404, "finish after outbox deletion still refused", `${r.status} ${r.text}`);
  list = await ctx.call("GET", `api/v1/tasks/${taskId}/attachments/`, undefined, auth);
  ok(list.status === 200 && list.json.length === 0 && !state.files.has(fileId), "no metadata and bytes deleted", list.text);
  console.log(`${checks} attach-delete-finish checks`);
} catch (e) {
  console.error("ATTACH RACE ERROR:", e?.message ?? e);
  process.exitCode = 1;
} finally {
  server.close();
  await ctx.mf.dispose();
}
