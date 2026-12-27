// Point 3: dump_table uses name_ok, and every column in the 45-table schema is exact
// under json_array (only INTEGER/TEXT; no REAL/BLOB affinity to round or reject).
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { start, root } from "./local.mjs";

let checks = 0, failed = 0;
const ok = (cond, msg, more = "") => {
  checks++;
  if (!cond) { failed++; console.error("FAIL", msg, typeof more === "string" ? more : JSON.stringify(more)); }
};

// ---- schema: list all REAL/BLOB columns across all 45 tables ----
const sql = fs.readFileSync(path.join(root, "migrations/0001_t01_init.sql"), "utf8");
const schema = new Map();
const types = {};
const realBlob = [];
function splitTop(body) {
  const parts = [];
  let depth = 0, quote = false, start = 0;
  for (let i = 0; i < body.length; i++) {
    const c = body[i];
    if (c === '"') quote = !quote;
    if (quote) continue;
    if (c === "(") depth++;
    else if (c === ")") depth--;
    else if (c === "," && depth === 0) { parts.push(body.slice(start, i).trim()); start = i + 1; }
  }
  parts.push(body.slice(start).trim());
  return parts;
}
for (const stmt of sql.split(";")) {
  const trimmed = stmt.trim();
  const m = /^CREATE TABLE "([^"]+)" \(([\s\S]*)\)$/.exec(trimmed);
  if (!m) continue;
  const table = m[1];
  const cols = [];
  for (const part of splitTop(m[2])) {
    const cm = /^"([^"]+)"\s+([A-Za-z]+)/.exec(part);
    if (!cm) continue;
    cols.push(cm[1]);
    const typ = cm[2].toUpperCase();
    types[typ] = (types[typ] || 0) + 1;
    if (/REAL|FLOA|DOUB|BLOB|NONE/.test(typ)) realBlob.push(`${table}.${cm[1]} ${typ}`);
  }
  schema.set(table, cols);
}
ok(schema.size === 45, `45 tables parsed from migrations (${schema.size})`);
const colTotal = [...schema.values()].reduce((n, c) => n + c.length, 0);
ok(colTotal === 302, `302 columns parsed (${colTotal})`);
ok(types.INTEGER === 128 && types.TEXT === 174 && Object.keys(types).length === 2,
  "every column is INTEGER or TEXT", types);
ok(realBlob.length === 0, `REAL/BLOB columns in the 45 tables: none (${realBlob.length})`, realBlob);
console.log(`schema columns: ${colTotal}, INTEGER ${types.INTEGER || 0}, TEXT ${types.TEXT || 0}, REAL/BLOB columns ${realBlob.length}`);
const genSrc = fs.readFileSync(path.join(root, "app/t01_schema_gen.blood"), "utf8");
for (const [table, cols] of schema) {
  const re = new RegExp(`if table == "${table}" \\{ return \\[([^\\]]*)\\] \\}`);
  const gm = re.exec(genSrc);
  const got = gm ? [...gm[1].matchAll(/"([^"]+)"/g)].map((x) => x[1]) : [];
  ok(JSON.stringify(got) === JSON.stringify(cols), `generated columns match migration for ${table}`);
}
const moveSrc = fs.readFileSync(path.join(root, "app/t01_move.blood"), "utf8");
ok(moveSrc.includes("if !name_ok") && !moveSrc.includes("let _ = name_ok"), "t01_dump_table uses name_ok");

