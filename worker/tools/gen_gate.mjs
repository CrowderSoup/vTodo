// Generates the one guarded object dispatcher and the explicit exception lists.
// Run by npm run build (and before build in dev) so every new object method is gated.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const src = fs.readFileSync(path.join(root, "app", "t01_object.blood"), "utf8");
const a = src.indexOf("pub service Data {");
const b = src.indexOf("pub layer Data.Live");
if (a < 0 || b < 0) throw new Error("Data service block not found");
const block = src.slice(a, b);

// The complete exception list. Only loading, moving, dump/verify/schema and
// lifecycle/bootstrap may run while closed. Everything else is gated inside the object.
export const EXEMPT = [
  // lifecycle: schema creation runs before the closed flags exist
  "init",
  // load / restore (loader token required)
  "t01_load_begin", "t01_load_step", "t01_reset_load", "t01_load_finish", "t01_back_baseline_put", "t01_back_baseline_part", "t01_back_baseline_promote", "t01_back_baseline_get", "t01_load_status", "t01_load_active", "t23_export_restore",
  "t23_export_ask", "t23_export_now_state",
  // move / rollback
  "t01_move_gate", "t01_move_status", "t01_move_open", "t01_move_close", "t01_move_reopen",
  // dump / verify / schema
  "t01_verify_table", "t01_dump_table", "t01_dump_sequences", "t01_schema_counts", "t01_test_dump",
  // test-only load/verify harness helper
  "t01_test_fk_off",
];
// The two internal wrapper entry points are not application operations.
const INTERNAL = ["t01_obj_call", "t01_obj_call_wait"];
const DIRECT = {
  t01_test_fk_off: "t01_impl_test_fk_off",
  t01_test_migration: "t01_impl_test_migration",
  t01_probe_next_waitlist: "t01_impl_probe_next_waitlist",
  t01_receipt_write: "t01_impl_receipt_write",
  t01_receipt_cleanup: "t01_impl_receipt_cleanup",
  t01_test_change_email: "t01_impl_test_change_email",
  t01_test_delete_waitlist: "t01_impl_test_delete_waitlist",
  t01_test_extra_waitlist: "t01_impl_test_extra_waitlist",
  alarm: "t01_impl_alarm",
  on_connect: "t01_impl_on_connect",
  on_message: "t01_impl_on_message",
  on_close: "t01_impl_on_close",
};

// Every atomic operation that writes gets a receipt from the Worker's call wrapper (worker.js):
// the answer is stored with the writes, and a lost answer is asked for again with the same id.
// These keep their own receipt, written by the operation itself:
export const OWN_RECEIPT = ["t19_action", "t20_act", "t20m_complete", "t20c_reschedule"];
// And these need none, because doing them again changes nothing or they only keep what a page used up:
export const NO_RECEIPT = {
  t04_auth_api: "who is asking; only notes when a token was last used",
  t04_logout: "deleting the same session twice is the same",
  t19_web_page: "a page: keeps the session", t20m_page: "a page: keeps the session", t20c_page: "a page: keeps the session",
  t21_page: "a page: keeps the session", t22_page: "a page: keeps the session",
  t23_jobs_state: "reads the timer's state", t23_jobs_plan: "plans from the clock", t23_jobs_arm: "sets the same alarm",
  t23_job_claim: "a lost claim expires by its lease", t23_job_finish: "the same end twice is the same", t23_job_purge: "deletes what is old",
  t10_counts_refresh: "counts again",
};

const ops = [];
let atomic = false;
for (const raw of block.split("\n")) {
  const line = raw.trim();
  if (!line || line.startsWith("//") || line.startsWith("///")) continue;
  if (line === "@artery.atomic") { atomic = true; continue; }
  const m = /^fn (\w+)\(([^)]*)\)(?:\s*->\s*([^;]+?))?\s*fails\s*\{\s*artery\.BindingError\s*\};$/.exec(line);
  if (!m) continue;
  const paramsRaw = m[2].split(",").map((x) => x.trim()).filter(Boolean);
  const params = paramsRaw.slice(1).map((p) => {
    const i = p.indexOf(":");
    return { name: p.slice(0, i).trim(), type: p.slice(i + 1).trim() };
  });
  ops.push({ name: m[1], params, ret: (m[3] || "void").trim(), atomic });
  atomic = false;
}
if (ops.length < 100) throw new Error(`only parsed ${ops.length} ops`);
for (const name of [...EXEMPT, ...INTERNAL]) {
  if (!ops.some((o) => o.name === name)) throw new Error(`gate list names missing operation ${name}`);
}
const exempt = new Set(EXEMPT);
const internal = new Set(INTERNAL);
const gated = ops.filter((o) => !exempt.has(o.name) && !internal.has(o.name));
// Operations that were already non-atomic (R2, alarms, plain reads/writes) keep that
// property: their guard runs in the same non-atomic object call. Atomic ones run in the
// atomic object call with the write itself.
const WAIT = gated.filter((o) => !o.atomic).map((o) => o.name);
const WAIT_SET = new Set(WAIT);

