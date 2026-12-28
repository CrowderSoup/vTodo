// Test-only/helper routes answer 404 unless TEST_MODE=1; loader routes need their token.
// Route list is scanned from app/*.blood annotations so a new test route is covered.
import fs from "node:fs";
import path from "node:path";
import { start } from "./local.mjs";

const root = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
let checks = 0, failed = 0;
const ok = (c, msg) => { checks++; if (!c) { failed++; console.error("FAIL", msg); } };

const testRoutes = new Map();
const loaderRoutes = new Map();
for (const f of fs.readdirSync(path.join(root, "app")).filter((x) => x.endsWith(".blood"))) {
  const src = fs.readFileSync(path.join(root, "app", f), "utf8");
  for (const m of src.matchAll(/@artery\.(get|post|put|patch|delete)\("(\/[^"]*)"\)/g)) {
    const method = m[1].toUpperCase();
    const p = m[2];
    if (p.includes("*")) continue;
    if (p.startsWith("/_test/") || p.startsWith("/_load/test/") || p.startsWith("/t02/")) testRoutes.set(p, method);
    else if (p.startsWith("/_load/")) loaderRoutes.set(p, method);
  }
  // Test routes matched by hand inside a handler.
  for (const m of src.matchAll(/"(\/__test\/[^"]+)"/g)) testRoutes.set(m[1], "POST");
}
for (const p of ["/_test/t03/csrf", "/_test/outbox", "/_test/domain", "/_load/test/new-id"]) if (!testRoutes.has(p)) testRoutes.set(p, p.endsWith("/new-id") || p === "/_test/t03/csrf" ? "GET" : "POST");
for (const p of ["/api/_test/scheduled"]) if (!testRoutes.has(p)) testRoutes.set(p, "POST");
for (const p of ["/api/_test/t23_state/"]) if (!testRoutes.has(p)) testRoutes.set(p, "GET");

