// Stored tags that are not all text still open the Board, the List and the task panel.
import crypto from "node:crypto";
import { gunzipSync } from "node:zlib";
import { start } from "../local.mjs";

let checks = 0;
const ok = (cond, msg, more = "") => {
  checks++;
  if (!cond) { console.error("FAIL", msg, typeof more === "string" ? more : JSON.stringify(more)); throw new Error(msg); }
};
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const NOW = 1767225600;
const ctx = await start({ autoOpen: true, env: { TEST_MODE: "1" } });
async function raw(path, headers = {}) {
  const r = await ctx.mf.dispatchFetch("http://localhost/" + path.replace(/^\//, ""), { headers, redirect: "manual" });
  let bytes = new Uint8Array(await r.arrayBuffer());
  if (bytes.length > 2 && bytes[0] === 0x1f && bytes[1] === 0x8b) bytes = new Uint8Array(gunzipSync(bytes));
  const text = new TextDecoder().decode(bytes);
  let json = null;
  try { json = JSON.parse(text); } catch {}
  return { status: r.status, headers: r.headers, bytes, text, json };
}
try {
  const statements = [
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',NULL,0,'alice','Alice','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (14,'Personal','personal','2026-01-01T00:00:00Z',1)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner','2026-01-01T00:00:00Z',1,14)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (1,'To Do','todo',0,'',0,14,1)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (2,'Done','done',1,'',1,14,1)",
    "INSERT OR REPLACE INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (1,'Board','2026-01-01T00:00:00Z',14,1)",
    "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (600,'Weird tags task','','todo',0,NULL,'[1,null,\"x\",2.5,true]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,1,0,NULL,'completion','',NULL,NULL,14,NULL,NULL,NULL,'u600',NULL,'{}','{}')",
    `INSERT OR REPLACE INTO django_session (session_key,session_data,expire_date) VALUES ('${sha("sessWeird")}','{"user_id":1,"active_workspace_id":14}','2030-01-01T00:00:00Z')`,
  ];
  let r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: 99802, name: "tags_http_seed", statements }]) }, { "x-vtodo-now": String(NOW) });
  ok(r.status === 200 && r.json?.ok === true, "seed non-text tags task", r.text);
  const headers = { cookie: "__Host-sessionid=sessWeird", origin: "https://todo.crowder.cloud", "x-vtodo-now": String(NOW) };
  r = await raw("board/", headers);
  ok(r.status === 200 && r.text.includes("Weird tags task"), "board opens with non-text tags", `${r.status} ${r.text.slice(0, 200)}`);
  r = await raw("list/", headers);
  ok(r.status === 200 && r.text.includes("Weird tags task"), "list opens with non-text tags", `${r.status} ${r.text.slice(0, 200)}`);
  r = await raw("board/tasks/600/panel/", { ...headers, "hx-request": "true" });
  ok(r.status === 200 && r.bytes.length > 0, "task panel opens with non-text tags", `${r.status} ${r.text.slice(0, 200)}`);
  console.log(`${checks} non-text tag page checks`);
} catch (e) {
  console.error("TAGS CHECK ERROR:", e?.message ?? e);
  process.exitCode = 1;
} finally {
  await ctx.mf.dispose();
}