// Which operations write, from the code: their function or one it calls changes rows or keys.
const fns = new Map();
for (const f of fs.readdirSync(path.join(root, "app")).filter((x) => x.endsWith(".blood") && x !== "t01_gate_gen.blood" && x !== "t01_object.blood")) {
  let cur = null;
  for (const l of fs.readFileSync(path.join(root, "app", f), "utf8").split("\n")) {
    const m = /^(?:pub |priv )?fn (\w+)\(/.exec(l);
    if (m) { cur = { body: "" }; if (!fns.has(m[1])) fns.set(m[1], cur); }
    if (cur) cur.body += l + "\n";
    if (l === "}") cur = null;
  }
}
const known = new Map();
function writes(name) {
  if (known.has(name)) return known.get(name);
  known.set(name, false);
  const f = fns.get(name);
  let w = false;
  if (f) {
    w = /\bo\.(exec|put|delete)\(/.test(f.body.replace(/o\.exec\("PRAGMA/g, ""));
    if (!w) for (const m of f.body.matchAll(/(?<![.\w])(t\d\d\w*)\(/g)) if (m[1] !== name && writes(m[1])) { w = true; break; }
  }
  known.set(name, w);
  return w;
}
export const WRITERS = gated.filter((o) => { const fn = DIRECT[o.name] || o.name; if (!fns.has(fn)) throw new Error(`no function for operation ${o.name}`); return writes(fn); }).map((o) => o.name);
// Only an export waits for R2 between its writes, and the timer for its alarm; everything else that writes is one atomic call.
const WAITING_WRITERS = ["t23_export_run", "alarm", "t23_jobs_arm"]; // jobs_arm: an alarm can't be set in an atomic call; it only fills in missing job rows. alarm: the framework's own entry, the timer runs in worker.js
for (const n of WRITERS) if (WAIT_SET.has(n) && !WAITING_WRITERS.includes(n)) throw new Error(`operation ${n} writes and isn't @artery.atomic`);
for (const n of [...OWN_RECEIPT, ...Object.keys(NO_RECEIPT)]) if (!WRITERS.includes(n)) throw new Error(`receipt list names ${n}, which isn't an operation that writes`);
const RECEIPT = WRITERS.filter((n) => !WAIT_SET.has(n) && !OWN_RECEIPT.includes(n) && !(n in NO_RECEIPT));

const lines = [];
lines.push("/// Generated by tools/gen_gate.mjs. Do not edit.");
lines.push("namespace vtodo");
lines.push("");
lines.push("/// Dispatches one non-exempt object operation after the closed check (same call).");
lines.push("pub fn t01_gate_dispatch(o: artery.Durable, op: str, args: str) -> str needs { artery.Storage, artery.Sockets, artery.Vars, artery.Intl, ExportFiles } fails { artery.BindingError } {");
for (const op of gated) {
  const fn = DIRECT[op.name] || op.name;
  lines.push(`    if op == ${JSON.stringify(op.name)} {`);
  for (let i = 0; i < op.params.length; i++) {
    const p = op.params[i];
    lines.push(`        let a${i}: ${p.type} = artery.object_arg_at<${p.type}>(args.clone(), ${i}, "DATA")?;`);
  }
  const callArgs = op.params.map((_, i) => `a${i}`).join(", ");
  const call = `${fn}(o${callArgs ? ", " + callArgs : ""})`;
  if (op.ret === "void") {
    lines.push(`        ${call}?;`);
    lines.push(`        return "".clone();`);
  } else {
    lines.push(`        let res: ${op.ret} = ${call}?;`);
    lines.push(`        return artery.object_arg<${op.ret}>(res);`);
  }
  lines.push("    }");
}
lines.push('    fail artery.BindingError { binding: "DATA", reason: "unknown operation: ${op}" }');
lines.push("}");
fs.writeFileSync(path.join(root, "app", "t01_gate_gen.blood"), lines.join("\n") + "\n");
fs.writeFileSync(path.join(root, "gate_exempt.mjs"),
  `// Generated by tools/gen_gate.mjs. The only exceptions to the in-object closed gate.\n` +
  `export const GATE_EXEMPT = new Set(${JSON.stringify(EXEMPT)});\n` +
  `export const GATE_INTERNAL = new Set(${JSON.stringify(INTERNAL)});\n` +
  `export const GATE_WAIT = new Set(${JSON.stringify(WAIT)});\n` +
  `export const GATE_GATED = new Set(${JSON.stringify(gated.map((o) => o.name))});\n` +
  `export const GATE_WRITERS = new Set(${JSON.stringify(WRITERS)});\n` +
  `export const GATE_RECEIPT = new Set(${JSON.stringify(RECEIPT)});\n` +
  `export const GATE_OWN_RECEIPT = new Set(${JSON.stringify(OWN_RECEIPT)});\n` +
  `export const GATE_NO_RECEIPT = ${JSON.stringify(NO_RECEIPT)};\n`);
console.log(`gate: ${ops.length} object ops, ${EXEMPT.length} exempt, ${gated.length} gated (${WAIT.length} non-atomic, ${gated.length - WAIT.length} atomic), ${WRITERS.length} write, ${RECEIPT.length + OWN_RECEIPT.length} with a receipt`);
