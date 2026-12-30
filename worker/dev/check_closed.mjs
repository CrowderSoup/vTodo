// Closed-until-open state over every route from port/PAGES.md and every test/helper
// route registered in app/*.blood. A new route must be added to the route table or
// the source annotations and is then exercised here automatically.
import fs from "node:fs";
import path from "node:path";
import { start } from "./local.mjs";

const root = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const pagesMd = fs.readFileSync(path.resolve(root, "..", "port", "PAGES.md"), "utf8");

function concrete(pattern) {
  let p = pattern.replace(/`/g, "").trim();
  p = p.replace(/<int:[^>]+>/g, "1");
  p = p.replace(/<str:[^>]+>/g, "x");
  p = p.replace(/<slug:[^>]+>/g, "x");
  p = p.replace(/<path(?::[^>]+)?>/g, "x");
  p = p.replace(/<path>/g, "x");
  p = p.replace(/\/accounts\/\^confirm-email\/\(\?P<key>\[-:\\w\]\+\)\/\$\//, "/accounts/confirm-email/abc/");
  p = p.replace(/\/accounts\/\^password\/reset\/key\/\(\?P<uidb36>\[0-9A-Za-z\]\+\)-\(\?P<key>\.\+\)\/\$\//, "/accounts/password/reset/key/a-b/");
  p = p.replace(/\/o\/\^\\\.well-known\/openid-configuration\/\?\$\//, "/o/.well-known/openid-configuration/");
  p = p.replace(/\(\?P<other_pk>\\d\+\)/g, "1");
  p = p.replace(/\(\?P<[^>]+>\[\^\/\.\]\+\)/g, "x");
  p = p.replace(/\(\?P<[^>]+>\[\^\/\]\+\)/g, "x");
  p = p.replace(/\(\\d\+\)/g, "1");
  return p;
}

const routes = new Map();
for (const line of pagesMd.split("\n")) {
  if (!line.startsWith("|")) continue;
  for (const part of line.split("|")) {
    const cell = part.trim();
    if (!cell.startsWith("`/") || !cell.endsWith("`")) continue;
    for (const raw of cell.split("`, `")) {
      const pat = raw.replace(/^`|`$/g, "").replace(/^\//, "");
      if (!pat || pat.startsWith("static/")) continue;
      const p = "/" + concrete(pat);
      routes.set(p, "GET");
    }
  }
}
// Test/helper routes from route annotations (probe routes and catch-alls are omitted).
for (const f of fs.readdirSync(path.join(root, "app")).filter((x) => x.endsWith(".blood"))) {
  const src = fs.readFileSync(path.join(root, "app", f), "utf8");
  for (const m of src.matchAll(/@artery\.(get|post|put|patch|delete)\("(\/[^"]*)"\)/g)) {
    const method = m[1].toUpperCase();
    const p = m[2];
    if (p.includes("*")) continue;
    if (p.startsWith("/_test/") || p.startsWith("/_load/test/") || p.startsWith("/t02/") || p.startsWith("/_load/open") || p.startsWith("/_load/close") || p.startsWith("/_load/reopen") || p.startsWith("/_load/state") || p.startsWith("/_load/admin/")) {
      routes.set(p, method);
    }
  }
  for (const m of src.matchAll(/"(\/__test\/[^"]+)"/g)) routes.set(m[1], "POST");
}
for (const p of ["/", "/up", "/up/", "/mcp", "/mcp/", "/.well-known/oauth-protected-resource/mcp", "/board/", "/list/", "/api/v1/tasks/", "/o/token/", "/o/authorize/", "/integrations/google-calendar/callback/", "/integrations/google-calendar/connect/", "/integrations/google-calendar/disconnect/", "/settings/calendar/", "/api/v1/events/", "/api/_test/scheduled", "/api/_test/t23_state/", "/static/app.css"]) routes.set(p, routes.get(p) ?? (p === "/integrations/google-calendar/disconnect/" || p === "/api/_test/scheduled" ? "POST" : "GET"));

let checks = 0, failed = 0;
const ok = (c, msg) => { checks++; if (!c) { failed++; console.error("FAIL", msg); } };
const ctx = await start({ autoOpen: false, env: { TEST_MODE: "1", SECRET_KEY: "closed-check-secret-key" } });
const H = { "x-loader-token": "test-loader-secret" };
const bodyFor = (p) => {
  if (p.startsWith("/t02/")) return { cases: "[]" };
  if (p === "/_load/test/migration") return { migrations: "[]" };
  if (p === "/_load/test/change") return { id: "7", email: "x@example.com" };
  if (p === "/_load/test/delete") return { id: "7" };
  if (p === "/_load/test/extra") return { email: "x@example.com", joined_at: "2026-01-01T00:00:00.000000Z" };
  if (p === "/_load/test/next") return { email: "x@example.com", joined_at: "2026-01-01T00:00:00.000000Z", request_id: "r" };
  if (p === "/_load/test/receipt") return { id: "r", email: "x@example.com", joined_at: "2026-01-01T00:00:00.000000Z", now: "2026-01-01T00:00:00.000000Z" };
  if (p === "/_load/test/cleanup") return { cutoff: "" };
  if (p === "/_test/domain") return { op: "unknown_op", args: "{}" };
  if (p === "/api/_test/scheduled") return { action: "purge", nowMs: 1800000000000 };
  if (p === "/integrations/google-calendar/disconnect/") return {};
  return {};
};
try {
  // Health stays 200 while closed.
  for (const p of ["/up", "/up/"]) {
    const r = await ctx.call("GET", p.replace(/^\//, ""), undefined, H);
    ok(r.status === 200 && r.text === "OK", `closed health ${p} = ${r.status} ${r.text.slice(0, 80)}`);
  }
  const closedCheck = async (label) => {
    const bigStatic = await ctx.call("GET", "static/landing/blocked.mp4", undefined, H);
    ok(bigStatic.status === 503 && bigStatic.headers.get("retry-after") === "30", `${label} big static: status ${bigStatic.status}`);
    for (const [p, method] of routes) {
      if (p === "/up" || p === "/up/" || p.startsWith("/_load/open") || p.startsWith("/_load/close") || p.startsWith("/_load/reopen") || p.startsWith("/_load/state")) continue;
      const body = method === "GET" ? undefined : bodyFor(p);
      const r = await ctx.call(method, p.replace(/^\//, ""), body, H);
      ok(r.status === 503, `${label} ${method} ${p}: status ${r.status} want 503`);
      ok(r.headers.get("retry-after") === "30", `${label} ${p}: retry-after ${r.headers.get("retry-after")}`);
      if (r.status === 503) {
        let j = null; try { j = JSON.parse(r.text); } catch {}
        ok(j && typeof j.error === "string" && j.error.length > 0, `${label} ${p}: body ${r.text.slice(0, 80)}`);
      }
    }
  };
  ok(routes.size > 150, `route table has routes (${routes.size})`);
  await closedCheck("fresh-closed");
  // Fresh closed refuses close/reopen (not open) but test-open/open works.
  ok((await ctx.call("POST", "_load/close", {}, H)).status === 409, "close before open refused");
  ok((await ctx.call("POST", "_load/reopen", {}, H)).status === 409, "reopen before open refused");
  const open = await ctx.call("POST", "_load/open", { test_open: true }, H);
  ok(open.status === 200 && open.json?.open !== false, `open via test flag: ${open.status} ${open.text}`);
  const st = await ctx.call("GET", "_load/state", undefined, H);
  ok(st.status === 200 && st.json.open === true && st.json.closed === false && st.json.load_finalized === true, `state after open ${st.text}`);
  for (const [p, method] of routes) {
    if (p.startsWith("/_load/open") || p.startsWith("/_load/close") || p.startsWith("/_load/reopen")) continue;
    const body = method === "GET" ? undefined : bodyFor(p);
    const r = await ctx.call(method, p.replace(/^\//, ""), body, H);
    let err = ""; try { err = JSON.parse(r.text).error ?? ""; } catch {}
    ok(!(r.status === 503 && (err === "closed" || err === "loading; try again")), `open ${method} ${p}: still closed gate 503 (${r.text.slice(0, 120)})`);
  }
  const closed = await ctx.call("POST", "_load/close", {}, H);
  ok(closed.status === 200 && closed.json.closed === true, `close ${closed.status} ${closed.text}`);
  await closedCheck("closed");
  // Loader refuses after first opening even while closed.
  const begin = await ctx.call("POST", "_load/begin", { run: "after-close", manifest_hash: "h" }, H);
  ok(begin.json?.ok === false && String(begin.json?.error).includes("already open"), `load refused after open/close: ${begin.text}`);
  const open2 = await ctx.call("POST", "_load/open", {}, H);
  ok(open2.status === 409, `open again refused without force: ${open2.status} ${open2.text}`);
  const reopen = await ctx.call("POST", "_load/reopen", {}, H);
  ok(reopen.status === 200 && reopen.json?.reopened === true, `reopen ${reopen.status} ${reopen.text}`);
  ok((await ctx.call("GET", "up")).status === 200, "health after reopen");
  // Old MCP host health stays 200 while closed; restart fresh closed for that check.
} finally { await ctx.mf.dispose(); }

const ctx2 = await start({ autoOpen: false });
try {
  const r = await ctx2.mf.dispatchFetch("https://mcp.vtodo.crowdersoup.com/up");
  ok(r.status === 200 && (await r.text()) === "OK", `old mcp health closed ${r.status}`);
  const m = await ctx2.mf.dispatchFetch("https://mcp.vtodo.crowdersoup.com/mcp", { method: "POST", headers: { "content-type": "application/json", accept: "application/json" }, body: "{}" });
  ok(m.status === 503 && m.headers.get("retry-after") === "30", `old mcp /mcp closed ${m.status}`);
  const md = await ctx2.mf.dispatchFetch("https://mcp.vtodo.crowdersoup.com/.well-known/oauth-protected-resource/mcp");
  ok(md.status === 503, `old mcp metadata closed ${md.status}`);
  const newBoard = await ctx2.mf.dispatchFetch("https://todo.crowder.cloud/board/");
  ok(newBoard.status === 503 && newBoard.headers.get("retry-after") === "30", `new host page closed ${newBoard.status}`);
  const oldBoard = await ctx2.mf.dispatchFetch("https://vtodo.crowdersoup.com/board/");
  ok(oldBoard.status === 503 && oldBoard.headers.get("retry-after") === "30", `old host page closed not redirected ${oldBoard.status}`);
  const newApi = await ctx2.mf.dispatchFetch("https://todo.crowder.cloud/api/v1/tasks/");
  ok(newApi.status === 503, `new host api closed ${newApi.status}`);
  const newHealth = await ctx2.mf.dispatchFetch("https://todo.crowder.cloud/up/");
  ok(newHealth.status === 200 && (await newHealth.text()) === "OK", `new host health closed ${newHealth.status}`);
} finally { await ctx2.mf.dispose(); }
console.log(`${checks} closed-state route checks, ${failed} failed`);
if (failed) process.exit(1);
