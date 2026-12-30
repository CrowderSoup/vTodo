// Point 6: 2,000 vs 20,000 tasks performance. Fixed-size operations must stay
// bounded (indexed lookups, cached workspace task count) while output-sized
// list/page responses are measured and reported for comparison.
import crypto from "node:crypto";
import { start } from "./local.mjs";

const sizes = [2000, 20000];
const results = {};
let checks = 0;
const ok = (cond, msg) => { checks++; if (!cond) { console.error("FAIL", msg); throw new Error(msg); } };
const median = (xs) => { const a = [...xs].sort((x, y) => x - y); return a[Math.floor(a.length / 2)]; };

async function run(N) {
  const ctx = await start({ autoOpen: true, env: { TEST_MODE: "1" } });
  try {
    const base = [
      "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',NULL,0,'alice','Alice','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
      "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (14,'Personal','personal','2026-01-01T00:00:00Z',1)",
      "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner','2026-01-01T00:00:00Z',1,14)",
      "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (1,'Backlog','backlog',0,'',0,14,1)",
      "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (2,'To Do','todo',1,'',0,14,1)",
      "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (3,'In Progress','in_progress',2,'',0,14,1)",
      "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (4,'Done','done',3,'',1,14,1)",
      "INSERT OR REPLACE INTO authtoken_token (key,created,user_id) VALUES ('tok1','2026-01-01T00:00:00Z',1)",
      "INSERT OR REPLACE INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (1,'Board','2026-01-01T00:00:00Z',14,1)",
      `INSERT OR REPLACE INTO django_session (session_key,session_data,expire_date) VALUES ('${crypto.createHash("sha256").update("sess1").digest("hex")}','{"user_id":1}','2030-01-01T00:00:00Z')`,
    ];
    let ver = 99800;
    let r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: ver++, name: "perf_base", statements: base }]) });
    if (r.status !== 200) throw new Error(r.text);
    const BATCH = 100;
    for (let start = 0; start < N; start += BATCH) {
      const vals = [];
      for (let i = start; i < Math.min(N, start + BATCH); i++) {
        const id = 1000 + i;
        vals.push(`(${id},'Task ${i}','notes ${i}','todo',${i},NULL,'[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,1,0,NULL,'completion','',NULL,NULL,14,NULL,NULL,NULL,'perf-${i}',NULL,'{}','{}')`);
      }
      const sql = `INSERT OR REPLACE INTO tasks_task (id,title,notes,status,"order",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES ${vals.join(",")}`;
      r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: ver++, name: "perf_tasks", statements: [sql] }]) });
      if (r.status !== 200) throw new Error(r.text);
    }
    // One created activity per task, like rows produced by real task creation.
    r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: ver++, name: "perf_activity", statements: ["INSERT INTO tasks_taskactivity (task_pk, source, action, field, old_value, new_value, created_at, actor_id, task_id, workspace_id, user_id) SELECT id, 'api', 'created', '', '', title, created_at, 1, id, workspace_id, user_id FROM tasks_task WHERE workspace_id = 14"] }]) });
    if (r.status !== 200) throw new Error(r.text);
    // Dependencies grow with the trial data: 60 at 2k, 500 at 20k. The first D tasks are
    // blocked; every dependency points at one of tasks 1003..1099 so later edits/deletes
    // do not change its joined endpoint.
    const D = N === 2000 ? 60 : 500;
    const deps = [];
    const dv = [];
    for (let i = 0; i < D; i++) {
      const blocked = 1000 + i;
      let blocker = 1000 + (((i * 7 + 3) % 97));
      if (blocker === blocked) blocker = 1003;
      deps.push({ blocker, blocked });
      dv.push(`(${i + 1},'2026-01-01T00:00:00Z',${blocked},${blocker},1)`);
    }
    r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: ver++, name: "perf_deps", statements: [`INSERT OR REPLACE INTO tasks_taskdependency (id,created_at,blocked_id,blocker_id,created_by_id) VALUES ${dv.join(",")}`] }]) });
    if (r.status !== 200) throw new Error(r.text);
    const auth = { "authorization": "Token tok1", "x-workspace-id": "14", "x-vtodo-now": "1800000000" };
    await ctx.call("POST", "api/v1/tasks/", { title: "warm" }, auth);
    const out = {};
    const MEDOPS = [
      ["create", () => ctx.call("POST", "api/v1/tasks/", { title: "perf create" }, auth)],
      ["get", () => ctx.call("GET", "api/v1/tasks/1500/", undefined, auth)],
      ["patch", () => ctx.call("PATCH", "api/v1/tasks/1500/", { title: "Perf changed" }, auth)],
      ["move", () => ctx.call("POST", "api/v1/tasks/1500/move/", { new_status: "in_progress" }, auth)],
      ["claim", () => ctx.call("POST", "api/v1/tasks/1500/claim/", { lease_seconds: 60 }, auth)],
      ["release", () => ctx.call("POST", "api/v1/tasks/1500/release/", {}, auth)],
      ["activity", () => ctx.call("GET", "api/v1/tasks/1500/activity/", undefined, auth)],
      ["comments", () => ctx.call("GET", "api/v1/tasks/1500/comments/", undefined, auth)],
      ["projects", () => ctx.call("GET", "api/v1/projects/", undefined, auth)],
      ["assignees", () => ctx.call("GET", "api/v1/assignees/", undefined, auth)],
      ["fields", () => ctx.call("GET", "api/v1/fields/", undefined, auth)],
      ["filtered tags", () => ctx.call("GET", "api/v1/tasks/?tags=absent", undefined, auth)],
    ];
    for (const [name, fn] of MEDOPS) {
      const times = [];
      let last;
      for (let i = 0; i < 5; i++) {
        const t0 = performance.now();
        last = await fn();
        times.push(performance.now() - t0);
      }
      ok(last.status < 500, `${name} succeeds at ${N}`);
      out[name] = { ms: +median(times).toFixed(2), status: last.status };
    }
    // One delete of a distinct task.
    {
      const t0 = performance.now();
      const del = await ctx.call("DELETE", `api/v1/tasks/${N - 1 + 1000}/`, undefined, auth);
      ok(del.status === 204, `delete succeeds at ${N} (${del.status})`);
      out.delete = { ms: +(performance.now() - t0).toFixed(2), status: del.status };
    }
    // Output-sized responses are reported separately (they necessarily grow with output size).
    for (const [name, url, headers] of [
      ["open list", "api/v1/tasks/?open=true", auth],
      ["all list", "api/v1/tasks/", auth],
      ["board page", "board/", { cookie: "__Host-sessionid=sess1", "x-vtodo-now": "1800000000" }],
      ["list page", "list/", { cookie: "__Host-sessionid=sess1", "x-vtodo-now": "1800000000" }],
    ]) {
      const t0 = performance.now();
      const got = await ctx.call("GET", url, undefined, headers);
      ok(got.status === 200, `${name} succeeds at ${N}`);
      out[name] = { ms: +(performance.now() - t0).toFixed(2), bytes: got.text.length };
    }
    // Dependency answers and order are exact, and the list's object time stays bounded.
    const bench = await ctx.call("GET", "api/v1/tasks/", undefined, { ...auth, "x-bench": "1" });
    ok(bench.status === 200, `bench list succeeds at ${N}`);
    const bm = /t10_tasks_list=([0-9.]+)/.exec(bench.headers.get("x-bench-ops") ?? "");
    ok(!!bm, `bench reports t10_tasks_list at ${N}`, bench.headers.get("x-bench-ops"));
    out.list_object_ms = Number(bm[1]);
    const listed = JSON.parse(bench.text);
    ok(listed.length === N + 5, `list returns all ${N + 5} tasks at ${N} (${listed.length})`);
    const seededOrder = listed.map((t) => t.id).filter((id) => id >= 1000 && id < 1000 + N);
    ok(JSON.stringify(seededOrder) === JSON.stringify(Array.from({ length: N - 1 }, (_, i) => 1000 + i)), `task order unchanged at ${N}`);
    const expBlockedBy = new Map(), expBlocks = new Map();
    for (const d of deps) {
      const bItem = { id: d.blocker, title: `Task ${d.blocker - 1000}`, status: "todo", is_done: false };
      const dItem = { id: d.blocked, title: `Task ${d.blocked - 1000}`, status: "todo", is_done: false };
      if (!expBlockedBy.has(d.blocked)) expBlockedBy.set(d.blocked, []);
      expBlockedBy.get(d.blocked).push(bItem);
      if (!expBlocks.has(d.blocker)) expBlocks.set(d.blocker, []);
      expBlocks.get(d.blocker).push(dItem);
    }
    for (const t of listed) {
      if (t.id < 1000 || t.id >= 1000 + N) continue;
      const eb = expBlockedBy.get(t.id) ?? [];
      const el = expBlocks.get(t.id) ?? [];
      if (JSON.stringify(t.blocked_by) !== JSON.stringify(eb) || JSON.stringify(t.blocks) !== JSON.stringify(el) || t.is_blocked !== (eb.length > 0)) {
        ok(false, `task ${t.id} dependency answers differ at ${N}`, { got: { blocked_by: t.blocked_by, blocks: t.blocks, is_blocked: t.is_blocked }, eb, el });
        break;
      }
    }
    ok(true, `all dependency answers and order match at ${N}`);
    return out;
  } finally { await ctx.mf.dispose(); }
}

for (const N of sizes) results[N] = await run(N);
for (const op of ["create", "get", "patch", "move", "claim", "release", "activity", "comments", "projects", "assignees", "fields", "filtered tags", "delete"]) {
  const a = results[2000][op].ms, b = results[20000][op].ms;
  // fixed operations must not grow meaningfully: allow noise plus a small absolute budget
  ok(b <= Math.max(25, a * 3), `${op} stays bounded at 20k (2k=${a}ms 20k=${b}ms)`);
}
ok(results[20000]["filtered tags"].ms < 100, "filtered list stays fast at 20k");
ok(results[20000]["board page"].ms < 5000 && results[20000]["list page"].ms < 5000, "board/list pages pass at 20k under 5s");
ok(results[2000].list_object_ms < 100, `all tasks object call under 100 ms at 2k (${results[2000].list_object_ms} ms)`);
ok(results[20000].list_object_ms <= Math.max(100, results[2000].list_object_ms * 15), `all tasks object call stays near linear to 20k (2k=${results[2000].list_object_ms} ms 20k=${results[20000].list_object_ms} ms)`);
console.log(JSON.stringify({ results, checks }, null, 2));
