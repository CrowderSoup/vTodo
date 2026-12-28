// T5 for the web pages: every object call a page or web action makes stays under 100 ms with
// 20,000 tasks in one workspace. Timed inside the object (x-bench-ops, worker.js), so without
// the drawing of HTML, which the Worker does. The fastest of four calls
// after a first one: other programs on this machine can only make a call look slower.
//   node dev/check_t5_web.mjs [--show]
import crypto from "node:crypto";
import { gunzipSync } from "node:zlib";
import { start } from "./local.mjs";

const NOW = 1800000000, N = 20000, LIMIT = 100, show = process.argv.includes("--show");
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const csrf = "c".repeat(32), origin = "https://todo.crowder.cloud", T = "'2026-01-01T00:00:00Z'";
const ctx = await start({ autoOpen: true, env: { TEST_MODE: "1", SECRET_KEY: "t5-web-secret-key-0123456789abcdef" } });
let checks = 0;
const slow = [], broken = [];
const cookie = `__Host-sessionid=sess1; __Host-csrftoken=${csrf}`;
async function ask(method, path, fields) {
  const headers = { cookie, origin, "x-csrftoken": csrf, "x-vtodo-now": String(NOW), "x-bench": "1" };
  let body;
  if (method === "POST") { const json = typeof fields === "string"; headers["content-type"] = json ? "application/json" : "application/x-www-form-urlencoded"; body = json ? fields : new URLSearchParams(fields ?? {}).toString(); }
  const r = await ctx.mf.dispatchFetch(`${origin}/${path}`, { method, headers, body, redirect: "manual" });
  const bytes = Buffer.from(await r.arrayBuffer());
  const text = (bytes[0] === 0x1f && bytes[1] === 0x8b ? gunzipSync(bytes) : bytes).toString();
  return { status: r.status, text, trigger: r.headers.get("hx-trigger"), ops: (r.headers.get("x-bench-ops") ?? "").split(" ").filter(Boolean).map((x) => { const [op, ms] = x.split("="); return [op, Number(ms)]; }) };
}
// `make(i)` gives the address and fields of call i, so a write always has something to change.
async function measure(name, method, make, want = [200, 204, 302]) {
  const per = new Map();
  let r;
  for (let i = 0; i < 5; i++) {
    const [path, fields] = make(i);
    r = await ask(method, path, fields);
    checks++;
    if (show && /vtodoToast/.test(r.trigger ?? "") && i === 4) console.log(`  ${r.trigger.slice(0, 100)}`);
    if (!want.includes(r.status)) { broken.push(`${name}: ${r.status} ${r.text.replace(/\s+/g, " ").slice(0, 160)}`); return; }
    if (i > 0) r.ops.forEach(([op, ms], k) => { const key = `${k}:${op}`; per.set(key, [...(per.get(key) ?? []), ms]); });
  }
  if (!per.size) broken.push(`${name}: no object call was timed`);
  const line = [];
  for (const [key, all] of per) {
    const ms = Math.min(...all);
    checks++;
    line.push(`${key.split(":")[1]} ${ms}`);
    if (ms > LIMIT) slow.push(`${name}: ${key.split(":")[1]} takes ${ms} ms`);
  }
  if (show) console.log(`${name}: ${line.join(", ")} (${r.text.length} bytes)`);
}
try {
  let version = 95100;
  const seed = async (statements) => {
    const r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: version++, name: "t5_web", statements }]) }, { "x-vtodo-now": String(NOW) });
    if (r.status !== 200) throw new Error(`seed: ${r.text}`);
  };
  const range = (n) => `WITH RECURSIVE a(x) AS (SELECT 0 UNION ALL SELECT x+1 FROM a WHERE x < ${n - 1})`;
  await seed([
    ...[[1, "alice", "human", "NULL"], [2, "bo", "human", "NULL"], [3, "robot", "agent", "1"]].map(([id, n, k, p]) =>
      `INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (${id},'!',NULL,0,'${n}','${n}','',1,0,${T},'Europe/Amsterdam','${k}',${p})`),
    `INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (14,'Personal','personal',${T},1)`,
    `INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (15,'Shared','shared',${T},NULL)`,
    `INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner',${T},1,14)`,
    `INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (2,'owner',${T},1,15)`,
    `INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (3,'member',${T},2,15)`,
    `INSERT OR REPLACE INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (14,'P',${T},14,1)`,
    `INSERT OR REPLACE INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (15,'S',${T},15,1)`,
    ...[14, 15].flatMap((ws) => ["backlog", "todo", "in_progress", "done"].map((slug, i) =>
      `INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,"order",color,is_done,workspace_id,user_id) VALUES (${ws * 10 + i},'${slug}','${slug}',${i},'',${slug === "done" ? 1 : 0},${ws},1)`)),
    `${range(20)} INSERT INTO tasks_project (id,name,color,is_archived,created_at,created_by_id,workspace_id) SELECT 100+x, 'Project ' || x, '', 0, ${T}, 1, 15 FROM a`,
    `INSERT INTO tasks_taskfield (id,name,kind,options,ask_reason,"order",created_at,workspace_id) VALUES (1,'Impact','text','[]',0,0,${T},15)`,
    `INSERT INTO boards_savedfilter (id,name,filter_config,created_at,board_id) VALUES (1,'Mine','{"tags":["t1"]}',${T},15)`,
    `INSERT OR REPLACE INTO django_session (session_key,session_data,expire_date) VALUES ('${sha("sess1")}','{"user_id":1,"active_workspace_id":15}','2030-01-01T00:00:00Z')`,
  ]);
  // A workspace used for years: 20,000 tasks, 1,000 open, 1,000 done and still on the board, the
  // rest archived. A tenth has a date around now, half a person, a project and tags.
  await seed([
    `${range(N)} INSERT INTO tasks_task (id,title,notes,status,"order",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values)
     SELECT 1000+x, 'Task ' || x, 'Notes of ' || x, CASE WHEN x % 20 = 0 THEN CASE x % 60 WHEN 0 THEN 'backlog' WHEN 20 THEN 'todo' ELSE 'in_progress' END ELSE 'done' END, x,
       CASE WHEN x % 100 < 10 OR x % 100 = 40 THEN date('2027-01-15', ((x / 100) % 60 - 30) || ' days') END, CASE WHEN x % 2 = 0 THEN '["t' || (x % 7) || '"]' ELSE '[]' END, ${T}, ${T}, CASE WHEN x % 20 <> 0 THEN ${T} END,
       1, CASE WHEN x % 20 > 1 THEN 1 ELSE 0 END, NULL, 'completion', '', NULL, NULL, 15, CASE x % 40 WHEN 0 THEN 1 WHEN 1 THEN 2 END, NULL, NULL, 'u' || x, CASE WHEN x % 2 = 0 THEN 100 + (x / 20) % 20 END, '{}', '{}' FROM a`,
    `${range(N)} INSERT INTO tasks_taskactivity (task_pk,source,action,field,old_value,new_value,created_at,actor_id,task_id,workspace_id,user_id) SELECT 1000+x,'web','created','','','',${T},1,1000+x,15,1 FROM a`,
    `${range(N / 10)} INSERT INTO tasks_taskcomment (id,body,created_at,task_id,author_id) SELECT 1000+x, 'Comment ' || x, ${T}, 1000+x*10, 1 FROM a`,
  ]);
  const open = (i) => 1000 + (100 + i) * 20;
  // Reads
  for (const p of ["", "home/", "board/", "board/?project=100", "board/?q=Task+19", "list/", "list/?group=project", "list/?sort=due", "list/?tags=t1", "my-work/", "my-work/later/", "calendar/", "calendar/?view=week", "calendar/undated/",
    "projects/100/", "workspaces/15/", "workspaces/15/inbox/", "workspaces/new/",
    "settings/", "settings/board/", "settings/api/", "settings/calendar/", "settings/api-token/"]) await measure(`GET /${p}`, "GET", () => [p]);
  await measure("GET export.ics", "GET", () => ["settings/export.ics"]);
  const ics = (await ask("GET", "settings/export.ics")).text;
  checks++;
  if ((ics.match(/^BEGIN:VTODO/gm) ?? []).length !== N) broken.push(`export.ics has ${(ics.match(/^BEGIN:VTODO/gm) ?? []).length} of ${N} tasks`);
  for (const tail of ["", "edit/", "panel/", "panel/edit/"]) await measure(`GET task ${tail}`, "GET", (i) => [`board/tasks/${open(i)}/${tail}`]);
  // Writes
  const B = { board_id: "15" };
  await measure("new task (panel)", "POST", (i) => ["board/tasks/panel/create/", { title: `New ${i}`, status: "todo" }]);
  await measure("new task", "POST", (i) => ["board/tasks/create/", { title: `New ${i}`, status: "todo" }]);
  await measure("change task", "POST", (i) => [`board/tasks/${open(i)}/panel/update/`, { title: `Changed ${i}`, status: "todo", notes: "n", tags: "t1, t9" }]);
  await measure("update task", "POST", (i) => [`board/tasks/${open(i + 5)}/update/`, { title: `Changed ${i}`, status: "todo" }]);
  await measure("move task", "POST", (i) => [`board/tasks/${open(i)}/move/`, { new_status: i % 2 ? "backlog" : "done", status: i % 2 ? "backlog" : "done", order: "0" }]);
  await measure("comment", "POST", (i) => [`board/tasks/${open(i)}/comments/`, { body: `Hello ${i}` }]);
  await measure("dependency", "POST", (i) => [`board/tasks/${open(i)}/dependencies/`, { action: "add", blocker: String(open(i + 20)), blocker_id: String(open(i + 20)) }]);
  await measure("task to workspace", "POST", (i) => [`board/tasks/${open(i + 40)}/workspace/`, { workspace: "14", workspace_id: "14" }]);
  await measure("delete task", "POST", (i) => [`board/tasks/${open(i + 50)}/delete/`]);
  await measure("tag filter", "POST", (i) => ["board/filter/add-tag/", { ...B, tag: `t${i}` }]);
  await measure("whole filter", "POST", (i) => ["board/filter/", { ...B, q: i % 2 ? "Task" : "" }]);
  await measure("save view", "POST", (i) => ["board/filters/save/", { ...B, name: `View ${i}` }]);
  await measure("open view", "POST", () => ["board/filters/1/load/", B]);
  await measure("filter off", "POST", () => ["board/filter/", B]);
  await measure("hide lane", "POST", () => ["board/lanes/status:151/hide/"]);
  await measure("list layout", "POST", (i) => ["list/layout/", { ...B, group: i % 2 ? "project" : "status", sort: "due" }]);
  await measure("list group", "POST", () => ["list/groups/toggle/", { ...B, key: "status:todo" }]);
  await measure("reorder of 300", "POST", (i) => ["board/tasks/reorder/", JSON.stringify({ order: Array.from({ length: 300 }, (_, k) => 1000 + (i % 2 ? k : 299 - k) * 60 + 20) })]);
  // 200 picked tasks, all open; every call takes others.
  const bulk = (fields, first) => (i) => ["list/bulk/", [["board_id", "15"], ...Array.from({ length: 200 }, (_, k) => ["task_ids", String(1000 + (200 + ((first + i) % 4) * 200 + k) * 20)]), ...Object.entries(fields)]];
  await measure("bulk due of 200", "POST", bulk({ action: "due", due: "tomorrow" }, 0));
  await measure("bulk status of 200", "POST", bulk({ action: "status", status: "backlog" }, 0));
  await measure("bulk complete of 200", "POST", bulk({ action: "complete" }, 0));
  await measure("bulk move of 200", "POST", bulk({ action: "move", destination: "project:105" }, 0));
  await measure("My work: done", "POST", (i) => [`my-work/tasks/${1000 + (i * 2) * 20}/complete/`]);
  await measure("Calendar: drag", "POST", (i) => [`calendar/tasks/${open(i)}/reschedule/`, { due_date: `2027-01-2${i}`, date: `2027-01-2${i}` }]);
  await measure("new project", "POST", (i) => ["projects/new/", { workspace: "15", name: `P ${i}` }]);
  await measure("change project", "POST", (i) => ["projects/101/edit/", { name: `P1 ${i}`, workspace: "15" }]);
  await measure("archive project", "POST", (i) => [`projects/${102 + i}/archive/`]);
  await measure("delete project", "POST", (i) => [`projects/${110 + i}/delete/`]);
  await measure("new workspace", "POST", (i) => ["workspaces/new/", { name: `W ${i}` }]);
  await measure("switch", "POST", () => ["workspaces/switch/", { workspace: "15", next: "/board/" }]);
  await measure("new field", "POST", (i) => ["settings/fields/", { name: `F ${i}`, kind: "text", type: "text" }]);
  await measure("move field", "POST", (i) => ["settings/fields/1/move/", { direction: i % 2 ? "up" : "down" }]);
  await measure("new agent", "POST", (i) => ["settings/agents/create/", { name: `Agent ${i}` }]);
  await measure("archive done", "POST", () => ["board/archive-done/", B]);
  await measure("fold workspace", "POST", (i) => ["workspaces/fold/", { target: "14" }]);
  // All 20,000 on the board: too much for 100 ms, but every action has to work. Its answer is
  // far over the 2 MB that one value in the object's SQLite can be.
  await seed([`UPDATE tasks_task SET is_archived = 0, completed_at = NULL, status = 'todo' WHERE workspace_id = 15`]);
  // Folded five times above, so folded now: once more opens them.
  await ask("POST", "board/lanes/status:151/hide/");
  await ask("POST", "list/groups/toggle/", { ...B, key: "status:todo" });
  for (const [p, fields] of [["board/", null], ["list/", null], [`board/tasks/${open(3)}/move/`, { new_status: "backlog", status: "backlog", order: "0" }], [`board/tasks/${open(3)}/panel/update/`, { title: "Big", status: "todo" }],
    ["board/filter/", { board_id: "15" }], ["list/bulk/", { board_id: "15", action: "complete", task_ids: String(open(3)) }], [`my-work/tasks/${open(3)}/complete/`, {}], [`board/tasks/${open(4)}/delete/`, {}]]) {
    const r = await ask(fields ? "POST" : "GET", p, fields ?? undefined);
    checks++;
    if (r.status !== 200) broken.push(`20,000 on the board, ${p}: ${r.status} ${r.text.slice(0, 100)}`);
    else if (/^(board|list)\/$/.test(p) && r.text.length < 5e6) broken.push(`20,000 on the board, ${p}: only ${r.text.length} bytes`);
    if (show) console.log(`20,000 on the board, ${p}: ${r.ops.map((x) => x.join(" ")).join(", ")} (${r.text.length} bytes)`);
  }
} finally {
  await ctx.mf.dispose();
}
for (const b of broken) console.log(`FAIL ${b}`);
for (const s of slow) console.log(`SLOW ${s}`);
console.log(`${checks} T5 web checks, ${broken.length} failed, ${slow.length} over ${LIMIT} ms`);
process.exit(broken.length || slow.length ? 1 : 0);
