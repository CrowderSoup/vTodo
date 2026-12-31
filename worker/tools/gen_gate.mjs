// Reads the tables of operations (app/object/operations.blood) and writes gate_exempt.mjs: what worker.js has to know about them.
// Stops the build when an operation that writes isn't one transaction, or has no receipt and no reason why not.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const files = fs.readdirSync(path.join(root, "app"), { recursive: true }).filter((f) => f.endsWith(".blood"));
const source = fs.readFileSync(path.join(root, "app", "object", "operations.blood"), "utf8");
// Each table's operations, and the function that does each.
const table = (name) => {
	const body = new RegExp(`^priv fn ${name}\\([^]*?^}$`, "m").exec(source)?.[0];
	if (!body) throw new Error(`no table ${name} in object/operations.blood`);
	return [...body.matchAll(/^ {8}"(\w+)" => .*?\b(\w+)\(o\b/gm)].map(([, name, fn]) => ({ name, fn }));
};
const loading = table("ops_loading"), loadingWaiting = table("ops_loading_waiting");
const open = table("ops_open"), openWaiting = table("ops_open_waiting");
const ops = [...loading, ...loadingWaiting, ...open, ...openWaiting];
if (ops.length !== source.match(/^ {8}"\w+" => /gm).length) throw new Error("object/operations.blood has an operation that isn't in a table, or whose function wasn't found");
if (new Set(ops.map((o) => o.name)).size !== ops.length) throw new Error("object/operations.blood has an operation twice");

// Every atomic operation that writes gets a receipt from the Worker's call wrapper (worker.js):
// the answer is stored with the writes, and a lost answer is asked for again with the same id.
// These keep their own receipt, written by the operation itself:
const OWN_RECEIPT = ["web_action", "page_action", "my_work_complete", "calendar_reschedule", "tasks_ask"];
// And these need none, because doing them again changes nothing or they only keep what a page used up:
const NO_RECEIPT = {
  api_auth: "who is asking; only notes when a token was last used",
  logout: "deleting the same session twice is the same",
  web_page: "a page: keeps the session", my_work_page: "a page: keeps the session", calendar_page: "a page: keeps the session",
  settings_page: "a page: keeps the session", site_page: "a page: keeps the session",
  jobs_state: "reads the timer's state", jobs_plan: "plans from the clock", jobs_arm: "sets the same alarm",
  job_claim: "a lost claim expires by its lease", job_finish: "the same end twice is the same", job_purge: "deletes what is old",
  counts_refresh: "counts again",
  test_next_waitlist: "a check: keeps its own", test_receipt_write: "a check: keeps its own", receipt_cleanup: "a check: deletes receipts",
  test_apply_migrations: "a check", test_change_email: "a check", test_delete_waitlist: "a check", test_extra_waitlist: "a check",
};

// Which operations write, from the code: their function or one it calls changes rows or keys. Functions of different types
// with the same name count as one, so this may find too many, and not too few.
const fns = new Map();
for (const f of files.filter((x) => x !== "object/operations.blood")) {
  let cur = null;
  for (const l of fs.readFileSync(path.join(root, "app", f), "utf8").split("\n")) {
    const m = /^(?:pub |priv )?fn (?:\w+\.)?(\w+)\(/.exec(l);
    if (m) { cur = fns.get(m[1]) ?? { body: "" }; fns.set(m[1], cur); }
    if (cur) cur.body += l + "\n";
    if (l === "}") cur = null;
  }
}
const CHANGES = [
  /\bo\.(exec|put|delete)\((?!"PRAGMA)/, // the object's storage
  /\bsql"+\s*(INSERT|UPDATE|DELETE|REPLACE|CREATE|DROP|ALTER)\b/i, // a query in Blood's sql
  /\bsql\.(exec|exec_script|insert_many|insert_many_chunked|patch_one|patch_opt)\(|\bsql\.Update\b/,
  /\.(exec|returning_one|returning_opt|returning_all)(<\w+>)?\(\)/, // how a query runs that was put together before
  /\b\w+Row\.(insert|update|delete)\(/, // a table's own functions
];
const known = new Map();
function writes(name) {
  if (known.has(name)) return known.get(name);
  known.set(name, false);
  const body = fns.get(name)?.body ?? "";
  const w = CHANGES.some((change) => change.test(body)) || [...body.matchAll(/\b(\w+)\(/g)].some(([, called]) => called !== name && writes(called));
  known.set(name, w);
  return w;
}
const names = (list) => list.map((o) => o.name);
const WRITERS = names([...open, ...openWaiting].filter(({ name, fn }) => { if (!fns.has(fn)) throw new Error(`no function for operation ${name}`); return writes(fn); }));
// Only an export waits for R2 between its writes, and an alarm can't be set in a transaction (it only fills in missing jobs).
const WAITING_WRITERS = ["export_run", "jobs_arm"];
for (const { name } of openWaiting) if (WRITERS.includes(name) && !WAITING_WRITERS.includes(name)) throw new Error(`operation ${name} writes and isn't one transaction`);
for (const n of [...OWN_RECEIPT, ...Object.keys(NO_RECEIPT)]) if (!WRITERS.includes(n)) throw new Error(`receipt list names ${n}, which isn't an operation that writes`);
const RECEIPT = names(open).filter((n) => WRITERS.includes(n) && !OWN_RECEIPT.includes(n) && !(n in NO_RECEIPT));

// A call names its operation in a text, so the compiler can't see a wrong one.
for (const f of files) {
	for (const [, name] of fs.readFileSync(path.join(root, "app", f), "utf8").matchAll(/\bData\.call\("(\w+)"/g)) {
		if (!ops.some((o) => o.name === name)) throw new Error(`app/${f} calls ${name}, which isn't in object/operations.blood`);
	}
}

const set = (name, about, list) => `/** ${about} */\nexport const ${name} = new Set(${JSON.stringify(list)});\n`;
fs.writeFileSync(path.join(root, "gate_exempt.mjs"), "// Written by tools/gen_gate.mjs from app/object/operations.blood.\n" +
	set("EXEMPT", "Also run while vTodo is closed.", names([...loading, ...loadingWaiting])) +
	set("GATED", "Only run while it is open.", names([...open, ...openWaiting])) +
	set("WAITING", "May wait, so they aren't one transaction.", names([...loadingWaiting, ...openWaiting])) +
	set("WRITERS", "Change something.", WRITERS) +
	set("RECEIPT", "The Worker gives each call an id, and the object keeps its answer.", RECEIPT) +
	set("OWN_RECEIPT", "Keep their answer themselves.", OWN_RECEIPT) +
	`/** Write without a receipt, and why. */\nexport const NO_RECEIPT = ${JSON.stringify(NO_RECEIPT)};\n`);
console.log(`operations: ${ops.length}, ${loading.length + loadingWaiting.length} also while closed, ${WRITERS.length} write, ${RECEIPT.length + OWN_RECEIPT.length} with a receipt`);
