// F: the operator has the nightly export made right after opening (move/export_now.py),
// key protected, POST only, no export data in answers, same timer job/lock, and the
// command waits until published and passes check_export.py.
import fs from "node:fs";
import net from "node:net";
import path from "node:path";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { Miniflare } from "miniflare";
import { manifest } from "./local.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const py = fs.existsSync(path.resolve(root, "..", ".venv", "bin", "python")) ? path.resolve(root, "..", ".venv", "bin", "python") : "python3";
let checks = 0;
const ok = (cond, msg, more = "") => {
  checks++;
  if (!cond) {
    console.error("FAIL", msg, typeof more === "string" ? more : JSON.stringify(more));
    throw new Error(msg + (more ? `: ${typeof more === "string" ? more : JSON.stringify(more)}` : ""));
  }
};
const freePort = () => new Promise((resolve) => {
  const s = net.createServer();
  s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => resolve(p)); });
});
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const work = fs.mkdtempSync(`${process.env.VTODO_TMP || "/tmp/opencode"}/vtodo-export-now-`);
const tokenFile = path.join(work, "token");
fs.writeFileSync(tokenFile, "loadtok\n");

async function start(extra = {}) {
  const port = await freePort();
  const state = fs.mkdtempSync(`${process.env.VTODO_TMP || "/tmp/opencode"}/vtodo-export-now-state-`);
  const env = {
    EXPORTS: { type: "r2", name: "vtodo-test-files", dev: { experimentalS3Credentials: { accessKeyId: "test-access", secretAccessKey: "test-secret" } } },
    TEST_MODE: { type: "text", value: "1" },
    LOADER_TESTING: { type: "text", value: "1" },
    LOADER_TOKEN: { type: "text", value: "loadtok" },
    SECRET_KEY: { type: "text", value: "export-now-secret-key-not-production-0123456789" },
    ...Object.fromEntries(Object.entries(extra).map(([k, v]) => [k, { type: "text", value: v }])),
  };
  const mf = new Miniflare({
    host: "127.0.0.1",
    port,
    resourcePersistencePath: state,
    workers: [{ config: { name: "vtodo-blood", compatibilityDate: "2026-12-22", manifest: manifest(), env, exports: { Data: { type: "durable-object", storage: "sqlite" } } } }],
  });
  const base = `http://127.0.0.1:${port}`;
  for (let i = 0; i < 200; i++) {
    try { const r = await fetch(base + "/up/"); if (r.ok) break; } catch {}
    await sleep(50);
  }
  async function call(method, url, body, headers = {}) {
    const h = { "user-agent": "vtodo-move/1", ...headers };
    if (body !== undefined) h["content-type"] = "application/json";
    const res = await fetch(base + "/" + url.replace(/^\//, ""), { method, headers: h, body: body === undefined ? undefined : JSON.stringify(body), redirect: "manual" });
    const text = await res.text();
    let json = null; try { json = JSON.parse(text); } catch {}
    return { status: res.status, text, json, headers: res.headers };
  }
  return { mf, port, base, state, call };
}

function command(server, extraEnv = {}) {
  const env = {
    ...process.env,
    R2_ENDPOINT: `${server.base}/cdn-cgi/local/r2/s3`,
    R2_ACCESS_KEY_ID: "test-access",
    R2_SECRET_ACCESS_KEY: "test-secret",
    ...extraEnv,
  };
  return spawn(py, [path.join(root, "move", "export_now.py"), "--url", server.base, "--bucket", "vtodo-test-files", "--token-file", tokenFile, "--wait", "1"], { cwd: root, env });
}
function finish(child) {
  return new Promise((resolve) => {
    let out = "", err = "";
    child.stdout.on("data", (b) => { out += b; });
    child.stderr.on("data", (b) => { err += b; });
    child.on("close", (code) => resolve({ code, out, err }));
  });
}

const good = await start();
try {
  const H = { "x-loader-token": "loadtok" };
  const no = await good.call("POST", "_load/export_now", { action: "ask" });
  const bad = await good.call("POST", "_load/export_now", { action: "ask" }, { "x-loader-token": "wrong" });
  const stateBad = await good.call("POST", "_load/export_now", { action: "state" }, { "x-loader-token": "wrong" });
  ok(no.status === 403 && bad.status === 403 && stateBad.status === 403, "no key and wrong key are refused", [no.status, bad.status, stateBad.status]);
  const getBad = await good.call("GET", "_load/export_now", undefined, H);
  const getNo = await good.call("GET", "_load/export_now", undefined, {});
  ok(getBad.status === 405 && getNo.status === 403, "export_now answers only POST", [getBad.status, getNo.status]);
  const closed = await good.call("POST", "_load/export_now", { action: "ask" }, H);
  ok(closed.status === 409 && /isn't open/.test(closed.text), "asks are refused before opening", closed.text);
  let r = await good.call("POST", "_load/open", { test_open: true }, H);
  ok(r.status === 200 && r.json?.ok === true, "open the test app", r.text);
  r = await good.call("POST", "_load/test/migration", { migrations: JSON.stringify([{ version: 99600, name: "export_now_seed", statements: [
    "INSERT OR REPLACE INTO waitlist_waitlistentry (id,email,joined_at) VALUES (1,'one@example.test','2026-01-01T00:00:00Z')",
    "INSERT OR REPLACE INTO waitlist_waitlistentry (id,email,joined_at) VALUES (2,'two@example.test','2026-01-01T00:00:00Z')",
  ] }]) }, H);
  ok(r.status === 200 && r.json?.ok === true, "seed rows for the export", r.text);
  const bucket = await good.mf.getR2Bucket("EXPORTS");
  let listed = await bucket.list({ prefix: "exports/" });
  ok(listed.objects.length === 0, "no export exists before asking");

  let t = Date.now();
  r = await good.call("POST", "_load/export_now", { action: "ask" }, H);
  ok(r.status === 202 && Date.now() - t < 1000, "ask answers 202 at once", r.text);
  ok(r.json && r.json.ok === true && r.json.state === "asked" && r.json.error === "" && Object.keys(r.json).sort().join(",") === "error,ok,state",
    "ask returns only state/error, no export data", r.text);
  ok(!/manifest|rows|tables|run|exports\//.test(r.text), "ask answer has no manifest/rows/run", r.text);
  r = await good.call("POST", "_load/export_now", { action: "state" }, H);
  ok(r.status === 200 && r.json?.state === "asked", "state shows asked before the timer runs", r.text);
  listed = await bucket.list({ prefix: "exports/" });
  ok(listed.objects.length === 0, "ask itself exports nothing; the timer does it");

  // The minute timer runs the same job path, claim lock and export program.
  const scheduled = () => good.mf.getWorker().then((w) => w.scheduled({ cron: "* * * * *", scheduledTime: new Date() }));
  await scheduled();
  r = await good.call("POST", "_load/export_now", { action: "state" }, H);
  ok(r.status === 200 && r.json?.state === "done" && r.json.error === "", "timer exports and state becomes done", r.text);
  listed = await bucket.list({ prefix: "exports/" });
  ok(listed.objects.some((o) => o.key === "exports/latest.json"), "timer published latest.json", listed.objects.map((o) => o.key));
  const latest0 = JSON.parse(Buffer.from(await (await bucket.get("exports/latest.json")).arrayBuffer()).toString("utf8")).run;
  ok(typeof latest0 === "string" && latest0.length > 0, "latest pointer names the run", latest0);

  // Operator command asks, waits for the timer (driven here), and verifies with check_export.py.
  let timerOn = true;
  const tick = (async () => {
    while (timerOn) {
      try { await scheduled(); } catch {}
      await sleep(250);
    }
  })();
  await sleep(250);
  const child = command(good);
  const done = await finish(child);
  timerOn = false;
  await tick;
  ok(done.code === 0 && /export ok: vtodo run=/.test(done.out), "export_now.py waits, publishes and passes check_export.py", `${done.code} ${done.out} ${done.err}`);
  listed = await bucket.list({ prefix: "exports/" });
  const latest1 = JSON.parse(Buffer.from(await (await bucket.get("exports/latest.json")).arrayBuffer()).toString("utf8")).run;
  ok(latest1 !== latest0 && listed.objects.some((o) => o.key === `exports/${latest1}/manifest.json`), "command exported a new published run", { latest0, latest1 });
  // The object is restarted while the timer request is held after the claim and before
  // the first piece; the held request then ends. The stale claim must be taken over by
  // the next minute tick, state must show failed rather than running, a new ask works,
  // old pieces are removed, and export_now.py says what it is waiting for.
  {
    const bucket = await good.mf.getR2Bucket("EXPORTS");
    const scheduled = () => good.mf.getWorker().then((w) => w.scheduled({ cron: "* * * * *", scheduledTime: new Date() }));
    const beforeRun = JSON.parse(Buffer.from(await (await bucket.get("exports/latest.json")).arrayBuffer()).toString("utf8")).run;
    const H = { "x-loader-token": "loadtok" };
    let r = await good.call("POST", "api/_test/gate-hold", { action: "arm", op: "t23_export_run" }, H);
    ok(r.status === 200 && r.json?.ok === true, "arm hold before export run", r.text);
    const pending = good.call("POST", "api/_test/scheduled", { action: "export", nowMs: Date.now() }, H).catch((e) => ({ status: 0, error: String(e) }));
    let reached = false;
    for (let i = 0; i < 200; i++) {
      const g = await good.call("GET", "api/_test/gate-hold", undefined, H);
      if (g.json?.reached === true) { reached = true; break; }
      await sleep(10);
    }
    ok(reached, "timer reached the hold after claiming the export");
    const baseNow = Math.floor(Date.now() / 1000);
    r = await good.call("POST", "_load/export_now", { action: "state" }, { ...H, "x-vtodo-now": String(baseNow) });
    ok(r.status === 200 && r.json?.state === "running" && r.json?.phase === "claimed" && typeof r.json?.run === "string", "claim is tied to a run and phase", r.text);
    const deadRun = r.json.run;
    r = await good.call("POST", "api/_test/gate-hold", { action: "abort" }, H);
    ok(r.status === 200 && r.json?.aborted === true, "held timer request ended", r.text);
    await pending;
    await good.mf.unsafeEvictDurableObject("vtodo-blood", "Data", { name: "vTodo" });
    // Put partial pieces under the dead run, as a restart during export would leave.
    await bucket.put(`exports/${deadRun}/tasks_task.0.ndjson`, Buffer.from("{\"id\":1}\n"));
    r = await good.call("POST", "_load/export_now", { action: "state" }, { ...H, "x-vtodo-now": String(baseNow + 31) });
    ok(r.status === 200 && r.json?.state === "failed" && /stopped before it finished/.test(r.json?.error) && r.json?.waiting.includes("nothing"),
      "stale running export becomes failed after its lease, with a reason", r.text);
    r = await good.call("POST", "_load/export_now", { action: "ask" }, { ...H, "x-vtodo-now": String(baseNow + 31) });
    ok(r.status === 202 && r.json?.state === "asked", "a new ask is accepted after the lease instead of waiting 8 minutes", r.text);
    r = await good.call("POST", "_load/export_now", { action: "state" }, { ...H, "x-vtodo-now": String(baseNow + 31) });
    ok(r.status === 200 && r.json?.state === "asked" && /minute timer/.test(r.json?.waiting), "state says it waits for the minute timer", r.text);
    r = await good.call("POST", "api/_test/scheduled", { action: "scheduled", nowMs: (baseNow + 31) * 1000 }, H);
    const ex = r.json?.jobs?.find((j) => j.job === "export");
    ok(r.status === 200 && ex?.ok === true && ex?.detail?.ok === true, "timer takes over the stale claim the same night", r.text.slice(0, 500));
    const afterRun = JSON.parse(Buffer.from(await (await bucket.get("exports/latest.json")).arrayBuffer()).toString("utf8")).run;
    ok(afterRun !== beforeRun && afterRun !== deadRun && ex?.detail?.run === afterRun, "takeover publishes a new run", { beforeRun, deadRun, afterRun });
    const left = await bucket.list({ prefix: `exports/${deadRun}/` });
    ok(left.objects.length === 0, "dead run pieces are removed", left.objects.map((o) => o.key));
    r = await good.call("POST", "_load/export_now", { action: "state" }, { ...H, "x-vtodo-now": String(baseNow + 31) });
    ok(r.status === 200 && r.json?.state === "done" && r.json?.error === "", "state is done after takeover", r.text);
  }

  // export_now.py says what it is waiting for while an export is asked and running.
  {
    const H = { "x-loader-token": "loadtok" };
    let r = await good.call("POST", "_load/export_now", { action: "ask" }, H);
    ok(r.status === 202, "ask for the waiting-message test", r.text);
    const child = spawn(py, [path.join(root, "move", "export_now.py"), "--url", good.base, "--bucket", "vtodo-test-files", "--token-file", tokenFile, "--wait", "1"], {
      cwd: root,
      env: { ...process.env, R2_ENDPOINT: `${good.base}/cdn-cgi/local/r2/s3`, R2_ACCESS_KEY_ID: "test-access", R2_SECRET_ACCESS_KEY: "test-secret" },
    });
    let out = "";
    child.stdout.on("data", (b) => { out += b; });
    const finished = finish(child);
    await sleep(2600);
    ok(out.includes("asked; it starts within a minute") && out.includes("asked: waiting for the minute timer to start the export"),
      "export_now.py says it waits for the minute timer", out);
    await (await good.mf.getWorker()).scheduled({ cron: "* * * * *", scheduledTime: new Date() });
    const done = await finished;
    ok(done.code === 0 && out.includes("export ok: vtodo run="), "waiting command finishes ok after the timer", `${done.code} ${out} ${done.err}`);
  }
} finally {
  await good.mf.dispose();
  fs.rmSync(good.state, { recursive: true, force: true });
}

// A failed export is reported by state and by the command; the next ask works.
const bad = await start({ R2_FAULT_PUT: "1" });
try {
  const H = { "x-loader-token": "loadtok" };
  let r = await bad.call("POST", "_load/open", { test_open: true }, H);
  ok(r.status === 200, "open the failing server app", r.text);
  r = await bad.call("POST", "_load/export_now", { action: "ask" }, H);
  ok(r.status === 202, "ask accepted on failing server", r.text);
  await (await bad.mf.getWorker()).scheduled({ cron: "* * * * *", scheduledTime: new Date() });
  r = await bad.call("POST", "_load/export_now", { action: "state" }, H);
  ok(r.status === 200 && r.json?.state === "failed" && /export failed/.test(r.json.error), "failed export is reported in state", r.text);
  const child = command(bad);
  let timerOn = true;
  const tick = (async () => {
    while (timerOn) { try { await (await bad.mf.getWorker()).scheduled({ cron: "* * * * *", scheduledTime: new Date() }); } catch {} await sleep(250); }
  })();
  await sleep(250);
  const done = await finish(child);
  timerOn = false;
  await tick;
  ok(done.code !== 0 && /the export failed/.test(done.err), "export_now.py reports a failed export", `${done.code} ${done.out} ${done.err}`);
} finally {
  await bad.mf.dispose();
  fs.rmSync(bad.state, { recursive: true, force: true });
  fs.rmSync(work, { recursive: true, force: true });
}
// The route is the one constant-time loader guard; ask uses the timer's own export job claim lock.
const routesSrc = fs.readFileSync(path.join(root, "app", "t01_routes.blood"), "utf8");
ok(routesSrc.includes("fn load_export_now") && routesSrc.includes("guard(req.clone(), false)") && routesSrc.includes("artery.equal(a, b)"),
  "export_now is protected by the constant-time loader guard");
const jobsSrc = fs.readFileSync(path.join(root, "app", "t23_jobs.blood"), "utf8");
ok(jobsSrc.includes('t23_export_claim_key()') && jobsSrc.includes('t23_job_set_next(o, T23_JOB_EXPORT.clone(), mut_now)'),
  "ask marks the timer's export job and checks its claim lock");
console.log(`${checks} export-now checks`);