// ---- dynamic: length/character validation, all tables dump, extreme INTEGER/TEXT exact ----
const ctx = await start({ autoOpen: true, env: { TEST_MODE: "1", SECRET_KEY: "dump-check-secret-key" } });
const LOADER = { "x-loader-token": "test-loader-secret" };
const JSONL = { ...LOADER, "content-type": "application/json" };
const sqlStr = (v) => "'" + v.replaceAll("'", "''") + "'";
const sha = (s) => crypto.createHash("sha256").update(Buffer.from(s, "utf8")).digest("hex");
const canon = (cells) => cells.map((v) => {
  if (v === null) return "n;";
  if (typeof v === "number" || typeof v === "bigint") return `i${v};`;
  const b = Buffer.byteLength(v, "utf8");
  return `s${b}:${v};`;
}).join("");
try {
  let r = await ctx.call("POST", "_load/dump", { table: "a".repeat(129), after: "", limit: 5 }, LOADER);
  ok(r.status === 200 && r.json?.ok === false && r.json?.error === "unknown table", "dump rejects toolong table name", r.text);
  r = await ctx.call("POST", "_load/dump", { table: "bad-name!", after: "", limit: 5 }, LOADER);
  ok(r.json?.ok === false && r.json?.error === "unknown table", "dump rejects invalid characters");
  r = await ctx.call("POST", "_load/dump", { table: "", after: "", limit: 5 }, LOADER);
  ok(r.json?.ok === false && r.json?.error === "unknown table", "dump rejects empty name");

  // every table dumps with the exact schema columns
  for (const [table, cols] of schema) {
    r = await ctx.call("POST", "_load/dump", { table, after: "", limit: 100 }, LOADER);
    ok(r.status === 200 && r.json?.ok === true, `dump ${table} ok`, r.text.slice(0, 120));
    ok(JSON.stringify(r.json?.columns) === JSON.stringify(cols), `dump ${table} columns`, r.json?.columns);
  }

  const I64_MAX = "9223372036854775807";
  const I64_MIN = "-9223372036854775808";
  const SAFE_EDGE = "9007199254740993";
  const weird = "quote \" slash \\ single ' tab\t newline\n return\r emoji 🚀 accent é " + "x".repeat(4096);
  const statements = [
    `INSERT OR REPLACE INTO waitlist_waitlistentry (id, email, joined_at) VALUES (${I64_MAX}, 'max@example.test', '2026-01-01T00:00:00Z')`,
    `INSERT OR REPLACE INTO waitlist_waitlistentry (id, email, joined_at) VALUES (${I64_MIN}, 'min@example.test', '2026-01-01T00:00:00Z')`,
    `INSERT OR REPLACE INTO waitlist_waitlistentry (id, email, joined_at) VALUES (${SAFE_EDGE}, 'edge@example.test', '2026-01-01T00:00:00Z')`,
    `INSERT OR REPLACE INTO django_session (session_key, session_data, expire_date) VALUES ('extreme-text', ${sqlStr(weird)}, '2030-01-01T00:00:00Z')`,
  ];
  r = await ctx.call("POST", "_load/test/migration", {
    migrations: JSON.stringify([{ version: 99300, name: "dump_extremes", statements }]),
  }, JSONL);
  ok(r.status === 200 && r.json?.ok === true, "extreme rows inserted", r.text);

  r = await ctx.call("POST", "_load/dump", { table: "waitlist_waitlistentry", after: "", limit: 100 }, LOADER);
  ok(r.status === 200 && r.json?.ok === true, "dump extreme integer rows");
  for (const id of [I64_MAX, I64_MIN, SAFE_EDGE]) {
    ok(r.text.includes(`[${id},"`), `dump preserves exact integer ${id} in raw JSON`, r.text.slice(0, 300));
  }
  ok(r.json.rows.length === 3, "all three extreme integer rows returned", r.json.rows.length);

  r = await ctx.call("POST", "_load/dump", { table: "django_session", after: "", limit: 100 }, LOADER);
  ok(r.status === 200 && r.json?.ok === true, "dump extreme text row");
  const ses = r.json.rows.find((row) => row[0] === "extreme-text");
  ok(Array.isArray(ses) && ses[1] === weird && ses[2] === "2030-01-01T00:00:00Z", "dump preserves extreme TEXT exactly");

  // Verify hashes use the same canonical bytes as export.py for these extremes.
  r = await ctx.call("POST", "_load/verify", { table: "waitlist_waitlistentry", pk: "id", after: "", max_bytes: 4 * 1024 * 1024 }, LOADER);
  ok(r.status === 200 && r.json?.ok === true, "verify extreme table ok", r.text.slice(0, 200));
  const hashes = new Map(r.json.pks.map((pk, i) => [String(pk), String(r.json.hashes[i])]));
  for (const [id, email] of [[I64_MAX, "max@example.test"], [I64_MIN, "min@example.test"], [SAFE_EDGE, "edge@example.test"]]) {
    const want = sha(canon([BigInt(id), email, "2026-01-01T00:00:00Z"]));
    ok(hashes.get(id) === want, `verify hash exact for integer ${id}`, hashes.get(id));
  }
  r = await ctx.call("POST", "_load/verify", { table: "django_session", pk: "session_key", after: "", max_bytes: 4 * 1024 * 1024 }, LOADER);
  ok(r.status === 200 && r.json?.ok === true, "verify extreme text ok");
  const sh = new Map(r.json.pks.map((pk, i) => [String(pk), String(r.json.hashes[i])]));
  ok(sh.get("extreme-text") === sha(canon(["extreme-text", weird, "2030-01-01T00:00:00Z"])), "verify hash exact for extreme TEXT");
} finally {
  await ctx.mf.dispose();
}
console.log(`${checks} dump checks, ${failed} failed`);
if (failed) process.exit(1);
