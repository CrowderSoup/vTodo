// `cf`'s side in JavaScript. A request goes through blood-web's Worker; an operation of the Durable Object runs here.
// Both get the host functions the module imports (host.blood).
// Adapted from Artery (https://github.com/matthewp/artery), MIT: see LICENSE-Artery.
import { createWorker } from "./blood-worker.js";

const enc = new TextEncoder();
const dec = new TextDecoder();
const IDLE_MAX = 16;
const MEMORY_MAX = 16 * 1024 * 1024;

// A growing little-endian byte writer for what imports hand back to the module: one buffer
// instead of a small array per field.
class Out {
  constructor(n = 256) { this.b = new Uint8Array(n); this.v = new DataView(this.b.buffer); this.n = 0; }
  room(k) {
    if (this.n + k <= this.b.length) return;
    const b = new Uint8Array(Math.max(this.b.length * 2, this.n + k));
    b.set(this.b.subarray(0, this.n));
    this.b = b;
    this.v = new DataView(b.buffer);
  }
  u8(x) { this.room(1); this.b[this.n++] = x; return this; }
  u32(x) { this.room(4); this.v.setUint32(this.n, x, true); this.n += 4; return this; }
  i64(x) { this.room(8); this.v.setBigInt64(this.n, BigInt(x), true); this.n += 8; return this; }
  u64(x) { this.room(8); this.v.setBigUint64(this.n, BigInt(x), true); this.n += 8; return this; }
  f64(x) { this.room(8); this.v.setFloat64(this.n, x, true); this.n += 8; return this; }
  // Length-prefixed bytes or text.
  bytes(x) { this.u32(x.length); this.room(x.length); this.b.set(x, this.n); this.n += x.length; return this; }
  str(s) {
    this.room(4 + 3 * s.length);
    const w = s.length ? enc.encodeInto(s, this.b.subarray(this.n + 4)).written : 0;
    this.v.setUint32(this.n, w, true);
    this.n += 4 + w;
    return this;
  }
  done() { return this.b.subarray(0, this.n); }
}

// Packed values (packages/cf/wire.blood).
function decodeValues(b) {
  const v = new DataView(b.buffer, b.byteOffset, b.byteLength);
  let at = 0;
  const n = v.getUint32(at, true); at += 4;
  const out = [];
  for (let i = 0; i < n; i++) {
    const tag = b[at++];
    if (tag === 0) out.push(null);
    else if (tag === 1) { out.push(Number(v.getBigInt64(at, true))); at += 8; }
    else if (tag === 2) { out.push(v.getFloat64(at, true)); at += 8; }
    else {
      const len = v.getUint32(at, true); at += 4;
      const bytes = b.slice(at, at + len); at += len;
      out.push(tag === 3 ? dec.decode(bytes) : bytes);
    }
  }
  return out;
}

const asBytes = (x) => (x instanceof ArrayBuffer ? new Uint8Array(x) : new Uint8Array(x.buffer ?? x, x.byteOffset ?? 0, x.byteLength ?? x.length));
function utf8Length(s) {
  let n = 0;
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c < 0x80) n += 1;
    else if (c < 0x800) n += 2;
    else if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length && (s.charCodeAt(i + 1) & 0xfc00) === 0xdc00) { n += 4; i++; }
    else n += 3;
  }
  return n;
}

