// L3: bulk Complete chooses the workspace's own is_done status, not a status
// whose slug happens to be "done". A workspace with only "finished" done status.
import crypto from "node:crypto";
import { start } from "./local.mjs";

let checks = 0;
const ok = (cond, msg, more = "") => {
  checks++;
  if (!cond) { console.error("FAIL", msg, typeof more === "string" ? more : JSON.stringify(more)); throw new Error(msg); }
};
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const ctx = await start({ autoOpen: true, env: { TEST_MODE: "1" } });
try {
  const stmts = [
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',NULL,0,'alice','Alice','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (20,'Finished Workspace','personal','2026-01-01T00:00:00Z',1)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (20,'owner','2026-01-01T00:00:00Z',1,20)",
    "INSERT OR REPLACE INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (20,'Finished Board','2026-01-01T00:00:00Z',20,1)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (201,'Open','open',0,'',0,20,1)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (202,'Finished','finished',1,'',1,20,1)",
    "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (500,'Bulk me','','open',0,NULL,'[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,1,0,NULL,'completion','',NULL,NULL,20,NULL,NULL,NULL,'u500',NULL,'{}','{}')",
    `INSERT OR REPLACE INTO django_session (session_key,session_data,expire_date) VALUES ('${sha("sessL3")}','{"user_id":1,"active_workspace_id":20}','2030-01-01T00:00:00Z')`,
  ];
  let r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: 99720, name: "bulk_done_seed", statements: stmts }]) }, { "x-vtodo-now": "1800000000" });
  ok(r.status === 200 && r.json.ok, "seed workspace with a finished done status", r.text);
  const csrf = "a".repeat(64);
  const h = {
    cookie: `__Host-sessionid=sessL3; __Host-csrftoken=${csrf}`,
    origin: "https://todo.crowder.cloud", "x-csrftoken": csrf, "x-vtodo-now": "1800000000",
    "content-type": "application/x-www-form-urlencoded",
  };
  const body = new URLSearchParams({ board_id: "20", action: "complete", task_ids: "500" }).toString();
  const res = await ctx.mf.dispatchFetch("http://localhost/list/bulk/", { method: "POST", headers: h, body, redirect: "manual" });
  const text = await res.text();
  const trigger = res.headers.get("hx-trigger") ?? "";
  r = { status: res.status, text, trigger };
  ok(r.status === 200 && trigger.includes("Completed 1 task") && !trigger.includes("Pick a status."),
    "bulk Complete uses the workspace's is_done status", { status: r.status, trigger, text: r.text.slice(0, 300) });
  const dump = await ctx.call("POST", "_load/dump", { table: "tasks_task", after: "", limit: 20 }, { "x-loader-token": "test-loader-secret" });
  const cols = dump.json.columns;
  const row = Object.fromEntries(cols.map((c, i) => [c, dump.json.rows.find((x) => x[cols.indexOf("id")] === 500)[i]]));
  ok(row.status === "finished" && row.previous_status === "open" && row.completed_at !== null,
    "task is in finished with completed_at and previous status", row);
  console.log(`${checks} bulk-done checks`);
} catch (e) {
  console.error("BULK DONE ERROR:", e?.message ?? e);
  process.exitCode = 1;
} finally {
  await ctx.mf.dispose();
}
