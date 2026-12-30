// T5: slow loops — object calls stay under 300 ms at 20,000 tasks for bulk move 500,
// reorder 500, and a 2 MB calendar import (~100 VTODOs with long notes).
import { start } from "./local.mjs";
const NOW = 1800000000;
const limit = 300; // about 40 ms on a laptop, and three times that on the build machine
const ctx = await start({ autoOpen: true, env: { TEST_MODE: "1", SECRET_KEY: "t5-bench-secret-key-0123456789abcdef" } });
let checks = 0;
const ok = (cond, msg) => { checks++; if (!cond) throw new Error(msg); };
const objCall = async (op, args) => {
  const t = performance.now();
  const r = await ctx.call("POST", "_test/domain", { op, args: JSON.stringify(args) }, { "x-vtodo-now": String(NOW) });
  ok(r.status === 200, `${op}: ${r.status} ${r.text.slice(0, 200)}`);
  return { ms: performance.now() - t, json: r.json, text: r.text };
};
try {
  const seedSql = [
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',NULL,0,'alice','Alice','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (14,'Personal','personal','2026-01-01T00:00:00Z',1)",
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (15,'Shared','shared','2026-01-01T00:00:00Z',NULL)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner','2026-01-01T00:00:00Z',1,14)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (2,'owner','2026-01-01T00:00:00Z',1,15)",
    "INSERT OR REPLACE INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (14,'P','2026-01-01T00:00:00Z',14,1)",
    "INSERT OR REPLACE INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (15,'S','2026-01-01T00:00:00Z',15,1)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (1,'To Do','todo',0,'',0,14,1)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (2,'To Do','todo',0,'',0,15,1)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (3,'Done','done',1,'',1,14,1)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (4,'Done','done',1,'',1,15,1)",
    `WITH RECURSIVE a(x) AS (SELECT 0 UNION ALL SELECT x+1 FROM a WHERE x<199), b(y) AS (SELECT 0 UNION ALL SELECT y+1 FROM b WHERE y<99)
     INSERT INTO tasks_task (id,title,notes,status,"order",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values)
     SELECT 1000 + a.x*100 + b.y, 'Task ' || (a.x*100 + b.y), '', 'todo', a.x*100 + b.y, NULL, '[]', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', NULL, 1, 0, NULL, 'completion', '', NULL, NULL, 15, NULL, NULL, NULL, 'u' || (a.x*100+b.y), NULL, '{}', '{}' FROM a, b`,
  ];
  let r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: 95002, name: "t5_seed", statements: seedSql }]) }, { "x-vtodo-now": String(NOW) });
  ok(r.status === 200, `seed: ${r.text}`);

  // warm the object and JIT
  await objCall("t12_reorder", { user_id: 1, workspace_id: 15, now: "2027-01-15T08:00:00Z", order: [3000] });

  // bulk move 500 across workspaces
  const moveIds = Array.from({ length: 500 }, (_, i) => 2000 + i);
  const moved = await objCall("t11_move_tasks", { actor_id: 1, task_ids: moveIds, target_workspace_id: 14, source: "api", now: "2027-01-15T08:00:00Z", source_workspace_id: 15 });
  ok(moved.json?.ok === true && moved.json.moved.length === 500, "bulk move 500 result");

  // reorder 500
  const reorderIds = Array.from({ length: 500 }, (_, i) => 3000 + i).reverse();
  const reordered = await objCall("t12_reorder", { user_id: 1, workspace_id: 15, now: "2027-01-15T08:00:00Z", order: reorderIds });
  ok(reordered.json?.reordered === true, "reorder 500 result");

  // 2 MB calendar: ~100 VTODOs with 20.5 KB descriptions
  const head = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t5//EN\r\n";
  const tail = "END:VCALENDAR\r\n";
  const target = 2050000;
  const notePad = "n".repeat(20500);
  let ics = head;
  let n = 0;
  while (ics.length + tail.length < target) {
    ics += `BEGIN:VTODO\r\nUID:t5-${n}\r\nSUMMARY:Bench ${n}\r\nDESCRIPTION:${notePad}\r\nDUE;VALUE=DATE:20261231\r\nEND:VTODO\r\n`;
    n++;
  }
  ics += tail;
  ok(ics.length > 2000000 && ics.length < 2097152, `calendar size ${ics.length}`);
  const items = [];
  for (let i = 0; i < n; i++) items.push({ uid: `t5-${i}`, title: `Bench ${i}`, notes: notePad, tags: [], due_date: "2026-12-31", due_time: null, duration_minutes: null, recurrence_days: null, recurrence_from: null, recurrence_known: true, done: false, completed_at: null, is_archived: false, created_at: null, is_override: false });
  const imported = await objCall("t13_import", { user_id: 1, workspace_id: 15, now: "2027-01-15T08:00:00Z", source: "api", dry_run: false, items_json: JSON.stringify(items), warnings_json: "[]" });
  ok(imported.json?.created === n, `import created ${imported.json?.created} of ${n}`);

  console.log(JSON.stringify({ tasks: 20000, move500_ms: Math.round(moved.ms * 10) / 10, reorder500_ms: Math.round(reordered.ms * 10) / 10, import_bytes: ics.length, import_items: n, import_ms: Math.round(imported.ms * 10) / 10 }));
  ok(moved.ms <= limit, `bulk move object call ${moved.ms.toFixed(1)} ms > ${limit}`);
  ok(reordered.ms <= limit, `reorder object call ${reordered.ms.toFixed(1)} ms > ${limit}`);
  ok(imported.ms <= limit, `import object call ${imported.ms.toFixed(1)} ms > ${limit}`);
  console.log(`${checks} T5 checks`);
} finally {
  await ctx.mf.dispose();
}
