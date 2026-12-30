// Google Calendar, the scheduled jobs and the queue of files to delete, live updates (who gets them, reconnecting), and
// that a repeated API or MCP call does its work once.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import http from "node:http";
import { start } from "../local.mjs";

let checks = 0;
const ok = (cond, msg, more = "") => {
  checks++;
  if (!cond) {
    console.error("FAIL", msg, typeof more === "string" ? more : JSON.stringify(more));
    throw new Error(msg + (more ? `: ${typeof more === "string" ? more : JSON.stringify(more)}` : ""));
  }
};
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const KEY = "Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88=";
const NOW = 1800000000; // 2027-01-15T08:00:00Z (future fixed clock so alarms do not fire in real time)
const COOKIE = (token) => `__Host-sessionid=${token}`;

// One local stand-in for Google, vUpload and the heartbeat endpoint.
const state = {
  tokenThrows: false, noRefresh: false, createCalendarFails: false, delayMs: 0,
  eventApiFail: false, events: new Map(), nextEvent: 1, calls: [], vupload: new Map(), uploadFail: new Set(),
  uploads: new Map(), uploadSeq: 0,
  heartbeats: [],
};
const server = http.createServer(async (req, res) => {
  let body = "";
  for await (const c of req) body += c;
  state.calls.push({ method: req.method, url: req.url, body });
  const send = (status, obj) => {
    res.statusCode = status;
    if (obj === undefined) { res.end(); return; }
    res.setHeader("content-type", "application/json");
    res.end(JSON.stringify(obj));
  };
  try {
    if (req.url === "/oauth/token" && req.method === "POST") {
      const form = new URLSearchParams(body);
      const refresh = form.get("refresh_token") || "";
      if (state.tokenThrows) { res.destroy(); return; }
      if (form.get("grant_type") === "refresh_token" && refresh === "rt-bad") {
        send(400, { error: "invalid_grant" }); return;
      }
      if (state.noRefresh && form.get("grant_type") === "authorization_code") { send(200, { access_token: "at-x" }); return; }
      send(200, { access_token: "at-1", refresh_token: "rt-123" });
      return;
    }
    if (req.url === "/oauth/revoke" && req.method === "POST") { send(200, {}); return; }
    if (state.delayMs) await sleep(state.delayMs);
    if (req.url === "/api/calendars" && req.method === "POST") {
      if (state.createCalendarFails) { send(500, { error: "quota" }); return; }
      send(200, { id: "cal-abc" }); return;
    }
    let m = /^\/api\/calendars\/([^/]+)\/events$/.exec(req.url);
    if (m && req.method === "POST") {
      if (state.eventApiFail && req.url.includes("cal-11")) { send(500, { error: "boom" }); return; }
      const payload = JSON.parse(body);
      const id = `evt-${state.nextEvent++}`;
      state.events.set(id, payload);
      send(200, { id }); return;
    }
    m = /^\/api\/calendars\/([^/]+)\/events\/([^/]+)$/.exec(req.url);
    if (m) {
      if (state.eventApiFail && req.url.includes("cal-11")) { send(500, { error: "boom" }); return; }
      if (req.method === "PUT") { state.events.set(m[2], JSON.parse(body)); send(200, { id: m[2] }); return; }
      if (req.method === "DELETE") { state.events.delete(m[2]); send(204); return; }
    }
    m = /^\/api\/calendars\/([^/]+)$/.exec(req.url);
    if (m && req.method === "DELETE") { if (state.eventApiFail && req.url.includes("cal-11")) { send(500, { error: "boom" }); return; } send(204); return; }
    if (req.url.startsWith("/bucket/") && req.method === "PUT") { send(200, { ok: true }); return; }
    if (req.url === "/v1/uploads" && req.method === "POST") {
      const bodyIn = JSON.parse(body);
      const id = `00000000-0000-4000-8000-${String(++state.uploadSeq).padStart(12, "0")}`;
      const up = { id, owner: bodyIn.owner, filename: bodyIn.filename, content_type: bodyIn.content_type, size: bodyIn.size, status: "ready" };
      state.uploads.set(id, up);
      send(201, { file: { ...up, status: "pending" }, upload_url: `${base}/bucket/${id}`, upload_method: "PUT", upload_headers: { "Content-Type": bodyIn.content_type }, expires_at: "2030-01-01T00:00:00Z" });
      return;
    }
    m = /^\/v1\/files\/([^/]+)\/complete$/.exec(req.url);
    if (m && req.method === "POST") {
      const up = state.uploads.get(m[1]);
      if (!up) { send(404, { error: { code: "not_found", message: "no file" } }); return; }
      send(200, up); return;
    }
    m = /^\/v1\/files\/([^/]+)$/.exec(req.url);
    if (m && req.method === "GET") {
      const up = state.uploads.get(m[1]);
      if (!up) { send(404, { error: { code: "not_found", message: "no file" } }); return; }
      send(200, up); return;
    }
    if (req.url.startsWith("/v1/files/") && req.method === "DELETE") {
      const id = req.url.slice("/v1/files/".length);
      if (state.uploadFail.has(id)) { send(500, { error: { code: "error", message: "nope" } }); return; }
      send(204); return;
    }
    if (req.url.startsWith("/v1/owners/") && req.method === "DELETE") { send(204); return; }
    if (req.url === "/heartbeat" && req.method === "POST") { state.heartbeats.push(JSON.parse(body)); send(200, { ok: true }); return; }
    send(404, { error: "no route", url: req.url });
  } catch (e) { send(500, { error: String(e) }); }
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const base = `http://127.0.0.1:${server.address().port}`;
const callsTo = (substr) => state.calls.filter((c) => c.url.includes(substr));
const resetCalls = () => { state.calls.length = 0; };

const ctx = await start({
  autoOpen: true,
  env: {
    TEST_MODE: "1", LOADER_TESTING: "1", GOOGLE_CLIENT_ID: "cid", GOOGLE_CLIENT_SECRET: "csec",
    GOOGLE_AUTH_URL: `${base}/oauth/auth`, GOOGLE_TOKEN_URL: `${base}/oauth/token`,
    GOOGLE_REVOKE_URL: `${base}/oauth/revoke`, GOOGLE_CALENDAR_API_BASE: `${base}/api`,
    HEARTBEAT_URL: `${base}/heartbeat`, VUPLOAD_FAKE_URL: `${base}`, VUPLOAD_URL: "https://vupload.internal",
    VUPLOAD_APP_KEY: "vup-test-key", INTEGRATIONS_ENCRYPTION_KEY: KEY, CRON_KEY: "cron-secret-123",
  },
});

let migN = 99200;
const sqlStatements = async (statements) => {
  const r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: migN++, name: "jobs_seed", statements }]) }, { "x-vtodo-now": String(NOW) });
  ok(r.status === 200 && r.json?.ok === true, "seed migration", r.text);
};
const dump = async (table, after = "") => {
  const r = await ctx.call("POST", "_load/dump", { table, after, limit: 500 }, { "x-loader-token": "test-loader-secret" });
  ok(r.status === 200 && r.json?.ok === true, `dump ${table}`, r.text);
  return r.json.rows;
};
// Fernet as the app keeps Google's tokens: version, time, IV, AES-128-CBC, then an HMAC over all of it.
const [signKey, sealKey] = [Buffer.from(KEY, "base64url").subarray(0, 16), Buffer.from(KEY, "base64url").subarray(16)];
const fernetMac = (body) => crypto.createHmac("sha256", signKey).update(body).digest();
const fernet = (plain) => {
  const head = Buffer.alloc(9); head[0] = 0x80; head.writeBigUInt64BE(BigInt(NOW), 1);
  const iv = crypto.randomBytes(16), c = crypto.createCipheriv("aes-128-cbc", sealKey, iv);
  const body = Buffer.concat([head, iv, c.update(plain, "utf8"), c.final()]);
  const token = Buffer.concat([body, fernetMac(body)]).toString("base64url");
  return token + "=".repeat(-token.length & 3);
};
const unfernet = (token) => {
  const b = Buffer.from(token, "base64url"), body = b.subarray(0, -32);
  if (b[0] !== 0x80 || !crypto.timingSafeEqual(fernetMac(body), b.subarray(-32))) return null;
  const d = crypto.createDecipheriv("aes-128-cbc", sealKey, body.subarray(9, 25));
  return Buffer.concat([d.update(body.subarray(25)), d.final()]).toString("utf8");
};
const sessionSeed = (sid, uid) => `INSERT OR REPLACE INTO django_session (session_key,session_data,expire_date) VALUES ('${sha(sid)}','{"user_id":${uid}','2030-01-01T00:00:00Z')`.replace('"user_id":' + uid, `"user_id":${uid}`);
const sched = async (body, headers = {}) => ctx.call("POST", "api/_test/scheduled", body, { "x-vtodo-now": String(NOW), ...headers });