// Rows: all text goes in one encodeInto. When that wrote as many bytes as there are UTF-16 units it is ASCII, and the
// lengths already written are right.
function encodeRows(columns, rows) {
  const o = new Out(512);
  o.u32(columns.length);
  for (const c of columns) o.str(c);
  o.u32(rows.length);
  const held = [], at = [];
  let blobs = false, units = 0;
  for (const r of rows) {
    for (const x of r) {
      if (x === null || x === undefined) o.u8(0);
      else if (typeof x === "bigint" || (typeof x === "number" && Number.isInteger(x))) o.u8(1).i64(x);
      else if (typeof x === "number") o.u8(2).f64(x);
      else {
        const text = typeof x === "string", v = text ? x : asBytes(x);
        o.u8(text ? 3 : 4);
        at.push(o.n);
        o.u32(v.length);
        held.push(v);
        units += v.length;
        blobs ||= !text;
      }
    }
  }
  const put = (s) => {
    o.room(3 * s.length);
    const n = s.length ? enc.encodeInto(s, o.b.subarray(o.n)).written : 0;
    o.n += n;
    return n;
  };
  if (!blobs) {
    if (put(held.join("")) !== units) held.forEach((s, i) => o.v.setUint32(at[i], utf8Length(s), true));
    return o.done();
  }
  held.forEach((x, i) => {
    if (typeof x === "string") return o.v.setUint32(at[i], put(x), true);
    o.room(x.length);
    o.b.set(x, o.n);
    o.n += x.length;
  });
  return o.done();
}

// Reads what the module wrote: numbers, and bytes after their length.
function reader(b) {
  const v = new DataView(b.buffer, b.byteOffset, b.byteLength);
  let at = 0;
  const u32 = () => ((at += 4), v.getUint32(at - 4, true));
  const bytes = () => { const n = u32(); at += n; return b.slice(at - n, at); };
  return { u32, bytes, str: () => dec.decode(bytes()) };
}

// A request to send (fetch.blood).
async function send(b) {
  const r = reader(b);
  const method = r.str(), url = r.str();
  const headers = Array.from({ length: r.u32() }, () => [r.str(), r.str()]);
  const body = r.bytes();
  const res = await globalThis.fetch(url, { method, headers, body: body.length ? body : undefined });
  const lines = [...res.headers].map(([k, v]) => `${k}: ${v}\n`).join("");
  return new Out().u32(res.status).str(lines).bytes(new Uint8Array(await res.arrayBuffer())).done();
}

// WebCrypto (crypto.blood). Every algorithm and size is fixed here; the module names one.
const RS256 = { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" };
async function aesKey(raw, usage) {
  if (raw.length !== 32) throw new Error("the key must be 32 bytes");
  return crypto.subtle.importKey("raw", raw, "AES-GCM", false, [usage]);
}
const CRYPTO = {
  random(n) {
    const len = Number(dec.decode(n));
    if (!Number.isInteger(len) || len < 1 || len > 1024) throw new Error("random: 1 to 1024 bytes");
    return crypto.getRandomValues(new Uint8Array(len));
  },
  sha256: (data) => crypto.subtle.digest("SHA-256", data),
  async verify_rs256(text, sig, data) {
    const { kty, n, e } = JSON.parse(dec.decode(text));
    if (kty !== "RSA") throw new Error("the key isn't for this algorithm");
    const key = await crypto.subtle.importKey("jwk", { kty, n, e }, RS256, false, ["verify"]);
    return [(await crypto.subtle.verify(RS256.name, key, sig, data)) ? 1 : 0];
  },
  equal(a, b) {
    let diff = a.length ^ b.length;
    for (let i = 0; i < Math.min(a.length, b.length); i++) diff |= a[i] ^ b[i];
    return [diff === 0 ? 1 : 0];
  },
  async seal(key, about, data) {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const sealed = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: about }, await aesKey(key, "encrypt"), data));
    const all = new Uint8Array(12 + sealed.length);
    all.set(iv);
    all.set(sealed, 12);
    return all;
  },
  async unseal(key, about, sealed) {
    if (sealed.length < 28) throw new Error("too short to be sealed");
    return crypto.subtle.decrypt({ name: "AES-GCM", iv: sealed.subarray(0, 12), additionalData: about }, await aesKey(key, "decrypt"), sealed.subarray(12));
  },
};
async function runCrypto(b) {
  const r = reader(b);
  const op = r.str();
  const parts = Array.from({ length: r.u32() }, r.bytes);
  if (!Object.hasOwn(CRYPTO, op) || CRYPTO[op].length !== parts.length) throw new Error("no such operation");
  return new Uint8Array(await CRYPTO[op](...parts));
}

