// Point 1: one in-object closed gate over every non-exempt object operation.
// (a) held-request races: close after the route check, release, expect 503 + no table changes.
// (b) every service operation is gated or in the explicit load/move/dump/verify exception list.
import fs from "node:fs";
import path from "node:path";
import http from "node:http";
import crypto from "node:crypto";
import { gunzipSync } from "node:zlib";
import { start, root } from "./local.mjs";

let checks = 0, failed = 0;
const ok = (cond, msg, more = "") => {
  checks++;
  if (!cond) { failed++; console.error("FAIL", msg, typeof more === "string" ? more : JSON.stringify(more)); }
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");

// ---- (b) static operation coverage and explicit exception list ----
const objSrc = fs.readFileSync(path.join(root, "app/t01_object.blood"), "utf8");
const a = objSrc.indexOf("pub service Data {"), b = objSrc.indexOf("pub layer Data.Live");
ok(a >= 0 && b > a, "Data service block found");
const serviceOps = [];
let atomic = false;
for (const rawLine of objSrc.slice(a, b).split("\n")) {
  const line = rawLine.trim();
  if (!line || line.startsWith("//")) continue;
  if (line === "@artery.atomic") { atomic = true; continue; }
  const m = /^fn (\w+)\(([^)]*)\)(?:\s*->\s*([^;]+?))?\s*fails\s*\{\s*artery\.BindingError\s*\};$/.exec(line);
  if (!m) continue;
  serviceOps.push({ name: m[1], atomic, ret: (m[3] || "void").trim() });
  atomic = false;
}
ok(serviceOps.length >= 150, `object service operations listed (${serviceOps.length})`);
const gateMod = await import(new URL("../gate_exempt.mjs", import.meta.url));
const { GATE_EXEMPT, GATE_INTERNAL, GATE_WAIT, GATE_GATED, GATE_WRITERS, GATE_RECEIPT, GATE_OWN_RECEIPT, GATE_NO_RECEIPT } = gateMod;
const generated = fs.readFileSync(path.join(root, "app/t01_gate_gen.blood"), "utf8");
const arms = new Set([...generated.matchAll(/^    if op == "([^"]+)" \{$/gm)].map((m) => m[1]));
ok((generated.match(/^pub fn t01_gate_dispatch\(/gm) ?? []).length === 1, "one generated guarded dispatcher");
const allowedExempt = (name) =>
  name === "init" ||
  name.startsWith("t01_load_") ||
  name === "t01_reset_load" ||
  name === "t23_export_restore" ||
  name === "t23_export_ask" ||
  name === "t23_export_now_state" ||
  name.startsWith("t01_move_") ||
  name.startsWith("t01_back_baseline_") ||
  ["t01_verify_table", "t01_dump_table", "t01_dump_sequences", "t01_schema_counts", "t01_test_dump", "t01_test_fk_off"].includes(name);
for (const op of serviceOps) {
  const inExempt = GATE_EXEMPT.has(op.name), inInternal = GATE_INTERNAL.has(op.name), inGated = GATE_GATED.has(op.name);
  ok([inExempt, inInternal, inGated].filter(Boolean).length === 1, `operation ${op.name} is in exactly one of gated/exempt/internal`);
  if (inExempt) ok(allowedExempt(op.name), `exception ${op.name} is only load/move/dump/verify/health/bootstrap`);
  if (inGated) {
    ok(arms.has(op.name), `gated operation ${op.name} has a generated dispatch arm`);
    if (!op.atomic) ok(GATE_WAIT.has(op.name), `non-atomic ${op.name} keeps its non-atomic wrapper`);
  }
  if (inInternal) ok(op.name === "t01_obj_call" || op.name === "t01_obj_call_wait", `internal wrapper ${op.name}`);
}
for (const name of GATE_GATED) ok(serviceOps.some((o) => o.name === name), `generated gated op ${name} still exists in service`);
for (const name of arms) ok(GATE_GATED.has(name), `dispatch arm ${name} is a gated service op`);
ok(GATE_EXEMPT.size + GATE_INTERNAL.size + GATE_GATED.size === serviceOps.length, "complete operation partition");
ok(GATE_EXEMPT.size === 25 && GATE_INTERNAL.size === 2, `exception list size stays explicit (${GATE_EXEMPT.size}/${GATE_INTERNAL.size})`);
// Every operation that writes is atomic and has a receipt, or a written reason why not.
ok(GATE_WRITERS.size > 110, `operations that write are found in the code (${GATE_WRITERS.size})`);
for (const name of GATE_WRITERS) {
  const op = serviceOps.find((o) => o.name === name);
  ok(op?.atomic || ["t23_export_run", "alarm", "t23_jobs_arm"].includes(name), `${name} writes and is atomic`);
  const how = [GATE_RECEIPT.has(name), GATE_OWN_RECEIPT.has(name), typeof GATE_NO_RECEIPT[name] === "string" && GATE_NO_RECEIPT[name].length > 5, ["t23_export_run", "alarm"].includes(name)].filter(Boolean).length;
  ok(how === 1, `${name} has exactly one of: a receipt from the Worker, its own, a reason (${how})`);
}
for (const name of ["t19_action", "t20_act", "t20m_complete", "t20c_reschedule", "t21_agent_create", "t06_token", "t10_task_create"]) ok(GATE_WRITERS.has(name), `${name} is seen as writing`);
// No per-method gate copies: only the two wrapper entry points name the reason helper in the object layer.
const objectGateCalls = (objSrc.match(/t01_obj_gate_reason\(/g) ?? []).length;
ok(objectGateCalls === 2, `gate reason helper used once per wrapper entry, not per method (${objectGateCalls})`);
ok(!fs.readFileSync(path.join(root, "app/t01_gate.blood"), "utf8").includes("pub fn t01_obj_guarded"), "no unused duplicate wrapper helper");

// ---- (a) held-request races on the real HTTP paths ----
const NOW = 1800000000;
const NOW_ISO = new Date(NOW * 1000).toISOString().replace(".000Z", "Z");
const node = path.join(root, "app/t01_schema_gen.blood");
const tablesSrc = fs.readFileSync(node, "utf8");
const tm = /pub fn t01_table_names\(\) -> Vec<str> \{\s*\[([^\]]+)\]/.exec(tablesSrc);
const tables = [...(tm?.[1] ?? "").matchAll(/"([^"]+)"/g)].map((m) => m[1]);
ok(tables.length === 45, `all 45 table names listed (${tables.length})`);

const state = { files: new Map(), next: 1 };
const server = http.createServer(async (req, res) => {
  let body = "";
  for await (const c of req) body += c;
  const send = (st, obj) => { res.statusCode = st; res.setHeader("content-type", "application/json"); res.end(JSON.stringify(obj)); };
  if (req.url === "/v1/uploads" && req.method === "POST") {
    const info = JSON.parse(body);
    const id = `22222222-2222-4222-8222-${String(state.next++).padStart(12, "0")}`;
    const f = { id, owner: info.owner, filename: info.filename, content_type: info.content_type, size: info.size };
    state.files.set(id, f);
    send(201, { file: f, upload_url: "https://upload.invalid/put", upload_method: "PUT", upload_headers: { "Content-Type": info.content_type }, expires_at: "2030-01-01T00:00:00Z" });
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
    send(200, f); return;
  }
  send(404, { error: "no route" });
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const vupload = `http://127.0.0.1:${server.address().port}`;

const ctx = await start({
  autoOpen: true,
  env: {
    TEST_MODE: "1", SECRET_KEY: "gate-check-secret-key",
    VUPLOAD_FAKE_URL: vupload, VUPLOAD_URL: "https://vupload.internal", VUPLOAD_APP_KEY: "vup-gate-test",
  },
});
const mf = ctx.mf;
const LOADER = { "x-loader-token": "test-loader-secret" };
const JSONL = { ...LOADER, "content-type": "application/json" };

async function raw(urlPath, opts = {}) {
  const r = await mf.dispatchFetch("http://localhost/" + urlPath.replace(/^\//, ""), { redirect: "manual", ...opts });
  let bytes = new Uint8Array(await r.arrayBuffer());
  if (bytes.length > 2 && bytes[0] === 0x1f && bytes[1] === 0x8b) {
    try { bytes = new Uint8Array(gunzipSync(bytes)); } catch {}
  }
  const text = new TextDecoder().decode(bytes);
  let json = null; try { json = JSON.parse(text); } catch {}
  return { status: r.status, headers: r.headers, text, json };
}
async function seed(statements, version) {
  const r = await raw("_load/test/migration", {
    method: "POST", headers: { ...JSONL, "x-vtodo-now": String(NOW) },
    body: JSON.stringify({ migrations: JSON.stringify([{ version, name: "gate_seed", statements }]) }),
  });
  ok(r.status === 200 && r.json?.ok === true, "seed gate data", r.text);
}
async function loaderCall(method, p, body) {
  return raw(p, { method, headers: JSONL, body: body === undefined ? undefined : JSON.stringify(body) });
}
async function snapshot() {
  const out = {};
  for (const table of tables) {
    let after = "", rows = [];
    for (let i = 0; i < 20; i++) {
      const r = await loaderCall("POST", "_load/dump", { table, after, limit: 500 });
      if (r.status !== 200 || !r.json?.ok) throw new Error(`dump ${table}: ${r.status} ${r.text.slice(0, 150)}`);
      rows.push(...r.json.rows);
      if (r.json.done) break;
      after = r.json.next_after;
    }
    out[table] = rows;
  }
  return out;
}
function diffTables(aSnap, bSnap) {
  const diffs = [];
  for (const t of tables) if (JSON.stringify(aSnap[t]) !== JSON.stringify(bSnap[t])) diffs.push(t);
  return diffs;
}
async function arm(op) {
  const r = await raw("api/_test/gate-hold", { method: "POST", headers: JSONL, body: JSON.stringify({ action: "arm", op }) });
  ok(r.status === 200 && r.json?.ok === true, `arm hold ${op}`, r.text);
}
async function releaseHold() {
  const r = await raw("api/_test/gate-hold", { method: "POST", headers: JSONL, body: JSON.stringify({ action: "release" }) });
  ok(r.status === 200 && r.json?.ok === true, "release hold", r.text);
}
async function waitReached(promise, label) {
  let settled = false, settledVal = null;
  promise.then((v) => { settled = true; settledVal = v; }, (e) => { settled = true; settledVal = { err: String(e) }; });
  for (let i = 0; i < 500; i++) {
    const r = await raw("api/_test/gate-hold", { method: "GET", headers: LOADER });
    if (r.status === 200 && r.json?.reached === true) return;
    if (settled) {
      ok(false, `${label}: request finished before reaching hold`, settledVal?.status ? `${settledVal.status} ${settledVal.text.slice(0, 160)}` : JSON.stringify(settledVal));
      return;
    }
    await sleep(10);
  }
  ok(false, `${label}: timed out waiting for hold`);
}
async function reopen() {
  const r = await loaderCall("POST", "_load/reopen", {});
  ok(r.status === 200 && r.json?.reopened === true, "reopen after held race", r.text);
}
async function race(name, op, startReq) {
  const baseline = await snapshot();
  await arm(op);
  const pending = startReq();
  await waitReached(pending, name);
  const closed = await loaderCall("POST", "_load/close", {});
  ok(closed.status === 200 && closed.json?.closed === true, `${name}: close succeeds while request held`, closed.text);
  const atClose = await snapshot();
  ok(diffTables(baseline, atClose).length === 0, `${name}: no table changed before release`, diffTables(baseline, atClose));
  await releaseHold();
  const res = await pending;
  ok(res.status === 503, `${name}: held request gets 503 after close (got ${res.status})`, res.text.slice(0, 200));
  ok(res.headers.get("retry-after") === "30", `${name}: Retry-After 30`);
  ok((res.headers.get("content-type") || "").includes("application/json"), `${name}: JSON content type`, res.headers.get("content-type"));
  ok(res.json?.error === "closed", `${name}: JSON error closed`, res.text.slice(0, 200));
  const after = await snapshot();
  const diffs = diffTables(baseline, after);
  ok(diffs.length === 0, `${name}: zero table changes after close+release`, diffs);
  await reopen();
}

try {
  const sql = [
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',NULL,0,'alice','Alice','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (14,'Personal','personal','2026-01-01T00:00:00Z',1)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner','2026-01-01T00:00:00Z',1,14)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (1,'To Do','todo',0,'',0,14,1)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (2,'Done','done',1,'',1,14,1)",
    "INSERT OR REPLACE INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (1,'Board','2026-01-01T00:00:00Z',14,1)",
    "INSERT OR REPLACE INTO authtoken_token (key,created,user_id) VALUES ('tok1','2026-01-01T00:00:00Z',1)",
    `INSERT OR REPLACE INTO django_session (session_key,session_data,expire_date) VALUES ('${sha("sess1")}','{"user_id":1}','2030-01-01T00:00:00Z')`,
    "INSERT OR REPLACE INTO oauth2_provider_application (id,redirect_uris,client_type,authorization_grant_type,client_secret,name,user_id,skip_authorization,created,updated,algorithm,post_logout_redirect_uris,hash_client_secret,allowed_origins,registration_source,cimd_expires_at,client_id) VALUES (1,'https://client.example/cb','confidential','authorization-code','secret','Gate Test',NULL,0,'2026-01-01T00:00:00Z','2026-01-01T00:00:00Z','RS256','',1,'','manual',NULL,'conf-app')",
    `INSERT OR REPLACE INTO oauth2_provider_accesstoken (id,token,expires,scope,application_id,user_id,created,updated,source_refresh_token_id,id_token_id,token_checksum,resource) VALUES (700,'oauth-owner-active','2030-01-01T00:00:00Z','tasks',1,1,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',NULL,NULL,'gate-token-checksum','["https://todo.crowder.cloud/mcp"]')`,
    "INSERT OR REPLACE INTO integrations_googlecalendarconnection (id,calendar_id,refresh_token_encrypted,is_active,created_at,last_synced_at,last_sync_error,user_id) VALUES (1,'','bogus-not-a-token',1,'2026-01-01T00:00:00Z',NULL,'',1)",
  ];
  await seed(sql, 99100);
  const auth = { authorization: "Token tok1", "x-vtodo-now": String(NOW) };
  let r = await raw("api/v1/tasks/", { method: "POST", headers: { ...auth, "content-type": "application/json" }, body: JSON.stringify({ title: "Seed task" }) });
  ok(r.status === 201 && r.json?.id, "seed task created", `${r.status} ${r.text}`);
  const taskId = r.json.id;

  // API write race
  await race("API task create", "t10_task_create", () =>
    raw("api/v1/tasks/", { method: "POST", headers: { ...auth, "content-type": "application/json" }, body: JSON.stringify({ title: "Raced API task" }) }));

  // MCP tool call race
  await race("MCP create_task", "t10_task_create", () =>
    raw("mcp", {
      method: "POST",
      headers: {
        accept: "application/json, text/event-stream", "content-type": "application/json",
        authorization: "Bearer oauth-owner-active", "x-vtodo-now": String(NOW),
      },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "create_task", arguments: { title: "Raced MCP task" } } }),
    }));

  // Web form race (settings calendar disconnect form)
  const csrf = "a".repeat(64);
  const webHeaders = {
    cookie: `__Host-sessionid=sess1; __Host-csrftoken=${csrf}`,
    origin: "https://todo.crowder.cloud", "x-csrftoken": csrf, "x-vtodo-now": String(NOW),
  };
  await race("web form disconnect", "t23_gcal_disconnect_cleanup", () =>
    raw("integrations/google-calendar/disconnect/", { method: "POST", headers: webHeaders }));

  // Every kind of web action and page that keeps something.
  const form = (fields) => ({ method: "POST", headers: { ...webHeaders, "content-type": "application/x-www-form-urlencoded" }, body: new URLSearchParams(fields).toString() });
  const WEB = [
    ["board: new task", "t19_action", "board/tasks/panel/create/", { title: "Raced", status: "todo" }, "tasks_task"],
    ["project: new", "t20_act", "projects/new/", { workspace: "14", name: "Raced" }, "tasks_project"],
    ["workspace: new", "t20_act", "workspaces/new/", { name: "Raced" }, "workspaces_workspace"],
    ["My work: done", "t20m_complete", `my-work/tasks/${taskId}/complete/`, {}, "tasks_taskactivity"],
    ["Calendar: drag", "t20c_reschedule", `calendar/tasks/${taskId}/reschedule/`, { due_date: "2027-01-20" }, "tasks_taskactivity"],
    ["settings: agent", "t21_agent_create", "settings/agents/create/", { name: "Raced agent" }, "users_user"],
    ["settings: field", "t21_field_create", "settings/fields/", { name: "Raced field", kind: "text" }, "tasks_taskfield"],
  ];
  for (const [name, op, p, fields] of WEB) await race(name, op, () => raw(p, form(fields)));
  const keep = (extra) => seed([`UPDATE django_session SET session_data = '${JSON.stringify({ user_id: 1, ...extra })}' WHERE session_key = '${sha("sess1")}'`], seedVersion++);
  let seedVersion = 99200;
  for (const [p, op] of [["board/", "t19_web_page"], ["list/", "t19_web_page"], ["my-work/", "t20m_page"], ["calendar/", "t20c_page"], ["settings/", "t21_page"]]) {
    await keep({ _messages: [{ message: "Kept", level: 25, tags: "success" }] });
    await race(`page ${p} with a message`, op, () => raw(p, { headers: webHeaders }));
  }
  await keep({});

  // The answer gets lost after the object kept its work: done once, and the person sees it done.
  const lose = async (op) => {
    const r = await raw("api/_test/drop-after-commit", { method: "POST", headers: JSONL, body: JSON.stringify({ action: "arm", op }) });
    ok(r.status === 200 && r.json?.ok === true, `arm a lost answer for ${op}`, r.text);
  };
  const DCR = { method: "POST", headers: { "content-type": "application/json", "x-vtodo-now": String(NOW) }, body: JSON.stringify({ client_name: "Lost", redirect_uris: ["https://client.example/lost"], token_endpoint_auth_method: "none", grant_types: ["authorization_code", "refresh_token"] }) };
  for (const [name, op, send, table, plus] of [
    ...WEB.map(([n, op, p, fields, table]) => [n, op, () => raw(p, form(fields)), table, null]),
    ["app registration", "t06_dcr_register", () => raw("o/register/", DCR), "oauth2_provider_application", 1],
  ]) {
    const plain = await snapshot();
    const n0 = plain[table].length;
    await lose(op);
    const r1 = await send();
    ok(r1.status < 400, `${name}: answered after a lost answer (${r1.status})`, r1.text.slice(0, 200));
    const armed = await raw("api/_test/drop-after-commit", { headers: LOADER });
    ok(armed.json?.count === 0, `${name}: the answer of ${op} was lost`, armed.text);
    const n1 = (await snapshot())[table].length;
    ok(plus === null ? n1 > n0 : n1 === n0 + plus, `${name}: done (${table} ${n0} -> ${n1})`);
    if (["tasks_task", "tasks_project", "workspaces_workspace", "users_user", "tasks_taskfield"].includes(table)) ok(n1 === n0 + 1, `${name}: done once (${table} ${n0} -> ${n1})`);
  }

  // A web comment with a file keeps its answer before the Worker handles uploads: a lost
  // answer must not save the comment or its history line twice.
  {
    await keep({ active_workspace_id: 14 });
    const beforeComments = (await snapshot()).tasks_taskcomment.length;
    const beforeAct = (await snapshot()).tasks_taskactivity.filter((r) => r.includes("commented")).length;
    await lose("t19_action");
    const sent = await raw(`board/tasks/${taskId}/comments/`, form({ body: "x", file_ids: "00000000-0000-4000-8000-000000000001" }));
    ok(sent.status < 400, `comment with a file answers after a lost answer (${sent.status})`, sent.text.slice(0, 200));
    const armed = await raw("api/_test/drop-after-commit", { headers: LOADER });
    ok(armed.json?.count === 0, "comment with a file: t19_action answer was lost", armed.text);
    const snap = await snapshot();
    const newComments = snap.tasks_taskcomment.length - beforeComments;
    const newAct = snap.tasks_taskactivity.filter((r) => r.includes("commented")).length - beforeAct;
    ok(newComments === 1, `comment with a file saved once (${newComments})`, snap.tasks_taskcomment.slice(-3));
    ok(newAct === 1, `comment with a file wrote one history line (${newAct})`, snap.tasks_taskactivity.slice(-5));
  }

  // The operation itself takes away the right it needed: asked again, it still answers "done".
  {
    await seed([
      "INSERT INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (77,'!',NULL,0,'bo','Bo','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
      "INSERT INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (77,'Shared','shared','2026-01-01T00:00:00Z',NULL)",
      "INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (77,'owner','2026-01-01T00:00:00Z',77,77)",
      "INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (78,'owner','2026-01-01T00:00:00Z',1,77)",
    ], seedVersion++);
    await keep({ active_workspace_id: 77 });
    const op = "t20_act";
    const before = (await snapshot()).workspaces_membership.length;
    await lose(op);
    const r = await raw("workspaces/members/78/remove/", form({}));
    ok(r.status === 302 && !/error|sign-in/.test(r.headers?.get?.("location") ?? ""), `leave a workspace: answered after a lost answer (${r.status})`, r.text.slice(0, 200));
    const armed = await raw("api/_test/drop-after-commit", { headers: LOADER });
    ok(armed.json?.count === 0, "leave a workspace: the answer was lost", armed.text);
    const snap = await snapshot();
    const left = snap.workspaces_membership.length;
    ok(left === before - 1, `leave a workspace: gone (${before} -> ${left})`);
    const kept = JSON.stringify(snap.django_session);
    ok(!/owner|permission|not found|can't/i.test(kept.match(/_messages.*/)?.[0] ?? ""), "leave a workspace: no refusal shown", kept.slice(0, 400));
  }

  // Nobody can choose the id of a web action's receipt: the same id sent in every place a
  // request has, by the same and by another person, does the work each time.
  {
    await seed([`INSERT INTO django_session (session_key,session_data,expire_date) VALUES ('${sha("sess77")}','{"user_id":77}','2030-01-01T00:00:00Z')`], seedVersion++);
    await keep({ active_workspace_id: 14 });
    const chosen = "chosen-by-a-client";
    const sent = (who, fields) => ({ method: "POST", body: new URLSearchParams({ ...fields, _request_id: chosen, request_id: chosen }).toString(),
      headers: { ...webHeaders, cookie: `__Host-sessionid=${who}; __Host-csrftoken=${csrf}`, "content-type": "application/x-www-form-urlencoded",
        "idempotency-key": chosen, "x-test-request-id": chosen, "x-vtodo-request-id": chosen, "x-vtodo-client-key": chosen, "x-request-id": chosen } });
    for (const [name, p, fields, table] of [
      ["t20_act", "workspaces/new/", { name: "Chosen" }, "workspaces_workspace"],
      ["t19_action", "board/tasks/panel/create/", { title: "Chosen", status: "todo" }, "tasks_task"],
      ["t21_agent_create", "settings/agents/create/", { name: "Chosen" }, "users_user"],
    ]) for (const who of ["sess1", "sess77", "sess1"]) {
      if (name === "t19_action" && who === "sess77") continue; // Bo has no board in this seed
      const n0 = (await snapshot())[table].length;
      const r = await raw(p, sent(who, fields));
      const n1 = (await snapshot())[table].length;
      ok(r.status < 400 && n1 === n0 + 1, `${name}: a chosen id does nothing for ${who} (${r.status}, ${n0} -> ${n1})`, r.text.slice(0, 200));
    }
    const kept = JSON.stringify((await snapshot()).request_receipts ?? "");
    ok(kept.length > 2 && !kept.includes(chosen), "no receipt has a chosen id");
  }

  // The same id asked again (only a test can: loader token): the same person's same request gives
  // the kept answer; another body, another action or another person does its own work; signed
  // out gets nothing.
  {
    await seed([
      "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (79,'member','2026-01-01T00:00:00Z',77,14)",
      `UPDATE django_session SET session_data = '{"user_id":77,"active_workspace_id":14}' WHERE session_key = '${sha("sess77")}'`,
    ], seedVersion++);
    const same = (who, fields, now = NOW) => ({ method: "POST", body: new URLSearchParams(fields).toString(),
      headers: { ...webHeaders, ...LOADER, cookie: `__Host-sessionid=${who}; __Host-csrftoken=${csrf}`, "content-type": "application/x-www-form-urlencoded", "x-test-request-id": "same-id", "x-vtodo-now": String(now) } });
    const count = async (t) => (await snapshot())[t].length;
    const step = async (what, p, table, plus, init, status) => {
      const n0 = await count(table), r = await raw(p, init), n1 = await count(table);
      ok(n1 === n0 + plus && (status ? r.status === status : r.status < 400), `same id, ${what}: ${r.status}, ${n1 - n0} new, expected ${plus}`, r.text.slice(0, 200));
      return r;
    };
    const create = "board/tasks/panel/create/", F = { title: "Same", status: "todo" };
    const first = await step("first", create, "tasks_task", 1, same("sess1", F));
    const again = await step("the same again", create, "tasks_task", 0, same("sess1", F));
    ok(first.text.length > 100 && again.text.length === first.text.length, "same id, the same again: the first answer");
    await step("another body", create, "tasks_task", 1, same("sess1", { ...F, title: "Other" }));
    await step("another person", create, "tasks_task", 1, same("sess77", F));
    await step("signed out", create, "tasks_task", 0, same("nobody", F), 302);
    const done = (id) => `my-work/tasks/${id}/complete/`;
    const own = (await snapshot()).tasks_task.at(-1)[0];
    await step("My work", done(own), "tasks_taskactivity", 1, same("sess77", {}));
    await step("My work again", done(own), "tasks_taskactivity", 0, same("sess77", {}));
    // Kept for ten minutes, also without the timer.
    const kept = () => count("request_receipts");
    ok(await kept() > 3, "receipts are kept");
    await step("a write eleven minutes later", create, "tasks_task", 1, same("sess1", F, NOW + 660));
    const left = (await snapshot()).request_receipts.filter((r) => JSON.stringify(r).includes("web:"));
    ok(left.length === 1, `only the newest web receipt is left (${left.length})`);
  }

  // Job finish race (scheduled purge job held at t23_job_finish)
  await race("job finish", "t23_job_finish", () =>
    raw("api/_test/scheduled", { method: "POST", headers: { ...JSONL, "x-vtodo-now": String(NOW) }, body: JSON.stringify({ action: "purge", nowMs: NOW * 1000 }) }));

  // Attachment finish race: start an upload first, then hold only the finish write.
  const startRes = await raw(`api/v1/tasks/${taskId}/attachments/start/`, {
    method: "POST", headers: { ...auth, "content-type": "application/json" },
    body: JSON.stringify({ filename: "race.txt", content_type: "text/plain", size: 5 }),
  });
  ok(startRes.status === 201 && startRes.json?.file_id, "attachment upload started", `${startRes.status} ${startRes.text}`);
  const fileId = startRes.json.file_id;
  await race("attachment finish", "t14_attachment_finish", () =>
    raw(`api/v1/tasks/${taskId}/attachments/finish/`, {
      method: "POST", headers: { ...auth, "content-type": "application/json" },
      body: JSON.stringify({ file_id: fileId }),
    }));

  // Socket / SSE race: close after live auth marker, before the object WebSocket accept.
  await race("socket connect", "websocket", () =>
    raw("api/v1/events/?heartbeat_ms=100&max_ms=60000", {
      headers: { cookie: "__Host-sessionid=sess1", "x-vtodo-now": String(NOW) },
    }));

  // Per-request object call measurement: the Worker pre-gate call is gone, so a
  // normal request is route gate + its own object calls (old Worker pre-gate added one more).
  const callCount = async (fn) => {
    let r = await raw("api/_test/gate-hold", { method: "POST", headers: JSONL, body: JSON.stringify({ action: "reset" }) });
    ok(r.status === 200, "reset call counter", r.text);
    await fn();
    r = await raw("api/_test/gate-hold", { headers: LOADER });
    return r.json?.object_calls;
  };
  const upCalls = await callCount(() => raw("up"));
  ok(upCalls === 0, `health makes 0 object calls (got ${upCalls})`);
  const meCalls = await callCount(() => raw("api/v1/me/", { headers: { authorization: "Token none", "x-vtodo-now": String(NOW) } }));
  ok(meCalls === 2, `GET /api/v1/me/ makes 2 object calls: route gate + auth (got ${meCalls}; old Worker pre-gate made 3)`);
  const boardCalls = await callCount(() => raw("board/", { headers: { "x-vtodo-now": String(NOW) } }));
  ok(boardCalls === 1, `unauthenticated GET /board/ makes 1 object call: route gate (got ${boardCalls}; old made 2)`);
  const staticCalls = await callCount(() => raw("static/app.css"));
  ok(staticCalls === 1, `GET /static/app.css still checks the object gate once (got ${staticCalls})`);
} catch (e) {
  console.error("GATE CHECK ERROR:", e?.message ?? e);
  process.exitCode = 1;
} finally {
  server.close();
  await mf.dispose();
}
console.log(`${checks} object-gate checks, ${failed} failed`);
if (failed) process.exit(1);
