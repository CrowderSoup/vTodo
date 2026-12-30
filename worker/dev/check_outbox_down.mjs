// L2: when vUpload is unreachable, the outbox stops after the first queued file,
// like Django's process_pending_deletions, instead of trying every row while the
// person waits. Later rows keep their zero attempts for the timer's next try.
import http from "node:http";
import { start } from "./local.mjs";

let checks = 0;
const ok = (cond, msg, more = "") => {
  checks++;
  if (!cond) { console.error("FAIL", msg, typeof more === "string" ? more : JSON.stringify(more)); throw new Error(msg); }
};
let requests = 0;
const sockets = new Set();
const server = http.createServer((req, res) => {
  requests++;
  // Hold the request past the vUpload client's 5 s timeout: unreachable/status 0.
});
server.on("connection", (s) => { sockets.add(s); s.on("close", () => sockets.delete(s)); });
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const base = `http://127.0.0.1:${server.address().port}`;
const ctx = await start({
  autoOpen: true,
  env: { TEST_MODE: "1", VUPLOAD_FAKE_URL: base, VUPLOAD_URL: "https://vupload.internal", VUPLOAD_APP_KEY: "vup-test" },
});
try {
  const rows = [];
  for (let i = 0; i < 5; i++) rows.push(`INSERT INTO attachments_pendingdeletion (kind,target,attempts,last_error,created_at) VALUES ('file','f${i}',0,'','2026-01-01T00:00:00Z')`);
  let r = await ctx.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: 99710, name: "outbox_down", statements: rows }]) });
  ok(r.status === 200 && r.json.ok, "seed pending deletions", r.text);
  requests = 0;
  r = await ctx.call("POST", "api/_test/scheduled", { action: "outbox", nowMs: 1800000000000 }, { "x-vtodo-now": "1800000000" });
  const detail = r.json?.jobs?.[0]?.detail;
  const d = await ctx.call("POST", "_load/dump", { table: "attachments_pendingdeletion", after: "", limit: 20 }, { "x-loader-token": "test-loader-secret" });
  ok(r.status === 200 && detail && detail.processed === 0 && detail.failed === 1 && detail.remaining === 5,
    "unreachable vUpload fails one row and leaves four for later", { detail, requests, rows: d.json.rows, text: r.text.slice(0, 400) });
  const byTarget = Object.fromEntries(d.json.rows.map((row) => [row[2], row[3]]));
  ok(byTarget.f0 === 1 && byTarget.f1 === 0 && byTarget.f2 === 0 && byTarget.f3 === 0 && byTarget.f4 === 0,
    "only the first queued file was attempted", { byTarget, rows: d.json.rows });
  ok(requests === 1, `stops at the first file (${requests} request)`, requests);
  console.log(`${checks} outbox-down checks`);
} catch (e) {
  console.error("OUTBOX DOWN ERROR:", e?.message ?? e);
  process.exitCode = 1;
} finally {
  for (const s of sockets) s.destroy();
  server.close();
  await ctx.mf.dispose();
}