try {
  // ---- seed users/workspaces/tasks/sessions ----
  await sqlStatements([
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',NULL,0,'alice','Alice','',1,0,'2026-01-01T00:00:00Z','America/Denver','human',NULL)",
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (2,'!',NULL,0,'bob','Bob','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (3,'!',NULL,0,'eve','Eve','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (14,'Personal','personal','2026-01-01T00:00:00Z',1)",
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (15,'Shared','shared','2026-01-01T00:00:00Z',NULL)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner','2026-01-01T00:00:00Z',1,14)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (2,'owner','2026-01-01T00:00:00Z',1,15)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (3,'member','2026-01-01T00:00:00Z',2,15)",
    "INSERT OR REPLACE INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (14,'Personal Board','2026-01-01T00:00:00Z',14,1)",
    "INSERT OR REPLACE INTO boards_board (id,name,created_at,workspace_id,user_id) VALUES (15,'Shared Board','2026-01-01T00:00:00Z',15,1)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (1,'To Do','todo',0,'',0,14,1)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (2,'To Do','todo',0,'',0,15,1)",
    "INSERT OR REPLACE INTO authtoken_token (key,created,user_id) VALUES ('tok1','2026-01-01T00:00:00Z',1)",
    "INSERT OR REPLACE INTO authtoken_token (key,created,user_id) VALUES ('tok2','2026-01-01T00:00:00Z',2)",
    `INSERT OR REPLACE INTO django_session (session_key,session_data,expire_date) VALUES ('${sha("sess1")}','{"user_id":1}','2030-01-01T00:00:00Z')`,
    `INSERT OR REPLACE INTO django_session (session_key,session_data,expire_date) VALUES ('${sha("sess2")}','{"user_id":2}','2030-01-01T00:00:00Z')`,
    `INSERT OR REPLACE INTO django_session (session_key,session_data,expire_date) VALUES ('${sha("sess3")}','{"user_id":3}','2030-01-01T00:00:00Z')`,
    "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (100,'Renew passport','notes','todo',0,'2026-07-04','[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,1,0,NULL,'completion','', '09:00:00',45,14,NULL,NULL,NULL,'u1',NULL,'{}','{}')",
    "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (101,'All day task','','todo',1,'2026-08-01','[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,1,0,NULL,'completion','', NULL,NULL,14,NULL,NULL,NULL,'u2',NULL,'{}','{}')",
    "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (102,'Winter DST','','todo',2,'2027-01-15','[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,1,0,NULL,'completion','', '09:00:00',NULL,14,NULL,NULL,NULL,'u3',NULL,'{}','{}')",
    "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (103,'Shared task','','todo',0,'2026-07-05','[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,1,0,NULL,'completion','', '10:00:00',30,15,NULL,NULL,NULL,'u4',NULL,'{}','{}')",
    "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (105,'Dependency blocker','','todo',1,'2026-07-05','[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,1,0,NULL,'completion','', '10:00:00',30,15,NULL,NULL,NULL,'u6',NULL,'{}','{}')",
    "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (106,'Moves workspace','','todo',2,'2026-07-05','[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,1,0,NULL,'completion','', '10:00:00',30,15,NULL,NULL,NULL,'u7',NULL,'{}','{}')",
    "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (104,'Done task','','done',3,'2026-07-06','[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z','2026-07-01T00:00:00Z',1,0,NULL,'completion','', '11:00:00',30,14,NULL,NULL,NULL,'u5',NULL,'{}','{}')",
  ]);

  // ---- connect/callback: validation, failures, success, old-host redirect URIs ----
  const cookie1 = { cookie: COOKIE("sess1"), "x-vtodo-now": String(NOW), "x-vtodo-now-iso": "2027-01-15T08:00:00Z" };
  let r = await ctx.call("GET", "settings/calendar/", undefined, cookie1);
  ok(r.status === 200 && r.text.includes("Not connected") && r.text.includes("Connect Google Calendar"), "settings page not connected", r.text.slice(0, 300));
  r = await ctx.call("GET", "integrations/google-calendar/connect/", undefined, cookie1);
  ok(r.status === 302, "connect redirects");
  const authLoc = new URL(r.headers.get("location"));
  ok(authLoc.pathname === "/oauth/auth" && authLoc.searchParams.get("client_id") === "cid"
    && authLoc.searchParams.get("redirect_uri") === "https://todo.crowder.cloud/integrations/google-calendar/callback/"
    && authLoc.searchParams.get("response_type") === "code"
    && authLoc.searchParams.get("scope") === "https://www.googleapis.com/auth/calendar"
    && authLoc.searchParams.get("access_type") === "offline" && authLoc.searchParams.get("prompt") === "consent",
    "connect auth URL params", r.headers.get("location"));
  const goodState = authLoc.searchParams.get("state");
  ok(goodState && goodState.length >= 43, "state random");
  const sessRow = (await dump("django_session")).find((row) => row[0] === sha("sess1"));
  ok(JSON.parse(sessRow[1]).google_calendar_oauth_state === goodState, "state stored in session");
  r = await ctx.call("GET", `integrations/google-calendar/callback/?code=x&state=wrong`, undefined, cookie1);
  ok(r.status === 302 && r.headers.get("location") === "/settings/calendar/", "callback mismatch redirects");
  ok((await dump("integrations_googlecalendarconnection")).length === 0, "mismatched state creates no connection");
  ok(!JSON.parse((await dump("django_session")).find((row) => row[0] === sha("sess1"))[1]).google_calendar_oauth_state, "state popped on callback");
  r = await ctx.call("GET", "settings/calendar/", undefined, cookie1);
  ok(r.text.includes("Google Calendar connection failed. Please try again."), "error message shown once");

  // missing refresh token
  state.noRefresh = true;
  const st2 = (await ctx.call("GET", "integrations/google-calendar/connect/", undefined, cookie1)).headers.get("location");
  const st2v = new URL(st2).searchParams.get("state");
  r = await ctx.call("GET", `integrations/google-calendar/callback/?code=x&state=${st2v}`, undefined, cookie1);
  ok(r.status === 302 && (await dump("integrations_googlecalendarconnection")).length === 0, "no refresh token creates no connection");
  r = await ctx.call("GET", "settings/calendar/", undefined, cookie1);
  ok(r.text.includes("refresh token") && r.text.includes("myaccount.google.com/permissions"), "no refresh token message");
  state.noRefresh = false;

  // calendar creation failure leaves connection connecting
  state.createCalendarFails = true;
  const st3 = new URL((await ctx.call("GET", "integrations/google-calendar/connect/", undefined, cookie1)).headers.get("location")).searchParams.get("state");
  r = await ctx.call("GET", `integrations/google-calendar/callback/?code=x&state=${st3}`, undefined, cookie1);
  ok(r.status === 302, "callback create fail redirects");
  let conns = await dump("integrations_googlecalendarconnection");
  ok(conns.length === 1 && conns[0][1] === "" && conns[0][3] === 1, "create calendar failure leaves CONNECTING active row", conns);
  r = await ctx.call("GET", "settings/calendar/", undefined, cookie1);
  ok(r.text.includes("Setup incomplete") && r.text.replaceAll("&#39;", "'").includes("Couldn't create the vTodo calendar"), "connecting state on settings page");
  state.createCalendarFails = false;
  const st4 = new URL((await ctx.call("GET", "integrations/google-calendar/connect/", undefined, cookie1)).headers.get("location")).searchParams.get("state");
  r = await ctx.call("GET", `integrations/google-calendar/callback/?code=x&state=${st4}`, undefined, cookie1);
  ok(r.status === 302 && r.headers.get("location") === "/settings/calendar/", "successful callback redirects settings");
  conns = await dump("integrations_googlecalendarconnection");
  ok(conns[0][1] === "cal-abc" && conns[0][3] === 1 && conns[0][2] !== "rt-123", "connection stores encrypted refresh token + calendar", conns.slice(0, 2));
  ok(unfernet(conns[0][2]) === "rt-123", "refresh token decrypts with existing key", conns[0][2]);

  // old host connect keeps old callback and same host callback works
  const oldCookie = { cookie: COOKIE("sess1"), "x-vtodo-now": String(NOW), "x-vtodo-now-iso": "2027-01-15T08:00:00Z" };
  r = await ctx.mf.dispatchFetch("https://vtodo.crowdersoup.com/integrations/google-calendar/connect/", { headers: oldCookie, redirect: "manual" });
  ok(r.status === 302, "old host connect answers without redirect");
  const oldUrl = new URL(r.headers.get("location"));
  ok(oldUrl.searchParams.get("redirect_uri") === "https://vtodo.crowdersoup.com/integrations/google-calendar/callback/", "old host callback URI kept", oldUrl.href);
  const oldState = oldUrl.searchParams.get("state");
  const oldPage = await ctx.mf.dispatchFetch("https://vtodo.crowdersoup.com/settings/calendar/", { headers: oldCookie, redirect: "manual" });
  ok(oldPage.status === 302 && oldPage.headers.get("location")?.startsWith("https://todo.crowder.cloud/settings/calendar/"), "old settings page redirects to new host");
  const oldCb = await ctx.mf.dispatchFetch(`https://vtodo.crowdersoup.com/integrations/google-calendar/callback/?code=x&state=${oldState}`, { headers: oldCookie, redirect: "manual" });
  ok(oldCb.status === 302 && oldCb.headers.get("location") === "/settings/calendar/", "old host callback answers", `${oldCb.status} ${oldCb.headers.get("location")}`);
  // ensure one connection again (old callback updated the same row)
  conns = await dump("integrations_googlecalendarconnection");
  ok(conns.length === 1 && conns[0][1] === "cal-abc", "old callback updates same user connection");

  // ---- Google synchronisation: local wall time, DST, snapshots, unrelated changes ----
  r = await ctx.call("GET", "settings/calendar/", undefined, cookie1);
  ok(r.text.includes("Sync pending"), "connected first sync pending");
  resetCalls();
  r = await sched({ action: "google", nowMs: NOW * 1000 });
  ok(r.status === 200 && r.json?.jobs?.[0]?.detail?.synced === 1, "google job syncs one connection", r.text);
  ok(state.events.size === 3, "three eligible personal tasks create events", [...state.events.entries()]);
  const evById = (title) => [...state.events.values()].find((e) => e.summary === title);
  const summer = evById("Renew passport");
  ok(summer?.start?.dateTime === "2026-07-04T09:00:00-06:00" && summer.start.timeZone === "America/Denver", "Denver summer wall time offset + timeZone", summer);
  ok(summer?.end?.dateTime === "2026-07-04T09:45:00-06:00" && summer.end.timeZone === "America/Denver", "end duration in local zone", summer);
  const allDay = evById("All day task");
  ok(allDay?.start?.date === "2026-08-01" && allDay?.end?.date === "2026-08-01" && !allDay.start.dateTime, "all-day event payload", allDay);
  const winter = evById("Winter DST");
  ok(winter?.start?.dateTime === "2027-01-15T09:00:00-07:00" && winter?.end?.dateTime === "2027-01-15T09:30:00-07:00", "Denver winter DST offset and default 30m", winter);
  ok(!evById("Shared task") && !evById("Done task"), "shared and completed tasks not synced");
  let links = await dump("integrations_externallink");
  ok(links.length === 3, "three external links", links);
  const linkSummer = links.find((l) => l[6] === 100);
  const meta = JSON.parse(linkSummer[5]);
  ok(meta.timezone === "America/Denver" && meta.snapshot_version === 2 && meta.title === "Renew passport" && meta.duration_minutes === 45, "link metadata snapshot has zone/version", meta);
  r = await ctx.call("GET", "settings/calendar/", undefined, cookie1);
  ok(r.text.includes("Connected") && r.text.includes("Last synced"), "settings page shows connected after sync");

  resetCalls();
  r = await sched({ action: "google", nowMs: NOW * 1000 + 60000 });
  ok(r.status === 200 && callsTo("/events").length === 0, "unchanged sync makes no event calls", r.text);
  // unrelated change does not push
  await sqlStatements(["UPDATE tasks_task SET tags='[\"urgent\"]', \"order\"=9 WHERE id=100"]);
  resetCalls();
  r = await sched({ action: "google", nowMs: NOW * 1000 + 120000 });
  ok(r.status === 200 && callsTo("/events").length === 0, "unrelated task edit does not push", r.text);
  // relevant change updates once
  await sqlStatements(["UPDATE tasks_task SET title='Renew passport NOW' WHERE id=100"]);
  resetCalls();
  r = await sched({ action: "google", nowMs: NOW * 1000 + 180000 });
  ok(r.status === 200 && callsTo("/events").length === 1 && callsTo("/oauth/token").length === 1, "title change refreshes token and PUTs once", state.calls.map((c) => c.method + " " + c.url));
  ok(evById("Renew passport NOW"), "remote event updated");
  resetCalls();
  r = await sched({ action: "google", nowMs: NOW * 1000 + 240000 });
  ok(callsTo("/events").length === 0, "updated snapshot does not push again");
  // timezone change updates once and payload moves
  await sqlStatements(["UPDATE users_user SET timezone='UTC' WHERE id=1"]);
  resetCalls();
  r = await sched({ action: "google", nowMs: NOW * 1000 + 300000 });
  ok(r.status === 200 && callsTo("/events").length === 3, "timezone change updates linked events once", state.calls.map((c) => c.method + " " + c.url));
  const summerUtc = evById("Renew passport NOW");
  ok(summerUtc?.start?.dateTime === "2026-07-04T09:00:00+00:00" && summerUtc.start.timeZone === "UTC", "timezone change rewrites payload to UTC", summerUtc);
  links = await dump("integrations_externallink");
  ok(JSON.parse(links.find((l) => l[6] === 100)[5]).timezone === "UTC", "metadata timezone updated");
  resetCalls();
  r = await sched({ action: "google", nowMs: NOW * 1000 + 360000 });
  ok(callsTo("/events").length === 0, "new timezone snapshot stable");
  // metadata from the old app, without zone or version: UTC owner does not resend the event
  await sqlStatements(["UPDATE integrations_externallink SET metadata='{\"title\":\"Renew passport NOW\",\"notes\":\"notes\",\"due_date\":\"2026-07-04\",\"due_time\":\"09:00:00\",\"duration_minutes\":45}' WHERE task_id=100"]);
  resetCalls();
  r = await sched({ action: "google", nowMs: NOW * 1000 + 420000 });
  ok(callsTo("/events").length === 0, "old UTC metadata does not resend linked event", r.text);
  links = await dump("integrations_externallink");
  const upgraded = JSON.parse(links.find((l) => l[6] === 100)[5]);
  ok(upgraded.timezone === "UTC" && upgraded.snapshot_version === 2, "old UTC metadata upgraded without PUT", upgraded);
  resetCalls();
  r = await sched({ action: "google", nowMs: NOW * 1000 + 450000 });
  ok(callsTo("/events").length === 0, "upgraded metadata stable", r.text);
  // non-UTC old metadata: all-day not resent, timed updated once by PUT on same event id (no POST/duplicate)
  await sqlStatements([
    "UPDATE users_user SET timezone='America/Denver' WHERE id=1",
    "UPDATE integrations_externallink SET metadata='{\"title\":\"Renew passport NOW\",\"notes\":\"notes\",\"due_date\":\"2026-07-04\",\"due_time\":\"09:00:00\",\"duration_minutes\":45}' WHERE task_id=100",
    "UPDATE integrations_externallink SET metadata='{\"title\":\"All day task\",\"notes\":\"\",\"due_date\":\"2026-08-01\",\"due_time\":null,\"duration_minutes\":null}' WHERE task_id=101",
    "UPDATE integrations_externallink SET metadata='{\"title\":\"Winter DST\",\"notes\":\"\",\"due_date\":\"2027-01-15\",\"due_time\":\"09:00:00\",\"duration_minutes\":null,\"timezone\":\"America/Denver\",\"snapshot_version\":2}' WHERE task_id=102",
  ]);
  const eventCountBeforeLegacy = state.events.size;
  const timedExternal = [...state.events.entries()].find(([, e]) => e.summary === "Renew passport NOW")?.[0];
  resetCalls();
  r = await sched({ action: "google", nowMs: NOW * 1000 + 480000 });
  const legacyPuts = callsTo("/events/").filter((c) => c.method === "PUT");
  const legacyPosts = callsTo("/events").filter((c) => c.method === "POST");
  ok(legacyPuts.length === 1 && legacyPosts.length === 0 && legacyPuts[0].url.endsWith("/" + timedExternal), "old non-UTC metadata updates one timed event by PUT, never creates duplicates", state.calls.map((c) => c.method + " " + c.url));
  ok(state.events.size === eventCountBeforeLegacy && state.events.has(timedExternal), "event count and id unchanged after old metadata sync");
  resetCalls();
  r = await sched({ action: "google", nowMs: NOW * 1000 + 500000 });
  ok(callsTo("/events").length === 0, "old metadata upgraded stable", r.text);
  // archive task retires event + link
  await sqlStatements(["UPDATE tasks_task SET is_archived=1 WHERE id=102"]);
  const winterEvt = [...links].find((l) => l[6] === 102);
  resetCalls();
  r = await sched({ action: "google", nowMs: NOW * 1000 + 540000 });
  ok(callsTo("/events/").some((c) => c.method === "DELETE"), "ineligible task deletes event", state.calls.map((c) => c.method + " " + c.url));
  links = await dump("integrations_externallink");
  ok(!links.some((l) => l[6] === 102) && !state.events.has(winterEvt[2]), "event and link removed for archived task");

  // ---- per-connection failure isolation: auth revoke, API error, healthy ----
  const encBad = fernet("rt-bad");
  const encApi = fernet("rt-api");
  await sqlStatements([
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (4,'!',NULL,0,'carol','Carol','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (5,'!',NULL,0,'dave','Dave','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (6,'!',NULL,0,'erin','Erin','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (24,'CarolP','personal','2026-01-01T00:00:00Z',4)",
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (25,'DaveP','personal','2026-01-01T00:00:00Z',5)",
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (26,'ErinP','personal','2026-01-01T00:00:00Z',6)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (24,'owner','2026-01-01T00:00:00Z',4,24)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (25,'owner','2026-01-01T00:00:00Z',5,25)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (26,'owner','2026-01-01T00:00:00Z',6,26)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (24,'To Do','todo',0,'',0,24,4)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (25,'To Do','todo',0,'',0,25,5)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (26,'To Do','todo',0,'',0,26,6)",
    `INSERT OR REPLACE INTO integrations_googlecalendarconnection (id,calendar_id,refresh_token_encrypted,is_active,created_at,last_synced_at,last_sync_error,user_id) VALUES (10,'cal-10','${encBad}',1,'2026-01-01T00:00:00Z',NULL,'',4)`,
    `INSERT OR REPLACE INTO integrations_googlecalendarconnection (id,calendar_id,refresh_token_encrypted,is_active,created_at,last_synced_at,last_sync_error,user_id) VALUES (11,'cal-11','${encApi}',1,'2026-01-01T00:00:00Z',NULL,'',5)`,
    `INSERT OR REPLACE INTO integrations_googlecalendarconnection (id,calendar_id,refresh_token_encrypted,is_active,created_at,last_synced_at,last_sync_error,user_id) VALUES (12,'cal-12','${fernet("rt-123")}',1,'2026-01-01T00:00:00Z',NULL,'',6)`,
    "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (201,'Carol task','','todo',0,'2026-07-10','[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,4,0,NULL,'completion','', '09:00:00',30,24,NULL,NULL,NULL,'c1',NULL,'{}','{}')",
    "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (202,'Dave task','','todo',0,'2026-07-10','[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,5,0,NULL,'completion','', '09:00:00',30,25,NULL,NULL,NULL,'d1',NULL,'{}','{}')",
    "INSERT OR REPLACE INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (203,'Erin task','','todo',0,'2026-07-10','[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,6,0,NULL,'completion','', '09:00:00',30,26,NULL,NULL,NULL,'e1',NULL,'{}','{}')",
  ]);
  state.eventApiFail = true;
  r = await sched({ action: "google", nowMs: NOW * 1000 + 600000 });
  ok(r.status === 200 && r.json.jobs[0].ok === true && r.json.jobs[0].detail.connections === 4 && r.json.jobs[0].detail.failed === 1 && r.json.jobs[0].detail.revoked === 1 && r.json.jobs[0].detail.synced === 2, "connection failures isolated and job completes", r.text);
  state.eventApiFail = false;
  const cc = await dump("integrations_googlecalendarconnection");
  const byId = (id) => cc.find((x) => x[0] === id);
  ok(byId(10)[3] === 0 && byId(10)[6].includes("Google rejected the refresh token"), "auth failure marks connection revoked", byId(10));
  ok(byId(11)[3] === 1 && byId(11)[6].includes("500"), "API failure records last_sync_error and stays active", byId(11));
  ok(byId(12)[6] === "" && byId(12)[5] !== null, "healthy connection still synced", byId(12));

  // ---- disconnect: only from a page of vTodo, best-effort remote delete/revoke, local cleanup ----
  r = await ctx.call("GET", "settings/calendar/", undefined, cookie1);
  const cookies = r.headers.getSetCookie?.() ?? [r.headers.get("set-cookie") ?? ""];
  const discCookie = COOKIE("sess1");
  r = await ctx.call("POST", "integrations/google-calendar/disconnect/", undefined, { cookie: discCookie });
  ok(r.status === 403, "disconnect rejects a request that no page of vTodo sent");
  r = await ctx.call("POST", "integrations/google-calendar/disconnect/", undefined, {});
  ok(r.status === 403, "disconnect rejects an anonymous one");
  r = await ctx.call("GET", "integrations/google-calendar/disconnect/", undefined, { cookie: discCookie });
  ok(r.status === 405, "disconnect GET is 405");
  resetCalls();
  r = await ctx.call("POST", "integrations/google-calendar/disconnect/", undefined, { cookie: discCookie, origin: "https://todo.crowder.cloud" });
  ok(r.status === 302 && r.headers.get("location") === "/settings/calendar/", "disconnect redirects settings", `${r.status} ${r.headers.get("location")}`);
  ok(callsTo("/api/calendars/cal-abc").some((c) => c.method === "DELETE"), "disconnect deletes remote calendar", state.calls.map((c) => c.method + " " + c.url));
  ok(callsTo("/oauth/revoke").some((c) => c.method === "POST" && c.body.includes("rt-123")), "disconnect revokes refresh token", state.calls.map((c) => c.method + " " + c.url));
  conns = await dump("integrations_googlecalendarconnection");
  ok(!conns.some((c) => c[7] === 1), "personal connection row deleted");
  links = await dump("integrations_externallink");
  ok(!links.some((l) => l[6] === 100 || l[6] === 101 || l[6] === 102), "personal external links deleted on disconnect");
  r = await ctx.call("GET", "settings/calendar/", undefined, cookie1);
  ok(r.text.includes("Not connected") && r.text.includes("Disconnected Google Calendar."), "disconnect message shown once", r.text.slice(0, 400));
  r = await ctx.call("GET", "settings/calendar/", undefined, cookie1);
  ok(!r.text.includes("Disconnected Google Calendar."), "message consumed once");

  // ---- outbox: bounded batch, failure isolation, exact remaining count ----
  const outboxRows = [];
  for (let i = 0; i < 30; i++) {
    outboxRows.push(`INSERT INTO attachments_pendingdeletion (kind,target,attempts,last_error,created_at) VALUES ('file','f${i}',0,'','2026-01-01T00:00:00Z')`);
  }
  await sqlStatements(outboxRows);
  state.uploadFail.add("f0");
  state.heartbeats.length = 0;
  let sr = await sched({ action: "outbox", nowMs: NOW * 1000 + 1000 });
  ok(sr.status === 200 && sr.json.jobs[0].detail.processed === 24 && sr.json.jobs[0].detail.failed === 1 && sr.json.jobs[0].detail.remaining === 6, "outbox first bounded batch processes 25 rows with one failure", sr.text);
  let pending = await dump("attachments_pendingdeletion");
  ok(pending.length === 6 && pending.find((x) => x[2] === "f0")[3] === 1 && String(pending.find((x) => x[2] === "f0")[4]).includes("500"), "failed outbox row keeps attempts/error and later rows still ran", pending);
  ok(state.heartbeats.length === 1, "successful outbox tick sends heartbeat");
  sr = await sched({ action: "outbox", nowMs: NOW * 1000 + 2000 });
  ok(sr.status === 200 && sr.json.jobs[0].detail.processed === 5 && sr.json.jobs[0].detail.failed === 1 && sr.json.jobs[0].detail.remaining === 1, "second outbox batch processes next rows and retries failed", sr.text);
  state.uploadFail.delete("f0");
  sr = await sched({ action: "outbox", nowMs: NOW * 1000 + 3000 });
  ok(sr.status === 200 && sr.json.jobs[0].detail.processed === 1 && sr.json.jobs[0].detail.remaining === 0, "recovered outbox row finishes", sr.text);
  // injected outbox job failure leaves rows untouched and does not send heartbeat
  await sqlStatements(["INSERT INTO attachments_pendingdeletion (kind,target,attempts,last_error,created_at) VALUES ('file','f90',0,'','2026-01-01T00:00:00Z')"]);
  let stBefore = await (async () => { const x = await ctx.call("GET", "api/_test/jobs_state/", undefined, { "x-vtodo-now": String(NOW) }); return x.json; })();
  const outboxPrevSuccess = stBefore.jobs.find((j) => j.job === "outbox").last_success_at;
  const hbBeforeFail = state.heartbeats.length;
  sr = await sched({ action: "outbox", nowMs: NOW * 1000 + 10000, fail_jobs: "outbox" });
  ok(sr.status === 500 && sr.json.failed[0] === "outbox" && sr.json.heartbeat === false, "injected outbox job failure returns 500", sr.text);
  let stAfter = (await ctx.call("GET", "api/_test/jobs_state/", undefined, { "x-vtodo-now": String(NOW) })).json;
  let outboxJob = stAfter.jobs.find((j) => j.job === "outbox");
  ok(outboxJob.consecutive_failures === 1 && outboxJob.last_success_at === outboxPrevSuccess && outboxJob.next_run_ms === NOW * 1000 + 10000 + 60000, "outbox job failure backs off and keeps last success", outboxJob);
  ok(state.heartbeats.length === hbBeforeFail, "failed job sends no heartbeat");
  pending = await dump("attachments_pendingdeletion");
  ok(pending.some((x) => x[2] === "f90" && x[3] === 0), "injected job failure does not consume outbox rows");
  sr = await sched({ action: "outbox", nowMs: outboxJob.next_run_ms });
  ok(sr.status === 200 && sr.json.heartbeat === true && state.heartbeats.length === hbBeforeFail + 1, "outbox recovery succeeds, sends one heartbeat", sr.text);
  stAfter = (await ctx.call("GET", "api/_test/jobs_state/", undefined, { "x-vtodo-now": String(NOW) })).json;
  outboxJob = stAfter.jobs.find((j) => j.job === "outbox");
  ok(outboxJob.consecutive_failures === 0 && outboxJob.last_success_at > outboxPrevSuccess && Date.parse(outboxJob.last_attempt_at) + 600000 === outboxJob.next_run_ms, "outbox job resets failures after success", outboxJob);

  // ---- purge job: expired device grants/receipts only, backoff on failure ----
  await sqlStatements([
    "INSERT OR REPLACE INTO oauth2_provider_devicegrant (id,device_code,user_code,interval,expires,status,client_id,last_checked,user_id,scope) VALUES (501,'dc-old','UC-OLD',5,'2020-01-01T00:00:00Z','expired','c','2020-01-01T00:00:00Z',1,'tasks')",
    "INSERT OR REPLACE INTO oauth2_provider_devicegrant (id,device_code,user_code,interval,expires,status,client_id,last_checked,user_id,scope) VALUES (502,'dc-live','UC-LIVE',5,'2030-01-01T00:00:00Z','pending','c','2026-01-01T00:00:00Z',1,'tasks')",
    "INSERT OR REPLACE INTO request_receipts (id,answer,created_at) VALUES ('old-receipt','x','2026-01-01T00:00:00Z')",
  ]);
  let pr = await sched({ action: "purge", nowMs: NOW * 1000 + 1000 });
  ok(pr.status === 200 && pr.json.jobs[0].detail.deleted_device_grants >= 1 && pr.json.jobs[0].detail.deleted_receipts >= 1, "purge deletes expired device grant/receipts", pr.text);
  const grants = await dump("oauth2_provider_devicegrant");
  ok(!grants.some((g) => g[0] === 501) && grants.some((g) => g[0] === 502), "purge keeps live device grant");
  const stP = (await ctx.call("GET", "api/_test/jobs_state/", undefined, { "x-vtodo-now": String(NOW) })).json;
  let purgeJob = stP.jobs.find((j) => j.job === "purge");
  const purgeSuccess = purgeJob.last_success_at;
  const hbP = state.heartbeats.length;
  pr = await sched({ action: "purge", nowMs: NOW * 1000 + 2000, fail_jobs: "purge" });
  ok(pr.status === 500 && pr.json.failed[0] === "purge", "injected purge failure");
  let pst = (await ctx.call("GET", "api/_test/jobs_state/", undefined, { "x-vtodo-now": String(NOW) })).json;
  purgeJob = pst.jobs.find((j) => j.job === "purge");
  ok(purgeJob.consecutive_failures === 1 && purgeJob.last_success_at === purgeSuccess && purgeJob.next_run_ms === NOW * 1000 + 2000 + 60000, "purge failure backoff 60s, last success unchanged", purgeJob);
  ok(state.heartbeats.length === hbP, "failed purge sends no heartbeat");
  const fail1 = purgeJob.next_run_ms;
  pr = await sched({ action: "purge", nowMs: fail1, fail_jobs: "purge" });
  pst = (await ctx.call("GET", "api/_test/jobs_state/", undefined, { "x-vtodo-now": String(NOW) })).json;
  purgeJob = pst.jobs.find((j) => j.job === "purge");
  ok(purgeJob.consecutive_failures === 2 && purgeJob.next_run_ms === fail1 + 120000, "purge growing retry pause", purgeJob);
  pr = await sched({ action: "purge", nowMs: purgeJob.next_run_ms });
  pst = (await ctx.call("GET", "api/_test/jobs_state/", undefined, { "x-vtodo-now": String(NOW) })).json;
  purgeJob = pst.jobs.find((j) => j.job === "purge");
  ok(pr.status === 200 && purgeJob.consecutive_failures === 0 && purgeJob.last_success_at > purgeSuccess && Date.parse(purgeJob.last_attempt_at) + 3600000 === purgeJob.next_run_ms, "purge recovers after success", purgeJob);
  ok(state.heartbeats.length === hbP + 1, "successful purge heartbeat only after success");

  // ---- overlapping cron/alarm claims: lease outlasts a slow sync, claim moves next_run ----
  state.delayMs = 350;
  state.calls.length = 0;
  const ovMs = NOW * 1000 + 700000;
  const firstRun = sched({ action: "google", nowMs: ovMs });
  await sleep(80);
  const mid = (await ctx.call("GET", "api/_test/jobs_state/", undefined, { "x-vtodo-now": String(NOW) })).json;
  const midJob = mid.jobs.find((j) => j.job === "google");
  ok(midJob.next_run_ms === ovMs + 600000, "claim advances next_run_ms before finish", midJob);
  const second = await sched({ action: "google", nowMs: ovMs + 61000 });
  ok(second.status === 200 && (second.json.jobs?.[0]?.skipped === true || second.json.jobs?.[0]?.busy === true), "claim lease still held 61s later", second.text);
  const first = await firstRun;
  state.delayMs = 0;
  ok(first.status === 200 && !first.json.jobs?.[0]?.skipped && first.json.jobs?.[0]?.detail?.connections === 2 && first.json.jobs[0].detail.synced === 2, "first run wins and syncs both connections that are left", first.text);
  ok(callsTo("/oauth/token").length >= 1 && callsTo("/oauth/token").length <= 2, "overlap did not double-run Google calls", state.calls.map((c) => c.method + " " + c.url));

  // ---- SSE: auth, rights, reconnect replay, eviction-safe heartbeat ----
  r = await ctx.call("GET", "api/v1/events/", undefined, {});
  ok(r.status === 401, "SSE requires auth", `${r.status} ${r.text}`);
  const dec = () => new TextDecoder();
  const openSse = async (sid, extra = {}) => {
    const res = await ctx.mf.dispatchFetch("http://localhost/api/v1/events/?heartbeat_ms=100", {
      headers: { cookie: COOKIE(sid), "x-vtodo-now": String(NOW), ...extra },
    });
    ok(res.status === 200 && (res.headers.get("content-type") || "").includes("text/event-stream"), "SSE opens", `${res.status} ${res.headers.get("content-type")}`);
    const reader = res.body.getReader();
    const decoder = dec();
    let buf = "";
    const readMore = async (timeoutMs) => {
      const got = await Promise.race([
        reader.read(),
        sleep(timeoutMs).then(() => ({ timeout: true })),
      ]);
      if (got.timeout) return null;
      if (got.done) return "";
      const text = decoder.decode(got.value, { stream: true });
      buf += text;
      return text;
    };
    const waitEvent = async (timeoutMs = 2000, eventName = "change") => {
      const end = Date.now() + timeoutMs;
      while (Date.now() < end) {
        const re = new RegExp(`event: ${eventName}\\ndata: (\\{.*\\})\\n(?:id: \\d+\\n)?\\n`);
        const m = re.exec(buf);
        if (m) return JSON.parse(m[1]);
        await readMore(Math.max(1, end - Date.now()));
      }
      return null;
    };
    const first = await readMore(1000);
    ok(typeof first === "string" && first.includes("retry:"), "SSE sends retry preamble", first);
    return { res, reader, readMore, waitEvent, cancel: () => reader.cancel().catch(() => {}), get buf() { return buf; } };
  };

  const sse2 = await openSse("sess2");
  await ctx.mf.unsafeEvictDurableObject("vtodo-blood", "Data", { name: "vTodo" });
  let beat = "";
  const beatEnd = Date.now() + 1500;
  while (Date.now() < beatEnd && !beat.includes(": still here")) {
    const t = await sse2.readMore(Math.max(1, beatEnd - Date.now()));
    if (t) beat += t;
  }
  ok(beat.includes(": still here"), "heartbeat arrives while stream open", beat);
  let stayedAsleep = false;
  try { await ctx.mf.unsafeEvictDurableObject("vtodo-blood", "Data", { name: "vTodo" }); }
  catch (e) { stayedAsleep = /not currently running/.test(String(e?.message ?? e)); }
  ok(stayedAsleep, "heartbeats do not wake an evicted object");
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Shared live" }, { authorization: "Token tok1", "x-workspace-id": "15", "x-vtodo-now": String(NOW) });
  ok(r.status === 201, "create shared task for SSE", r.text.slice(0, 200));
  const sharedTaskId = r.json.id;
  const ev = await sse2.waitEvent(2500, "change");
  ok(ev && ev.workspace_id === 15 && ev.kind === "task" && ev.action === "created" && ev.id === sharedTaskId && ev.seq > 0, "SSE delivers user's workspace event after eviction", ev);
  await sse2.cancel();
  // reconnect with Last-Event-ID replays the missed event
  const sse2b = await openSse("sess2", { "last-event-id": String(ev.seq - 1) });
  const replayEv = await sse2b.waitEvent(2500, "change");
  ok(replayEv && replayEv.seq === ev.seq && replayEv.workspace_id === 15, "SSE reconnect replays from Last-Event-ID", replayEv);
  // user2 is not in personal workspace 14; another personal event must not reach them
  await ctx.call("POST", "api/v1/tasks/", { title: "Personal live" }, { authorization: "Token tok1", "x-workspace-id": "14", "x-vtodo-now": String(NOW) });
  await sse2b.readMore(350);
  ok(!/"workspace_id":14/.test(sse2b.buf), "user outside personal workspace gets no live event", sse2b.buf);
  await sse2b.cancel();
  // a reconnect's replay goes to the stream that reconnected, not to the person's other streams
  const drain = async (stream, ms) => { const end = Date.now() + ms; while (Date.now() < end) await stream.readMore(400); };
  const changes = (stream) => (stream.buf.match(/event: change/g) || []).length;
  const steady = await openSse("sess2");
  await drain(steady, 600);
  const seen = changes(steady);
  const again = await openSse("sess2", { "last-event-id": "0" });
  await drain(again, 600);
  await drain(steady, 600);
  ok(seen > 0 && changes(again) > 0 && changes(steady) === seen, "replay reaches only the stream that reconnected", { seen, steady: changes(steady), again: changes(again) });
  await again.cancel();
  await steady.cancel();
  // outsider user3 gets neither live shared events nor replay
  const sse3 = await openSse("sess3");
  await ctx.call("POST", "api/v1/tasks/", { title: "Shared live 2" }, { authorization: "Token tok1", "x-workspace-id": "15", "x-vtodo-now": String(NOW) });
  await sse3.readMore(350);
  ok(!/"workspace_id":15/.test(sse3.buf), "user without workspace rights gets no live event", sse3.buf);
  await sse3.cancel();
  const sse3b = await openSse("sess3", { "last-event-id": "0" });
  await sse3b.readMore(350);
  ok(!/"workspace_id":(14|15)/.test(sse3b.buf), "user without rights gets no replay", sse3b.buf);
  await sse3b.cancel();

  // ---- live events for moves, reorder, dependencies, claims, attachments and imports ----
  const liveSeq = async () => (await ctx.call("GET", "api/_test/jobs_state/", undefined, { "x-vtodo-now": String(NOW) })).json.seq;
  const streamEvents = (stream) => [...stream.buf.matchAll(/event: change\ndata: (\{.*\})\n(?:id: \d+\n)?\n/g)].map((m) => JSON.parse(m[1]));
  const waitEvents = async (stream, after, pred, count, timeout = 3000) => {
    const end = Date.now() + timeout;
    for (;;) {
      const got = streamEvents(stream).filter((e) => e.seq > after && pred(e));
      if (got.length >= count) return got;
      if (Date.now() >= end) return got;
      await stream.readMore(Math.max(1, end - Date.now()));
    }
  };
  const liveBase = await liveSeq();
  const s1Live = await openSse("sess1", { "last-event-id": String(liveBase) });
  const s2Live = await openSse("sess2", { "last-event-id": String(liveBase) });
  const auth15 = { authorization: "Token tok1", "x-workspace-id": "15", "x-vtodo-now": String(NOW) };
  const atNow = "2027-01-15T08:00:00Z";
  let before = await liveSeq();
  r = await ctx.call("POST", "api/v1/tasks/reorder/", { order: [106, 105, 103] }, auth15);
  ok(r.status === 204, "reorder for live event", r.text);
  let live = await waitEvents(s2Live, before, (e) => e.kind === "task" && e.action === "reordered" && e.workspace_id === 15, 1);
  ok(live.length === 1 && live[0].id === 0 && live[0].at === atNow, "reorder emits reordered live event", live);

  before = await liveSeq();
  r = await ctx.call("POST", "api/v1/tasks/103/blocked-by/", { task: 105 }, auth15);
  ok(r.status === 201, "dependency add for live event", r.text);
  live = await waitEvents(s2Live, before, (e) => e.kind === "task" && e.action === "linked" && e.workspace_id === 15, 2);
  ok(live.length === 2 && live.map((e) => e.id).sort((a, b) => a - b).join(",") === "103,105" && live.every((e) => e.at === atNow), "dependency add emits linked events for both tasks", live);

  before = await liveSeq();
  r = await ctx.call("DELETE", "api/v1/tasks/103/blocked-by/105/", undefined, auth15);
  ok(r.status === 200, "dependency remove for live event", r.text);
  live = await waitEvents(s2Live, before, (e) => e.kind === "task" && e.action === "unlinked" && e.workspace_id === 15, 2);
  ok(live.length === 2 && live.map((e) => e.id).sort((a, b) => a - b).join(",") === "103,105", "dependency remove emits unlinked events for both tasks", live);

  // The second task's history line fails, after the link and the first line were written: none of it is kept.
  const linksKept = async () => (await dump("tasks_taskdependency")).length;
  const linesKept = async () => (await dump("tasks_taskactivity")).length;
  const kept = [await linksKept(), await linesKept()];
  await sqlStatements(["CREATE TRIGGER half_a_link BEFORE INSERT ON tasks_taskactivity WHEN NEW.field = 'blocks' BEGIN SELECT RAISE(ABORT, 'half a link'); END"]);
  r = await ctx.call("POST", "api/v1/tasks/103/blocked-by/", { task: 105 }, auth15);
  ok(r.status === 500, "a link that fails halfway is an error", r.text);
  ok(JSON.stringify([await linksKept(), await linesKept()]) === JSON.stringify(kept), "nothing is kept of a link that failed halfway");
  await sqlStatements(["DROP TRIGGER half_a_link"]);

  before = await liveSeq();
  r = await ctx.call("POST", "api/v1/tasks/103/claim/", { lease_seconds: 600 }, auth15);
  ok(r.status === 200 && r.json?.claimed_by === 1, "claim for live event", r.text);
  live = await waitEvents(s2Live, before, (e) => e.kind === "task" && e.action === "updated" && e.id === 103 && e.workspace_id === 15, 1);
  ok(live.length === 1 && live[0].at === atNow, "claim emits updated live event", live);

  before = await liveSeq();
  r = await ctx.call("POST", "api/v1/tasks/103/release/", {}, auth15);
  ok(r.status === 200 && r.json?.claimed_by === null, "release for live event", r.text);
  live = await waitEvents(s2Live, before, (e) => e.kind === "task" && e.action === "updated" && e.id === 103 && e.workspace_id === 15, 1);
  ok(live.length === 1 && live[0].at === atNow, "release emits updated live event", live);

  before = await liveSeq();
  r = await ctx.call("POST", "api/v1/tasks/move-workspace/", { ids: [106], workspace: 14 }, auth15);
  ok(r.status === 200 && r.json?.workspace === 14, "move for live event", r.text);
  live = await waitEvents(s1Live, before, (e) => e.kind === "task" && e.action === "moved" && e.id === 106 && e.workspace_id === 14, 1);
  ok(live.length === 1 && live[0].at === atNow, "move emits moved live event to target workspace", live);

  before = await liveSeq();
  r = await ctx.call("POST", "api/v1/tasks/103/attachments/start/", { filename: "live.txt", content_type: "text/plain", size: 5 }, auth15);
  ok(r.status === 201 && r.json?.file_id, "attachment start for live event", r.text);
  const liveFileId = r.json.file_id;
  r = await ctx.call("POST", "api/v1/tasks/103/attachments/finish/", { file_id: liveFileId }, auth15);
  ok(r.status === 201 && r.json?.id, "attachment finish for live event", r.text);
  const liveAttId = r.json.id;
  live = await waitEvents(s2Live, before, (e) => e.kind === "attachment" && e.action === "created" && e.id === liveAttId && e.workspace_id === 15, 1);
  ok(live.length === 1 && live[0].at === atNow, "attachment finish emits created live event", live);

  before = await liveSeq();
  r = await ctx.call("DELETE", `api/v1/attachments/${liveAttId}/`, undefined, auth15);
  ok(r.status === 204, "attachment delete for live event", r.text);
  live = await waitEvents(s2Live, before, (e) => e.kind === "attachment" && e.action === "deleted" && e.id === liveAttId && e.workspace_id === 15, 1);
  ok(live.length === 1 && live[0].at === atNow, "attachment delete emits deleted live event", live);

  const ics1 = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//x//EN\r\nBEGIN:VTODO\r\nUID:live-import-1\r\nSUMMARY:Imported one\r\nEND:VTODO\r\nEND:VCALENDAR\r\n";
  before = await liveSeq();
  r = await ctx.call("POST", "api/v1/tasks/import/", { ics: ics1 }, auth15);
  ok(r.status === 200 && r.json?.created === 1, "import create for live event", r.text);
  live = await waitEvents(s2Live, before, (e) => e.kind === "task" && e.action === "created" && e.workspace_id === 15 && e.id > 106, 1);
  ok(live.length === 1 && live[0].at === atNow, "import create emits created live event", live);
  const importedId = live[0]?.id;
  before = await liveSeq();
  r = await ctx.call("POST", "api/v1/tasks/import/", { ics: ics1.replace("Imported one", "Imported two") }, auth15);
  ok(r.status === 200 && r.json?.updated === 1, "import update for live event", r.text);
  live = await waitEvents(s2Live, before, (e) => e.kind === "task" && e.action === "updated" && e.id === importedId && e.workspace_id === 15, 1);
  ok(live.length === 1 && live[0].at === atNow, "import update emits updated live event", live);
  await s1Live.cancel();
  await s2Live.cancel();

  // ---- API and MCP write receipts; Idempotency-Key dedupes only when sent ----
  const taskCount = async () => (await dump("tasks_task")).length;
  const createBody = { title: "Receipt task" };
  const idemHeaders = (key) => ({ ...auth15, "idempotency-key": key });
  let n0 = await taskCount();
  r = await ctx.call("POST", "api/_test/drop-after-commit", { action: "arm", op: "task_create", count: 1 }, { "x-vtodo-now": String(NOW) });
  ok(r.status === 200 && r.json?.ok === true, "arm drop after commit", r.text);
  r = await ctx.call("POST", "api/v1/tasks/", createBody, idemHeaders("api-key-1"));
  ok(r.status === 201 && r.json?.id > 0, "API create with key survives lost response after commit", r.text);
  const idemId = r.json?.id;
  ok((await taskCount()) === n0 + 1, "lost response applied once", await taskCount());
  r = await ctx.call("POST", "api/v1/tasks/", createBody, idemHeaders("api-key-1"));
  ok(r.status === 201 && r.json?.id === idemId, "same Idempotency-Key returns first answer", r.text);
  ok((await taskCount()) === n0 + 1, "same Idempotency-Key creates no duplicate", await taskCount());
  r = await ctx.call("POST", "api/v1/tasks/", createBody, auth15);
  const plainId = r.json?.id;
  ok(r.status === 201 && plainId > 0 && (await taskCount()) === n0 + 2, "no key creates normally", r.text);
  r = await ctx.call("POST", "api/v1/tasks/", createBody, auth15);
  ok(r.status === 201 && r.json?.id !== plainId && (await taskCount()) === n0 + 3, "two deliberate equal tasks without key are kept", r.text);
  r = await ctx.call("POST", "api/v1/tasks/", createBody, idemHeaders("api-key-2"));
  ok(r.status === 201 && r.json?.id !== idemId, "different key creates a new task", r.text);
  ok((await taskCount()) === n0 + 4, "different key counts once", await taskCount());

  await sqlStatements([
    "INSERT OR REPLACE INTO oauth2_provider_application (id,redirect_uris,client_type,authorization_grant_type,client_secret,name,user_id,skip_authorization,created,updated,algorithm,post_logout_redirect_uris,hash_client_secret,allowed_origins,registration_source,cimd_expires_at,client_id) VALUES (1,'https://client.example/cb','confidential','authorization-code','secret','T7 Test',NULL,0,'2026-01-01T00:00:00Z','2026-01-01T00:00:00Z','RS256','',1,'','manual',NULL,'t7-app')",
    "INSERT OR REPLACE INTO oauth2_provider_accesstoken (id,token,expires,scope,application_id,user_id,created,updated,source_refresh_token_id,id_token_id,token_checksum,resource) VALUES (701,'oauth-repeat','2030-01-01T00:00:00Z','tasks',1,1,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z',NULL,NULL,'t7-checksum','[\"https://todo.crowder.cloud/mcp\"]')",
  ]);
  const mcpHeaders = (key) => ({
    accept: "application/json, text/event-stream", "content-type": "application/json",
    authorization: "Bearer oauth-repeat", "x-vtodo-now": String(NOW), "idempotency-key": key,
  });
  const mcpCall = () => JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "create_task", arguments: { title: "MCP receipt task" } } });
  n0 = await taskCount();
  r = await ctx.call("POST", "api/_test/drop-after-commit", { action: "arm", op: "task_create", count: 1 }, { "x-vtodo-now": String(NOW) });
  ok(r.status === 200 && r.json?.ok === true, "arm MCP drop after commit", r.text);
  r = await ctx.call("POST", "mcp", JSON.parse(mcpCall()), mcpHeaders("mcp-key-1"));
  ok(r.status === 200 && r.text.includes("MCP receipt task"), "MCP create with key survives lost response after commit", r.text);
  const mcpAnswer = r.text;
  ok((await taskCount()) === n0 + 1, "MCP lost response applied once", await taskCount());
  r = await ctx.call("POST", "mcp", JSON.parse(mcpCall()), mcpHeaders("mcp-key-1"));
  ok(r.status === 200 && r.text === mcpAnswer && (await taskCount()) === n0 + 1, "same MCP key returns first answer without duplicate", r.text);
  r = await ctx.call("POST", "mcp", JSON.parse(mcpCall()), { accept: "application/json, text/event-stream", "content-type": "application/json", authorization: "Bearer oauth-repeat", "x-vtodo-now": String(NOW) });
  ok(r.status === 200 && (await taskCount()) === n0 + 2, "MCP create without key creates normally", r.text);
  r = await ctx.call("POST", "api/_test/drop-after-commit", { action: "clear" }, { "x-vtodo-now": String(NOW) });
  ok(r.status === 200, "clear drop after commit", r.text);

  // ---- a client key counts with sender, operation, path and body hash; rights rechecked ----
  await sqlStatements([
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (8,'!',NULL,0,'drawer','Drawer','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO authtoken_token (key,created,user_id) VALUES ('tok8','2026-01-01T00:00:00Z',8)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (701,'member','2026-01-01T00:00:00Z',8,15)",
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (9,'!',NULL,0,'helper','Helper','',1,0,'2026-01-01T00:00:00Z','UTC','agent',1)",
  ]);
  const member15 = { authorization: "Token tok2", "x-workspace-id": "15", "x-vtodo-now": String(NOW) };
  let nKey = await taskCount();
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Keyed owner task" }, idemHeaders("same-key-two-users"));
  ok(r.status === 201 && r.json?.id > 0, "first user's keyed task created", r.text);
  const ownerKeyedId = r.json.id;
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Keyed owner task" }, { ...member15, "idempotency-key": "same-key-two-users" });
  ok(r.status === 201 && r.json?.id > 0 && r.json.id !== ownerKeyedId && (await taskCount()) === nKey + 2,
    "another user with the same key gets their own new task", r.text);
  const beforeBodyKey = await taskCount();
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Keyed body one" }, idemHeaders("same-key-other-body"));
  const bodyOneId = r.json?.id;
  ok(r.status === 201 && bodyOneId > 0, "keyed task one created", r.text);
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Keyed body two" }, idemHeaders("same-key-other-body"));
  ok(r.status === 201 && r.json?.id !== bodyOneId && r.json?.title === "Keyed body two" && (await taskCount()) === beforeBodyKey + 2,
    "same user, same key, another body is a new request", r.text);
  const pathA = (await ctx.call("POST", "api/v1/tasks/", { title: "Path task A" }, auth15)).json?.id;
  const pathB = (await ctx.call("POST", "api/v1/tasks/", { title: "Path task B" }, auth15)).json?.id;
  r = await ctx.call("PATCH", `api/v1/tasks/${pathA}/`, { title: "Path changed" }, { ...auth15, "idempotency-key": "same-key-two-paths" });
  ok(r.status === 200 && r.json?.id === pathA, "first keyed path update works", r.text);
  r = await ctx.call("PATCH", `api/v1/tasks/${pathB}/`, { title: "Path changed" }, { ...auth15, "idempotency-key": "same-key-two-paths" });
  ok(r.status === 200 && r.json?.id === pathB && r.json?.title === "Path changed", "same key and body on another path is a new request", r.text);

  const drawerHeaders = { authorization: "Token tok8", "x-workspace-id": "15", "x-vtodo-now": String(NOW), "idempotency-key": "withdrawn-rights-key" };
  const beforeWithdraw = await taskCount();
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Before withdrawal" }, drawerHeaders);
  ok(r.status === 201 && r.json?.id > 0, "task before rights withdrawal", r.text);
  await sqlStatements(["DELETE FROM workspaces_membership WHERE id = 701"]);
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Before withdrawal" }, drawerHeaders);
  ok(r.status === 404 && (await taskCount()) === beforeWithdraw + 1, "rights withdrawn between: normal refusal, no stored answer", r.text);

  await sqlStatements([
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (98,'Drawer','personal','2026-01-01T00:00:00Z',8)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (702,'owner','2026-01-01T00:00:00Z',8,98)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (98,'To Do','todo',0,'',0,98,8)",
  ]);
  const drawerPersonal = { authorization: "Token tok8", "x-vtodo-now": String(NOW), "idempotency-key": "personal-withdrawn-key" };
  const beforePersonal = await taskCount();
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Personal before withdrawal" }, drawerPersonal);
  ok(r.status === 201 && r.json?.id > 0, "task in personal workspace before withdrawal", r.text);
  await sqlStatements(["DELETE FROM workspaces_membership WHERE id = 702"]);
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Personal before withdrawal" }, drawerPersonal);
  ok(r.status === 404 && (await taskCount()) === beforePersonal + 1, "personal workspace rights withdrawn: normal refusal, no stored answer", r.text);

  const beforeActAs = await taskCount();
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Act as helper" }, { ...auth15, "x-vtodo-act-as": "9", "idempotency-key": "act-as-rights-key" });
  ok(r.status === 201 && r.json?.id > 0, "task while acting as agent", r.text);
  await sqlStatements(["DELETE FROM workspaces_membership WHERE id = 2"]);
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Act as helper" }, { ...auth15, "x-vtodo-act-as": "9", "idempotency-key": "act-as-rights-key" });
  await sqlStatements(["INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (2,'owner','2026-01-01T00:00:00Z',1,15)"]);
  ok(r.status === 404 && (await taskCount()) === beforeActAs + 1, "act-as rights withdrawn: normal refusal, no stored answer", r.text);

  const beforeActAsKey = await taskCount();
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Act key task" }, idemHeaders("same-key-act-as"));
  const plainKeyedId = r.json?.id;
  ok(r.status === 201 && plainKeyedId > 0, "keyed task without act-as", r.text);
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Act key task" }, { ...auth15, "x-vtodo-act-as": "9", "idempotency-key": "same-key-act-as" });
  ok(r.status === 201 && r.json?.id !== plainKeyedId && (await taskCount()) === beforeActAsKey + 2,
    "same key while acting as an agent is a new request", r.text);

  // Two equal inner calls in one MCP request without a key must both run (second refuses as already linked).
  const mcpNoKey = { accept: "application/json, text/event-stream", "content-type": "application/json", authorization: "Bearer oauth-repeat", "x-vtodo-now": String(NOW) };
  r = await ctx.call("POST", "mcp", JSON.parse(JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "update_task", arguments: { id: 103, workspace: 15, add_blocked_by: [105, 105] } } })), mcpNoKey);
  ok(r.status === 200 && r.text.includes("already blocks"), "two equal MCP tool calls in one request both happen without a key", r.text.slice(0, 700));

  // A stored answer is not served while the app is closed.
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Closed retry task" }, idemHeaders("closed-key"));
  ok(r.status === 201 && r.json?.id > 0, "keyed task before closing", r.text);
  r = await ctx.call("POST", "_load/close", {});
  ok(r.status === 200 && r.json?.closed === true, "close before receipt replay", r.text);
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Closed retry task" }, idemHeaders("closed-key"));
  ok(r.status === 503 && /closed/.test(r.text), "closed app refuses receipt replay with 503", `${r.status} ${r.text}`);
  r = await ctx.call("POST", "_load/reopen", {});
  ok(r.status === 200 && r.json?.reopened === true, "reopen after closed receipt check", r.text);

  // ---- import checks write role inside the object operation ----
  await sqlStatements([
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (7,'!',NULL,0,'viewer','Viewer','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (700,'viewer','2026-01-01T00:00:00Z',7,15)",
  ]);
  const beforeImp = (await dump("tasks_task")).length;
  r = await ctx.call("POST", "_test/domain", { op: "import_calendar", args: JSON.stringify({ user_id: 7, workspace_id: 15, now: "2027-01-15T08:00:00Z", source: "api", dry_run: false, items_json: "[]", warnings_json: "[]" }) }, { "x-vtodo-now": String(NOW) });
  ok(r.status === 200 && r.json?.ok === false && r.json?.error === "forbidden", "import refuses viewer inside object op", r.text);
  ok((await dump("tasks_task")).length === beforeImp, "viewer import wrote nothing");
  // no legacy SSE path
  r = await ctx.call("GET", "api/sync/stream/", undefined, {});
  ok(r.status === 404, "no legacy SSE path", `${r.status} ${r.text.slice(0, 120)}`);

  // ---- cron endpoint/protection and test gating ----
  r = await ctx.call("POST", "api/_cron", { action: "purge", nowMs: NOW * 1000 }, {});
  ok(r.status === 404, "cron route hides without key");
  r = await ctx.call("POST", "api/_cron", { action: "purge", nowMs: NOW * 1000 }, { "x-cron-key": "wrong" });
  ok(r.status === 404, "cron route rejects wrong key");
  r = await ctx.call("POST", "api/_cron", { action: "purge", nowMs: NOW * 1000 }, { "x-cron-key": "cron-secret-123" });
  ok(r.status === 200 && r.json.jobs[0].job === "purge", "cron route runs with key", r.text.slice(0, 300));
  r = await ctx.call("POST", "__vtodo/scheduled", { action: "purge", nowMs: NOW * 1000 }, {});
  ok(r.status === 404, "internal scheduled path is not public");

} catch (e) {
  console.error("CHECK ERROR:", e?.message ?? e);
  process.exitCode = 1;
} finally {
  console.log(`${checks} job checks`);
  server.close();
  await ctx.mf.dispose();
}
