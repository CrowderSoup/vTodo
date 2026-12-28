// Nightly export/restore: verified FORMAT.md v2 export into the EXPORTS R2 binding,
// bounded NDJSON pieces, common check_export.py validation, and restore into a fresh object.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { start } from "./local.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const checkPy = path.resolve(root, "..", "..", "vSuite-blood", "common", "backup", "check_export.py");
let checks = 0;
const ok = (cond, msg, more = "") => {
  checks++;
  if (!cond) {
    console.error("FAIL", msg, typeof more === "string" ? more : JSON.stringify(more));
    throw new Error(msg + (more ? `: ${typeof more === "string" ? more : JSON.stringify(more)}` : ""));
  }
};
const NOW = 1800007200; // 2027-01-15T10:00:00Z (future fixed clock)
const ctx = await start({
  autoOpen: true,
  env: { TEST_MODE: "1", R2_FAULT_PUT: "", R2_FAULT_GET: "" },
});
const tmp = fs.mkdtempSync(`${process.env.VTODO_TMP || "/tmp/opencode"}/vtodo-export-`);
try {
  // Seed a few rows; 12 x 100 KB notes make tasks_task span more than one bounded piece.
  const stmts = [
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',NULL,0,'alice','Alice','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (14,'Personal','personal','2026-01-01T00:00:00Z',1)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner','2026-01-01T00:00:00Z',1,14)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (1,'To Do','todo',0,'',0,14,1)",
    "INSERT OR REPLACE INTO django_session (session_key,session_data,expire_date) VALUES ('abc','{\"user_id\":1}','2030-01-01T00:00:00Z')",
    "INSERT OR REPLACE INTO authtoken_token (key,created,user_id) VALUES ('tok1','2026-01-01T00:00:00Z',1)",
    "INSERT OR REPLACE INTO auth_account_links (id,issuer,sub,user_id,created_at) VALUES (1,'https://id.crowder.cloud','sub-1',1,'2026-01-01T00:00:00Z')",
    "INSERT OR REPLACE INTO request_receipts (id,answer,created_at) VALUES ('r1','42','2026-01-01T00:00:00Z')",
    "INSERT OR REPLACE INTO attachments_pendingdeletion (id,kind,target,attempts,last_error,created_at) VALUES (1,'file','00000000-0000-0000-0000-000000000001',0,'','2026-01-01T00:00:00Z')",
    "INSERT OR REPLACE INTO waitlist_waitlistentry (id,email,joined_at) VALUES (1,'a@example.test','2026-01-01T00:00:00Z')",
    "INSERT OR REPLACE INTO waitlist_waitlistentry (id,email,joined_at) VALUES (5,'gone@example.test','2026-01-01T00:00:00Z')",
    "DELETE FROM waitlist_waitlistentry WHERE id=5",
  ];
  let r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: 99500, name: "export_seed", statements: stmts }]) }, { "x-vtodo-now": String(NOW) });
  ok(r.status === 200 && r.json.ok === true, "seed export data", r.text);
  for (let i = 0; i < 12; i++) {
    const stmt = `INSERT OR REPLACE INTO tasks_task (id,title,notes,status,"order",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (${100 + i},'Task ${i}',hex(zeroblob(50000)),'todo',${i},'2026-07-04','["a"]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,1,0,NULL,'completion','', '09:00:00',30,14,NULL,NULL,NULL,'u${i}',NULL,'{}','{}')`;
    r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: 99501 + i, name: "export_task", statements: [stmt] }]) }, { "x-vtodo-now": String(NOW) });
    ok(r.status === 200 && r.json.ok === true, `seed task ${i}`, r.text.slice(0, 200));
  }
  r = await ctx.call("POST", "api/_test/scheduled", { action: "export", nowMs: NOW * 1000 }, { "x-vtodo-now": String(NOW) });
  ok(r.status === 200 && r.json.jobs[0].ok === true && r.json.jobs[0].detail.ok === true, "export job succeeds", r.text.slice(0, 1000));
  const detail = r.json.jobs[0].detail;
  ok(/^[A-Za-z0-9._-]{1,200}$/.test(detail.run) && detail.tables === 45 && detail.rows >= 12, "export result has run/45 tables/rows", detail);
  const schema = await ctx.call("GET", "_load/schema", undefined, { "x-loader-token": "test-loader-secret" });
  ok(schema.json.tables === 45, "export snapshots are dropped and 45-table schema remains", schema.text);
  const bucket = await ctx.mf.getR2Bucket("EXPORTS");
  const listed = [];
  let cursor;
  do {
    const page = await bucket.list({ prefix: "exports/", cursor });
    listed.push(...page.objects.map((o) => o.key));
    cursor = page.truncated ? page.cursor : undefined;
  } while (cursor);
  ok(listed.includes("exports/latest.json"), "latest.json written", listed.slice(0, 10));
  ok(listed.includes(`exports/${detail.run}/manifest.json`), "manifest key exists");
  const files = {};
  for (const key of listed) {
    const obj = await bucket.get(key);
    const buf = new Uint8Array(await obj.arrayBuffer());
    files[key] = Buffer.from(buf);
    const dest = path.join(tmp, key);
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    fs.writeFileSync(dest, files[key]);
  }
  const latest = JSON.parse(files["exports/latest.json"].toString("utf8"));
  ok(latest.run === detail.run && latest.manifest === `exports/${detail.run}/manifest.json` && latest.manifest_sha256 === detail.manifest_sha256, "latest pointer matches export", latest);
  const manifest = JSON.parse(files[`exports/${detail.run}/manifest.json`].toString("utf8"));
  ok(manifest.version === 2 && manifest.rows === detail.rows && manifest.tables.length === 45, "manifest v2 with 45 tables", { v: manifest.version, rows: manifest.rows, n: manifest.tables.length });
  ok(Array.isArray(manifest.sequences) && manifest.sequences.length === 42, "manifest carries all 42 id-table sequences", manifest.sequences?.length);
  const waitSeq = manifest.sequences.find((x) => x.name === "waitlist_waitlistentry");
  ok(waitSeq && waitSeq.last_value === "5" && waitSeq.is_called === true, "manifest keeps a sequence ahead of MAX(id)", waitSeq);
  const taskTable = manifest.tables.find((t) => t.table === "tasks_task");
  ok(taskTable && taskTable.rows === 12 && taskTable.pieces.length >= 2, "large table split into bounded pieces", taskTable);
  for (const t of manifest.tables) {
    for (const p of t.pieces) ok(p.bytes <= 1048576, `piece bounded ${p.key} ${p.bytes}`);
  }
  const py = spawnSync("python3", [checkPy, tmp, "--prefix", "exports/", "--app", "vtodo"], { encoding: "utf8" });
  ok(py.status === 0 && py.stdout.includes("export ok:"), "common check_export.py validates export", `${py.status} ${py.stdout} ${py.stderr}`);
  const countBefore = manifest.rows;
  // ---- restore into a fresh object / fresh Miniflare (copy the verified R2 files) ----
  const ctx2 = await start({ autoOpen: false, env: { TEST_MODE: "1" } });
  try {
    const bucket2 = await ctx2.mf.getR2Bucket("EXPORTS");
    for (const key of listed) await bucket2.put(key, files[key]);
    let rr = await ctx2.call("POST", "_load/restore", { run: "" }, { "x-loader-token": "test-loader-secret", "x-vtodo-now": String(NOW) });
    ok(rr.status === 200 && rr.json.ok === true && rr.json.run === detail.run, "restore reads latest and loads rows", `${rr.status} ${rr.text}`);
    ok(rr.json.rows === countBefore && rr.json.tables === 45, "restore reports verified rows/tables", rr.json);
    const state = await ctx2.call("GET", "_load/state", undefined, { "x-loader-token": "test-loader-secret" });
    ok(state.json.loaded === true && state.json.open === false, "restore finalizes load state while closed until opened", state.text);
    const opened = await ctx2.call("POST", "_load/open", {}, { "x-loader-token": "test-loader-secret", "x-vtodo-now": String(NOW) });
    ok(opened.status === 200 && opened.json.ok === true, "restored object opens", opened.text);
    // compare every table's row content/digest via the loader dump against the source object
    const dumpAll = async (c, token) => {
      const out = {};
      const tables = ["users_user", "workspaces_workspace", "workspaces_membership", "tasks_task", "tasks_taskstatus", "django_session", "authtoken_token", "auth_account_links", "request_receipts", "attachments_pendingdeletion"];
      for (const table of tables) {
        const r = await c.call("POST", "_load/dump", { table, after: "", limit: 10 }, { "x-loader-token": token });
        ok(r.status === 200 && r.json.ok === true, `dump ${table}`, r.text);
        out[table] = r.json.rows;
      }
      return out;
    };
    const a = await dumpAll(ctx, "test-loader-secret");
    const b = await dumpAll(ctx2, "test-loader-secret");
    ok(a.request_receipts.length > 0 && b.request_receipts.length === 0, "kept answers aren't in the export", b.request_receipts);
    a.request_receipts = [];
    ok(JSON.stringify(a) === JSON.stringify(b), "restored table rows match source export", { source: a.tasks_task?.length, restored: b.tasks_task?.length });
    const seqA = await ctx.call("GET", "_load/sequences", undefined, { "x-loader-token": "test-loader-secret" });
    const seqB = await ctx2.call("GET", "_load/sequences", undefined, { "x-loader-token": "test-loader-secret" });
    ok(JSON.stringify(seqA.json?.sequences) === JSON.stringify(seqB.json?.sequences), "restored sqlite_sequence values match source", { a: seqA.json?.sequences, b: seqB.json?.sequences });
    ok(seqB.json?.sequences?.some((s) => s.name === "waitlist_waitlistentry" && s.seq === "5"), "restored sequence stays ahead of MAX(id)", seqB.json?.sequences?.find((s) => s.name === "waitlist_waitlistentry"));
    // restore after the app has been opened is refused without touching the live rows
    const made = await ctx2.call("POST", "api/v1/tasks/", { title: "After open" }, { authorization: "Token tok1", "x-workspace-id": "14", "x-vtodo-now": String(NOW) });
    ok(made.status === 201 && made.json?.id === 112, "new task after open continues above the restored sequence", made.text);
    const afterOpen = await ctx2.call("POST", "_load/dump", { table: "tasks_task", after: "", limit: 100 }, { "x-loader-token": "test-loader-secret" });
    ok(afterOpen.json.rows.length === 13, "13 tasks after the post-open write", afterOpen.json.rows.length);
    rr = await ctx2.call("POST", "_load/restore", { run: detail.run }, { "x-loader-token": "test-loader-secret", "x-vtodo-now": String(NOW) });
    ok(rr.status === 409 && rr.json.ok === false && String(rr.json.error).includes("opened"), "restore of an opened app is refused", `${rr.status} ${rr.text}`);
    rr = await ctx2.call("POST", "_load/restore", {}, { "x-loader-token": "test-loader-secret", "x-vtodo-now": String(NOW) });
    ok(rr.status === 409 && rr.json.ok === false && String(rr.json.error).includes("opened"), "restore latest on an opened app is refused", `${rr.status} ${rr.text}`);
    const still = await ctx2.call("POST", "_load/dump", { table: "tasks_task", after: "", limit: 100 }, { "x-loader-token": "test-loader-secret" });
    ok(JSON.stringify(still.json.rows) === JSON.stringify(afterOpen.json.rows), "refused restore leaves the live rows unchanged", still.text.slice(0, 300));
    const stateAfter = await ctx2.call("GET", "_load/state", undefined, { "x-loader-token": "test-loader-secret" });
    ok(stateAfter.json.loaded === true && stateAfter.json.open === true, "refused restore leaves the app open", stateAfter.text);
    // close, then nothing may restore either; reset refuses too
    const closed = await ctx2.call("POST", "_load/close", {}, { "x-loader-token": "test-loader-secret", "x-vtodo-now": String(NOW) });
    ok(closed.status === 200 && closed.json.ok === true, "closing an opened app works", closed.text);
    rr = await ctx2.call("POST", "_load/restore", { run: detail.run }, { "x-loader-token": "test-loader-secret", "x-vtodo-now": String(NOW) });
    ok(rr.status === 409 && rr.json.ok === false && String(rr.json.error).includes("opened"), "restore of a closed app that was opened is refused", `${rr.status} ${rr.text}`);
    const still2 = await ctx2.call("POST", "_load/dump", { table: "tasks_task", after: "", limit: 100 }, { "x-loader-token": "test-loader-secret" });
    ok(JSON.stringify(still2.json.rows) === JSON.stringify(afterOpen.json.rows), "refused restore after close still leaves rows unchanged", still2.text.slice(0, 300));
  } finally { await ctx2.mf.dispose(); }
  // named restore on a fresh closed object works, as does rejecting a corrupt latest pointer
  const ctx2b = await start({ autoOpen: false, env: { TEST_MODE: "1" } });
  try {
    const bucket2b = await ctx2b.mf.getR2Bucket("EXPORTS");
    for (const key of listed) await bucket2b.put(key, files[key]);
    let rr = await ctx2b.call("POST", "_load/restore", { run: detail.run }, { "x-loader-token": "test-loader-secret", "x-vtodo-now": String(NOW) });
    ok(rr.status === 200 && rr.json.ok === true && rr.json.run === detail.run, "restore named run works on a fresh closed object", rr.text);
    await bucket2b.put("exports/latest.json", Buffer.from("{\"version\":1,\"run\":\"x\",\"manifest\":\"exports/x/manifest.json\",\"manifest_sha256\":\"0000000000000000000000000000000000000000000000000000000000000000\",\"created_at\":\"2027-01-15T10:00:00Z\"}"));
    rr = await ctx2b.call("POST", "_load/restore", {}, { "x-loader-token": "test-loader-secret", "x-vtodo-now": String(NOW) });
    ok((rr.status === 422 || rr.status === 404) && rr.json.ok === false && String(rr.json.error).includes("manifest"), "restore rejects corrupt pointer/checksum", rr.text);
  } finally { await ctx2b.mf.dispose(); }
  // a failed first run removes its partial pieces and never writes latest.json
  const ctx3 = await start({ autoOpen: true, env: { TEST_MODE: "1", R2_FAULT_PUT: "1" } });
  try {
    const failed = await ctx3.call("POST", "api/_test/scheduled", { action: "export", nowMs: NOW * 1000 }, { "x-vtodo-now": String(NOW) });
    ok(failed.status === 500 && failed.json.jobs[0].detail.ok === false && String(failed.json.jobs[0].detail.error).includes("export failed"), "export R2 failure is reported", failed.text.slice(0, 500));
    const b3 = await ctx3.mf.getR2Bucket("EXPORTS");
    const left = await b3.list({ prefix: "exports/" });
    ok(left.objects.length === 0, "failed export removes partial pieces and leaves no latest pointer", left.objects.map((o) => o.key));
    const sc3 = await ctx3.call("GET", "_load/schema", undefined, { "x-loader-token": "test-loader-secret" });
    ok(sc3.json.tables === 45, "failed export drops snapshot tables", sc3.text);
  } finally { await ctx3.mf.dispose(); }
  console.log(`${checks} export/restore checks`);
} catch (e) {
  console.error("EXPORT CHECK ERROR:", e?.message ?? e);
  process.exitCode = 1;
} finally {
  ctx.mf.dispose();
  fs.rmSync(tmp, { recursive: true, force: true });
}