// Intl time zone rules (crypto.blood). They come from the platform and don't wait.
const INTL_DTF = new Map();
function intlDtf(zone) {
  let dtf = INTL_DTF.get(zone);
  if (!dtf) {
    dtf = new Intl.DateTimeFormat("en-US", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
    INTL_DTF.set(zone, dtf);
  }
  return dtf;
}
function intlParts(zone, ms) {
  const parts = intlDtf(zone).formatToParts(new Date(ms));
  const out = {};
  for (const p of parts) if (p.type !== "literal") out[p.type] = p.value;
  return out;
}
function intlOffsetSec(zone, ms) {
  const p = intlParts(zone, ms);
  const asUtc = Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day), Number(p.hour), Number(p.minute), Number(p.second));
  const base = Math.floor(ms / 1000) * 1000;
  return Math.round((asUtc - base) / 1000);
}
function intlWall(zone, sec) {
  const p = intlParts(zone, Number(sec) * 1000);
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}:${p.second}`;
}
function intlEpoch(zone, y, mo, d, h, mi, s) {
  const wall = Date.UTC(Number(y), Number(mo) - 1, Number(d), Number(h), Number(mi), Number(s));
  const oldOff = intlOffsetSec(zone, wall - 36 * 3600 * 1000);
  const newOff = intlOffsetSec(zone, wall + 36 * 3600 * 1000);
  const fmt = (ts) => intlWall(zone, Math.floor(ts / 1000));
  const target = `${String(y).padStart(4, "0")}-${String(mo).padStart(2, "0")}-${String(d).padStart(2, "0")}T${String(h).padStart(2, "0")}:${String(mi).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  const a = wall - oldOff * 1000;
  const b = wall - newOff * 1000;
  const aok = fmt(a) === target;
  const bok = fmt(b) === target;
  if (oldOff === newOff) return Math.floor(a / 1000);
  if (aok && bok) return Math.floor(Math.min(a, b) / 1000); // ambiguous: earlier instant (fold=0)
  if (aok) return Math.floor(a / 1000);
  if (bok) return Math.floor(b / 1000);
  // nonexistent wall time: Python zoneinfo fold=0 uses the offset before the transition
  return Math.floor((wall - oldOff * 1000) / 1000);
}
const INTL = {
  valid: (zone) => { try { intlDtf(zone); return "1"; } catch { return "0"; } },
  offset: (zone, sec) => String(intlOffsetSec(zone, Number(sec) * 1000)),
  wall: (zone, sec) => intlWall(zone, sec),
  epoch: (zone, y, mo, d, h, mi, s) => String(intlEpoch(zone, y, mo, d, h, mi, s)),
};

/**
 * What a module can call. `slot` is the instance and what it is working on: `env`, and in the object also
 * `storage`, `state`, `atomic` (one transaction, so nothing may wait), `undo` and `reply`.
 */