const bodyFor = (p) => {
  if (p.startsWith("/t02/")) return { cases: "[]" };
  if (p === "/_load/test/migration") return { migrations: "[]" };
  if (p === "/_load/test/fk-off") return {};
  if (p === "/_load/test/change") return { id: "7", email: "x@example.com" };
  if (p === "/_load/test/delete") return { id: "7" };
  if (p === "/_load/test/extra") return { email: "x@example.com", joined_at: "2026-01-01T00:00:00.000000Z" };
  if (p === "/_load/test/next") return { email: "x@example.com", joined_at: "2026-01-01T00:00:00.000000Z", request_id: "r" };
  if (p === "/_load/test/receipt") return { id: "r", email: "x@example.com", joined_at: "2026-01-01T00:00:00.000000Z", now: "2026-01-01T00:00:00.000000Z" };
  if (p === "/_load/test/cleanup") return { cutoff: "" };
  if (p === "/api/_test/scheduled") return { action: "purge", nowMs: 1800000000000 };
  if (p === "/_load/begin") return { run: "token-test", manifest_hash: "h" };
  if (p === "/_load/step") return { run: "token-test", table: "waitlist_waitlistentry", cursor: 0, rows: "[]" };
  if (p === "/_load/finish") return { run: "token-test", expected: "{}", sequences: "{}" };
  if (p === "/_load/verify") return { table: "waitlist_waitlistentry", pk: "id", after: "", max_bytes: 100 };
  if (p === "/_load/dump") return { table: "waitlist_waitlistentry", after: "", limit: 5 };
  if (p === "/_load/restore") return { run: "" };
  if (p === "/_test/domain") return { op: "unknown_op", args: "{}" };
  return {};
};
const req = async (ctx, method, p, token, overrideBody) => {
  const headers = {};
  headers["x-loader-token"] = token ?? "";
  const body = method === "GET" ? undefined : (overrideBody ?? bodyFor(p));
  const actual = p === "/_load/status" ? "/_load/status?run=token-test" : p;
  const r = await ctx.call(method, actual.replace(/^\//, ""), body, headers);
  return r;
};

ok([...testRoutes.keys()].some((p) => p.startsWith("/__test/t19/")), "hand-matched test routes are found");
ok(testRoutes.size >= 20, `found test/helper routes (${testRoutes.size})`);
ok(loaderRoutes.size >= 10, `found loader routes (${loaderRoutes.size})`);

// TEST_MODE off: every test route is 404 (even with the loader token / closed app).
let ctx = await start({ autoOpen: false, env: { TEST_MODE: "0" } });
try {
  for (const [p, method] of testRoutes) {
    const r = await req(ctx, method, p, "test-loader-secret");
    ok(r.status === 404, `TEST_MODE=0 ${method} ${p}: ${r.status} want 404`);
  }
  // loader control route still works with token while TEST_MODE off (app closed: state 200)
  const st = await req(ctx, "GET", "/_load/state", "test-loader-secret");
  ok(st.status === 200 && st.json?.open === false, `loader state with token works when TEST_MODE=0: ${st.status}`);
  // the gate-hold test control is 404 when TEST_MODE=0 too
  const gh0 = await ctx.call("GET", "api/_test/gate-hold", undefined, { "x-loader-token": "test-loader-secret" });
  ok(gh0.status === 404, `TEST_MODE=0 gate-hold GET: ${gh0.status} want 404`);
} finally { await ctx.mf.dispose(); }

// TEST_MODE on, closed: test routes are 503 with Retry-After.
ctx = await start({ autoOpen: false, env: { TEST_MODE: "1" } });
try {
  for (const [p, method] of testRoutes) {
    const r = await req(ctx, method, p, "test-loader-secret");
    ok(r.status === 503, `closed ${method} ${p}: ${r.status} want 503`);
    ok(r.headers.get("retry-after") === "30", `closed ${p}: retry-after ${r.headers.get("retry-after")}`);
  }
  // gate-hold test control works while closed (it is how the held-race test arms/releases)
  const gh = await ctx.call("GET", "api/_test/gate-hold", undefined, { "x-loader-token": "test-loader-secret" });
  ok(gh.status === 200 && gh.json && typeof gh.json.armed === "string", `closed gate-hold GET: ${gh.status} ${gh.text}`);
  const ghBad = await ctx.call("GET", "api/_test/gate-hold", undefined, { "x-loader-token": "wrong" });
  ok(ghBad.status === 403, `closed gate-hold wrong token: ${ghBad.status} want 403`);
  const opened = await req(ctx, "POST", "/_load/open", "test-loader-secret", { test_open: true });
  ok(opened.status === 200, `open test app ${opened.status}`);
  for (const [p, method] of testRoutes) {
    const r = await req(ctx, method, p, "test-loader-secret");
    ok(r.status !== 404, `open ${method} ${p}: still 404 (${r.status})`);
    ok(!(r.status === 503 && (JSON.parse(r.text || "{}").error === "closed" || JSON.parse(r.text || "{}").error === "loading; try again")), `open ${p}: closed gate still active`);
  }
} finally { await ctx.mf.dispose(); }

// Loader token: routes answer 404 with no configured token; else 403 without/wrong token; right token works.
for (const [label, token, expected] of [["unset", "", 404], ["set", "right-token-123", 403]]) {
  ctx = await start({ autoOpen: false, loader: token, omitLoader: token === "" });
  try {
    const tokenRoutes = new Map([...loaderRoutes, ...[...testRoutes].filter(([p]) => p.startsWith("/_load/test/") || p === "/_test/outbox" || p === "/_test/domain")]);
    for (const [p, method] of tokenRoutes) {
      const no = await req(ctx, method, p, "");
      ok(no.status === expected, `${label} no header ${method} ${p}: ${no.status} want ${expected}`);
      const bad = await req(ctx, method, p, "wrong-token-456");
      ok(bad.status === expected, `${label} wrong token ${method} ${p}: ${bad.status} want ${expected}`);
    }
    if (token) {
      for (const [p, method] of tokenRoutes) {
        const good = await req(ctx, method, p, token);
        ok(good.status !== 403 && (good.status !== 404 || p === "/_load/restore"), `right token ${method} ${p}: ${good.status}`);
      }
    }
  } finally { await ctx.mf.dispose(); }
}
console.log(`${checks} route-gating checks, ${failed} failed`);
if (failed) process.exit(1);
