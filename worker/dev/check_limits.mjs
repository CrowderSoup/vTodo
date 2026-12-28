// Local vTodo stand-in limits: request body over 30 MB is refused, and object KV values and
// SQLite row/values over 2 MB are refused before reaching storage.
import { start } from "./local.mjs";

let checks = 0, failed = 0;
const ok = (name, cond, more = "") => {
  checks++;
  if (cond) console.log("PASS " + name);
  else { failed++; console.log("FAIL " + name + ": " + String(more).slice(0, 600)); }
};
const LOADER = { "x-loader-token": "test-loader-secret" };

// SQLite value and row limits inside the object.
{
  const ctx = await start({ autoOpen: false, env: { TEST_MODE: "1", SECRET_KEY: "limits-secret-key-0123456789abcdef" } });
  try {
    let r = await ctx.call("POST", "_load/begin", { run: "limits-sql", manifest_hash: "h" }, LOADER);
    ok("load begin starts a run for the SQLite limit checks", r.status === 200 && r.json?.ok === true, r.text);
    const joined = "2026-01-01T00:00:00Z";
    const logs = [];
    const origError = console.error;
    console.error = (...a) => { logs.push(a.join(" ")); origError(...a); };
    try {
      const bigValue = JSON.stringify([[1, "x".repeat(2_000_001), joined]]);
      r = await ctx.call("POST", "_load/step", { run: "limits-sql", table: "waitlist_waitlistentry", cursor: 0, rows: bigValue }, LOADER);
      ok("SQLite bound value over 2,000,000 bytes is refused",
        r.status === 500 && logs.some((l) => l.includes("Durable Object value is 2000001 bytes")), `${r.status} ${r.text.slice(0, 300)} ${logs.slice(-2)}`);
      const bigRow = JSON.stringify([[1, "x".repeat(1_100_000), "y".repeat(1_100_000)]]);
      r = await ctx.call("POST", "_load/step", { run: "limits-sql", table: "waitlist_waitlistentry", cursor: 0, rows: bigRow }, LOADER);
      ok("SQLite bound row over 2,000,000 bytes is refused",
        r.status === 500 && logs.some((l) => l.includes("Durable Object row is 2200000 bytes")), `${r.status} ${r.text.slice(0, 300)} ${logs.slice(-2)}`);
    } finally { console.error = origError; }
    r = await ctx.call("POST", "_load/dump", { table: "waitlist_waitlistentry", after: "", limit: 10 }, LOADER);
    ok("refused SQLite rows were not written", r.status === 200 && r.json?.ok === true && Array.isArray(r.json.rows) && r.json.rows.length === 0, r.text.slice(0, 300));
  } finally { await ctx.mf.dispose(); }
}

// KV value and request body limits at the edge of the Worker.
{
  const ctx = await start({ autoOpen: false, env: { TEST_MODE: "1", SECRET_KEY: "limits-secret-key-0123456789abcdef" } });
  try {
    // 30,000,001 bytes: over the 30 MB request body limit.
    const huge = "x".repeat(30_000_001);
    let r = await ctx.call("POST", "_load/begin", huge, { ...LOADER, "content-type": "application/json" });
    ok("request body over 30 MB is refused with 413",
      r.status === 413 && r.text.includes("request body over 30 MB"), `${r.status} ${r.text.slice(0, 200)}`);
    r = await ctx.call("GET", "/_load/state", undefined, LOADER);
    ok("refused 30 MB request did not start a load", r.status === 200 && r.json?.load_finalized === false, r.text.slice(0, 300));

    // KV value >2 MB through load begin's manifest_hash (no length check in app; stand-in must refuse).
    const logs = [];
    const origError = console.error;
    console.error = (...a) => { logs.push(a.join(" ")); origError(...a); };
    try {
      r = await ctx.call("POST", "_load/begin", { run: "limits-kv", manifest_hash: "x".repeat(2_000_001) }, LOADER);
      ok("object KV value over 2,000,000 bytes is refused",
        r.status === 500 && logs.some((l) => l.includes("Durable Object value is 2000001 bytes")), `${r.status} ${r.text.slice(0, 300)} ${logs.slice(-2)}`);
    } finally { console.error = origError; }
  } finally { await ctx.mf.dispose(); }
}

// KV value at exactly 2,000,000 bytes is accepted by a fresh worker.
{
  const ctx = await start({ autoOpen: false, env: { TEST_MODE: "1", SECRET_KEY: "limits-secret-key-0123456789abcdef" } });
  try {
    const r = await ctx.call("POST", "_load/begin", { run: "limits-kv-ok", manifest_hash: "y".repeat(2_000_000) }, LOADER);
    ok("object KV value of exactly 2,000,000 bytes is accepted", r.status === 200 && r.json?.ok === true, `${r.status} ${r.text.slice(0, 300)}`);
  } finally { await ctx.mf.dispose(); }
}

console.log(`${checks} vTodo limit checks, ${failed} failed`);
if (failed) process.exit(1);
