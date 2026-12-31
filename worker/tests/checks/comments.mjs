// Comment POST bodies: JSON, form and multipart all save the comment and answer 201 with it.
import { gunzipSync } from "node:zlib";
import { start } from "../local.mjs";

let checks = 0;
const ok = (cond, msg, more = "") => {
  checks++;
  if (!cond) { console.error("FAIL", msg, typeof more === "string" ? more : JSON.stringify(more)); throw new Error(msg); }
};

const NOW = 1767225600;
const ctx = await start({ autoOpen: true, env: { TEST_MODE: "1" } });
async function raw(path, opts = {}) {
  const r = await ctx.mf.dispatchFetch("http://localhost/" + path.replace(/^\//, ""), { redirect: "manual", ...opts });
  let bytes = new Uint8Array(await r.arrayBuffer());
  if (bytes.length > 2 && bytes[0] === 0x1f && bytes[1] === 0x8b) bytes = new Uint8Array(gunzipSync(bytes));
  const text = new TextDecoder().decode(bytes);
  let json = null;
  try { json = JSON.parse(text); } catch {}
  return { status: r.status, headers: r.headers, text, json };
}
try {
  const statements = [
    "INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',NULL,0,'alice','Alice','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
    "INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (14,'Personal','personal','2026-01-01T00:00:00Z',1)",
    "INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner','2026-01-01T00:00:00Z',1,14)",
    "INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (1,'To Do','todo',0,'',0,14,1)",
    "INSERT OR REPLACE INTO authtoken_token (key,created,user_id) VALUES ('tok1','2026-01-01T00:00:00Z',1)",
  ];
  let r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: 99801, name: "comments_http_seed", statements }]) }, { "x-vtodo-now": String(NOW) });
  ok(r.status === 200 && r.json?.ok === true, "seed comments data", r.text);
  const auth = { authorization: "Token tok1", "x-vtodo-now": String(NOW) };
  r = await ctx.call("POST", "api/v1/tasks/", { title: "Comment host" }, auth);
  ok(r.status === 201 && r.json?.id > 0, "create task for comments", `${r.status} ${r.text}`);
  const taskId = r.json.id;
  const path = `api/v1/tasks/${taskId}/comments/`;
  const expectCreated = (res, body, label) => {
    ok(res.status === 201, `${label} comment returns 201`, `${res.status} ${res.text}`);
    ok(res.json && res.json.body === body, `${label} comment keeps its body`, res.text);
    ok(res.json.task === taskId && res.json.author === 1, `${label} comment names task and author`, res.json);
    ok(typeof res.json.id === "number" && typeof res.json.created_at === "string" && res.json.created_at.length > 0, `${label} comment has id and time`, res.json);
    ok(Array.isArray(res.json.attachments) && res.json.attachments.length === 0, `${label} comment has empty attachments`, res.json);
  };
  r = await ctx.call("POST", path, { body: "json note" }, auth);
  expectCreated(r, "json note", "JSON");
  const formHeaders = { ...auth, "content-type": "application/x-www-form-urlencoded" };
  r = await raw(path, { method: "POST", headers: formHeaders, body: new URLSearchParams({ body: "form note" }).toString() });
  expectCreated(r, "form note", "form");
  const boundary = "----vtodo-comments-check";
  const multipart = `--${boundary}\r\nContent-Disposition: form-data; name="body"\r\n\r\nmultipart note\r\n--${boundary}--\r\n`;
  r = await raw(path, { method: "POST", headers: { ...auth, "content-type": `multipart/form-data; boundary=${boundary}` }, body: multipart });
  expectCreated(r, "multipart note", "multipart");
  r = await ctx.call("GET", path, undefined, auth);
  ok(r.status === 200 && Array.isArray(r.json) && r.json.length === 3, "list answers all three comments", `${r.status} ${r.text}`);
  ok(r.json.map((c) => c.body).join(",") === "json note,form note,multipart note", "list shows each comment body", r.json);
  console.log(`${checks} comment HTTP checks`);
} catch (e) {
  console.error("COMMENTS CHECK ERROR:", e?.message ?? e);
  process.exitCode = 1;
} finally {
  await ctx.mf.dispose();
}