function imports(slot) {
  let pending = null;
  const view = (p, n) => new Uint8Array(slot.exports.memory.buffer, p >>> 0, n >>> 0);
  const text = (p, n) => (n >>> 0 ? dec.decode(view(p, n)) : "");
  const hold = (s) => ((pending = typeof s === "string" ? enc.encode(s) : s), pending.length);
  const failed = (e) => (hold(String(e?.message || e?.name || e)), -2);
  const now = (fn) => (...args) => { try { return fn(...args); } catch (e) { return failed(e); } };
  const waits = (fn) =>
    new WebAssembly.Suspending(async (...args) => {
      if (slot.atomic) return failed("an operation that is one transaction can't wait");
      try { return await fn(...args); } catch (e) { return failed(e); }
    });
  // A binding by its name, checked by a method it has.
  const bound = (p, n, method) => {
    const name = text(p, n), binding = slot.env?.[name];
    if (typeof binding?.[method] !== "function") throw new Error(`nothing is bound as ${name}`);
    return binding;
  };
  const inside = (what) => {
    if (!slot[what]) throw new Error("only the object has storage and sockets");
    return slot[what];
  };
  const query = (qp, qn, pp, pn) => inside("storage").sql.exec(text(qp, qn), ...decodeValues(view(pp, pn)));
  return {
    env: {
      cf_pending: () => pending?.length ?? 0,
      cf_take: (p, n) => {
        if (!pending) return 0;
        const part = pending.subarray(0, n >>> 0);
        view(p, n).set(part);
        pending = null;
        return part.length;
      },
      cf_log: (p, n) => console.error(text(p, n)),
      cf_var: (p, n) => {
        const v = slot.env?.[text(p, n)];
        return typeof v === "string" ? hold(v) : -1;
      },
      cf_fetch: waits(async (p, n) => hold(await send(view(p, n)))),
      cf_crypto: waits(async (p, n) => hold(await runCrypto(view(p, n)))),
      cf_intl: now((op, on, args, an) => {
        const name = text(op, on);
        if (!Object.hasOwn(INTL, name)) throw new Error("no such Intl operation");
        return hold(INTL[name](...JSON.parse(text(args, an))));
      }),
      cf_r2_get: waits(async (bp, bn, kp, kn) => {
        const found = await bound(bp, bn, "head").get(text(kp, kn));
        return found ? hold(new Uint8Array(await found.arrayBuffer())) : -1;
      }),
      cf_r2_put: waits(async (bp, bn, kp, kn, vp, vn, tp, tn) => {
        await bound(bp, bn, "head").put(text(kp, kn), view(vp, vn).slice(), { httpMetadata: { contentType: text(tp, tn) } });
        return 0;
      }),
      cf_r2_delete: waits(async (bp, bn, kp, kn) => {
        await bound(bp, bn, "head").delete(text(kp, kn));
        return 0;
      }),
      cf_r2_list: waits(async (bp, bn, pp, pn, cp, cn) => {
        const page = await bound(bp, bn, "head").list({ prefix: text(pp, pn), cursor: text(cp, cn) || undefined });
        const o = new Out().str(page.truncated ? page.cursor : "").u32(page.objects.length);
        for (const x of page.objects) o.str(x.key);
        return hold(o.done());
      }),
      // An object's answer: [whether it did it, its text or the reason].
      cf_object: waits(async (bp, bn, op, on, ap, an) => {
        const [ok, out] = await bound(bp, bn, "run").run(text(op, on), text(ap, an));
        return ok ? hold(out) : (hold(out), -2);
      }),
      cf_reply: (ok, p, n) => { slot.reply = [ok === 1, text(p, n)]; },
      // SQLite-backed storage answers at once; only the alarm waits.
      cf_get: now((kp, kn) => {
        const v = inside("storage").kv.get(text(kp, kn));
        return v === undefined || v === null ? -1 : hold(v);
      }),
      cf_put: now((kp, kn, vp, vn) => (inside("storage").kv.put(text(kp, kn), text(vp, vn)), 0)),
      cf_delete: now((kp, kn) => (inside("storage").kv.delete(text(kp, kn)), 0)),
      cf_list: now((pp, pn, limit) => {
        const found = [...inside("storage").kv.list({ prefix: text(pp, pn), ...(limit ? { limit } : {}) })];
        const o = new Out().u32(found.length);
        for (const [k, v] of found) o.str(k).str(v);
        return hold(o.done());
      }),
      cf_sql: now((...args) => {
        const cursor = query(...args);
        return hold(encodeRows(cursor.columnNames, [...cursor.raw()]));
      }),
      cf_exec: now((...args) => { for (const _ of query(...args).raw()); return 0; }),
      cf_rollback: now(() => {
        if (!slot.atomic) throw new Error("rollback() needs an operation that is one transaction");
        slot.undo = true;
        return 0;
      }),
      cf_alarm: waits(async (at) => {
        const storage = inside("storage");
        if (at < 0) await storage.deleteAlarm(); else await storage.setAlarm(at);
        return 0;
      }),
      // The runtime holds the sockets, so the object can sleep between messages.
      cf_broadcast: now((tp, tn, mp, mn) => {
        const message = text(mp, mn);
        for (const ws of inside("state").getWebSockets(text(tp, tn))) if (ws.readyState === 1) try { ws.send(message); } catch {}
        return 0;
      }),
      cf_sockets: now(() => inside("state").getWebSockets().filter((ws) => ws.readyState === 1).length),
      cf_close_all: now((code, rp, rn) => {
        const reason = text(rp, rn);
        for (const ws of inside("state").getWebSockets()) if (ws.readyState === 1) try { ws.close(code, reason); } catch {}
        return 0;
      }),
    },
  };
}

// Blood leaves its last trap at __blood_last_trap_ptr():
// { i32 kind, i32 expr_id, ptr fn_name_or_id, i32 fn_len }.
function trapMessage(exports) {
  try {
    const p = exports.__blood_last_trap_ptr?.() >>> 0;
    const buf = exports.memory.buffer;
    if (!p || p + 16 > buf.byteLength) return "";
    const v = new DataView(buf, p, 16);
    const kind = v.getUint32(0, true), expr = v.getUint32(4, true);
    const fnPtr = v.getUint32(8, true), fnLen = v.getUint32(12, true);
    const fn = fnLen > 0 && fnPtr + fnLen <= buf.byteLength ? dec.decode(new Uint8Array(buf, fnPtr, fnLen)) : `#${fnPtr}`;
    return `(Blood trap kind ${kind}, expr ${expr}, in ${fn})`;
  } catch { return ""; }
}


/** The Worker's `fetch` for a module. How large a request may be is up to who calls it. */
export function worker(module) {
  const { fetch } = createWorker(module, { imports, maxRequestBytes: Number.MAX_SAFE_INTEGER });
  return async (request, env, ctx) => {
    try {
      return await fetch(request, env, ctx);
    } catch (e) {
      console.error("the module stopped:", e?.stack ?? e);
      return new Response("Internal Server Error\n", { status: 500 });
    }
  };
}

/**
 * What runs an operation of the Durable Object: `(on, op, args, atomic)`, where `on` is `{ env, storage, state }`.
 * Answers [true, its text] or [false, the reason]. An atomic operation is one transaction, and nothing it wrote is
 * kept when it fails, stops or asks for `rollback()`. The others may wait.
 */
export function objects(module) {
  const idle = [];
  const instance = () => {
    const slot = {};
    slot.exports = new WebAssembly.Instance(module, imports(slot)).exports;
    slot.exports.__wasm_call_ctors?.();
    slot.waiting = WebAssembly.promising(slot.exports.cf_object_waiting);
    return slot;
  };
  const written = (ex, s) => {
    const size = Math.max(1, 3 * s.length), p = ex.blood_alloc(size, 16) >>> 0;
    if (!p) throw new Error("no memory left");
    return { p, size, n: enc.encodeInto(s, new Uint8Array(ex.memory.buffer, p, size)).written };
  };
  function transaction(slot, given) {
    const undone = new Error("rolled back");
    try {
      slot.storage.transactionSync(() => {
        slot.exports.cf_object_atomic(...given);
        if (slot.undo || !slot.reply?.[0]) throw undone;
      });
    } catch (e) {
      if (e !== undone) throw e;
    }
  }
  return async (on, op, args, atomic) => {
    const slot = idle.pop() ?? instance();
    const ex = slot.exports;
    Object.assign(slot, on, { atomic, undo: false, reply: null });
    try {
      const name = written(ex, op), text = written(ex, args);
      const given = [name.p, name.n, text.p, text.n];
      if (atomic) transaction(slot, given); else await slot.waiting(...given);
      ex.blood_free(name.p, name.size);
      ex.blood_free(text.p, text.size);
      const reply = slot.reply ?? [false, `${op} gave no answer`];
      Object.assign(slot, { env: null, storage: null, state: null, reply: null });
      if (idle.length < IDLE_MAX && ex.memory.buffer.byteLength <= MEMORY_MAX) idle.push(slot);
      return reply;
    } catch (e) {
      // The instance isn't used again.
      console.error(`${op} stopped:`, e?.message ?? e, trapMessage(ex));
      return [false, `${op} stopped: ${e?.message ?? e}`];
    }
  };
}
