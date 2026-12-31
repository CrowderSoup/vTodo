// blood-worker.js — zero-dependency Cloudflare / Fetch API adapter for Blood `web.worker`.
// Matches the line-framed `WorkerReq` / `WorkerAction` protocol in pkg/web/worker.blood.

const te = new TextEncoder();
const td = new TextDecoder("utf-8");
const MAX_STEPS = 16;
const DEFAULT_MAX_REQUEST_BYTES = 1024 * 1024;
const DEFAULT_MAX_FETCH_BYTES = 4 * 1024 * 1024;
const DEFAULT_FETCH_TIMEOUT_MS = 5000;
const CACHE_STORE_MAX_AGE = 86400;
const RETRY_BACKOFF_MS = 60000;
const MAX_CACHE_ENTRIES = 32;
const MAX_CACHE_BYTES = 16 * 1024 * 1024;
const MAX_STALE_MS = 86_400_000;
const MAX_RETRY_ENTRIES = 128;

class BodyTooLargeError extends Error {
  constructor(msg = "payload too large") {
    super(msg);
    this.name = "BodyTooLargeError";
  }
}

class WasmAllocError extends Error {
  constructor(msg = "wasm allocation failed") {
    super(msg);
    this.name = "WasmAllocError";
  }
}

const MAX_TIMEOUT_MS = 0x7fffffff;
const SCOPED_REQUEST_HEADERS = ["authorization", "cookie", "proxy-authorization", "x-api-key"];

function positiveLimit(value, fallback) {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : fallback;
}

function nonNegativeLimit(value, fallback) {
  if (typeof value !== "number" && typeof value !== "string") return fallback;
  if (typeof value === "string" && value.trim() === "") return fallback;
  const n = Number(value);
  return Number.isFinite(n) && n >= 0 ? Math.floor(n) : fallback;
}

function responseCachePolicy(headers) {
  if (!headers) return { store: true, noStore: false };
  let hasSetCookie = false;
  if (typeof headers.getSetCookie === "function") {
    const list = headers.getSetCookie();
    if (Array.isArray(list) && list.length > 0) hasSetCookie = true;
  }
  if (!hasSetCookie && typeof headers.has === "function" && headers.has("set-cookie")) {
    hasSetCookie = true;
  }
  if (!hasSetCookie && typeof headers.get === "function") {
    const sc = headers.get("set-cookie");
    if (sc !== null && sc !== undefined && sc !== "") hasSetCookie = true;
  }
  let noStore = false;
  let isPrivate = false;
  const cc = typeof headers.get === "function" ? headers.get("cache-control") : null;
  if (typeof cc === "string" && cc.length > 0) {
    // Split on commas outside double-quoted strings so field lists stay one directive.
    let inQuote = false;
    let start = 0;
    for (let i = 0; i <= cc.length; i++) {
      const ch = i < cc.length ? cc[i] : ",";
      if (ch === '"' && (i === 0 || cc[i - 1] !== "\\")) {
        inQuote = !inQuote;
      } else if (ch === "," && !inQuote) {
        const part = cc.slice(start, i).trim();
        start = i + 1;
        if (!part) continue;
        const eq = part.indexOf("=");
        const token = (eq === -1 ? part : part.slice(0, eq)).trim().toLowerCase();
        if (token === "no-store") noStore = true;
        else if (token === "private") isPrivate = true;
      }
    }
  }
  return { store: !noStore && !isPrivate && !hasSetCookie, noStore };
}

function checkContentLength(msg, maxBytes) {
  const cl = msg && msg.headers && typeof msg.headers.get === "function"
    ? msg.headers.get("content-length")
    : null;
  if (cl !== null && cl !== "") {
    const n = Number(cl);
    if (Number.isFinite(n) && n > maxBytes) throw new BodyTooLargeError();
  }
}

async function readBoundedText(bodyOrMsg, maxBytes) {
  if (!bodyOrMsg) return "";
  checkContentLength(bodyOrMsg, maxBytes);
  const stream = typeof bodyOrMsg.getReader === "function"
    ? bodyOrMsg
    : (bodyOrMsg.body && typeof bodyOrMsg.body.getReader === "function" ? bodyOrMsg.body : null);
  if (stream) {
    const reader = stream.getReader();
    const chunks = [];
    let total = 0;
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        if (!value || value.byteLength === 0) continue;
        total += value.byteLength;
        if (total > maxBytes) {
          try { Promise.resolve(reader.cancel()).catch(() => {}); } catch {}
          throw new BodyTooLargeError();
        }
        chunks.push(value);
      }
    } finally {
      try { reader.releaseLock(); } catch {}
    }
    if (total === 0) return "";
    if (chunks.length === 1) return td.decode(chunks[0]);
    const buf = new Uint8Array(total);
    let off = 0;
    for (const ch of chunks) {
      buf.set(ch, off);
      off += ch.byteLength;
    }
    return td.decode(buf);
  }
  if (typeof bodyOrMsg.text === "function") {
    const text = await bodyOrMsg.text();
    if (te.encode(text).byteLength > maxBytes) throw new BodyTooLargeError();
    return text;
  }
  return "";
}

export function encodeWorkerReq(method, url, headers, body, env = {}) {
  let host = "";
  let path = "/";
  let query = "";
  try {
    const u = new URL(url);
    host = u.hostname;
    path = u.pathname || "/";
    query = (u.search || "").replace(/^\?/, "");
  } catch {
    // Relative/malformed URL: keep the empty defaults.
  }
  const lines = [
    String(method || "GET").toUpperCase(),
    String(url || ""),
    host,
    path,
    query,
    env.CANONICAL_HOST || "",
    env.ANY_HOST ? "1" : "0",
  ];
  let hdrs = "";
  const add = (name, value) => { hdrs += `${name}: ${value}\n`; };
  if (headers) {
    if (typeof headers.forEach === "function" && !Array.isArray(headers)) {
      headers.forEach((value, name) => add(name, value));
    } else if (Array.isArray(headers)) {
      for (const [name, value] of headers) add(name, value);
    } else {
      for (const [name, value] of Object.entries(headers)) add(name, value);
    }
  }
  return `${lines.join("\n")}\n${hdrs}\n${body || ""}`;
}

export function decodeWorkerAction(bytes) {
  const s = td.decode(bytes);
  let pos = 0;
  const nextLine = () => {
    const i = s.indexOf("\n", pos);
    if (i === -1) {
      const line = s.slice(pos);
      pos = s.length;
      return line;
    }
    const line = s.slice(pos, i);
    pos = i + 1;
    return line;
  };
  const head = nextLine();
  const headers = [];
  const respHeaders = [];
  while (pos <= s.length) {
    const line = nextLine();
    if (line === "") break;
    if (line.startsWith("H:") || line.startsWith("R:")) {
      const j = line.indexOf(":", 2);
      if (j !== -1) {
        const pair = [line.slice(2, j), line.slice(j + 1)];
        (line[0] === "H" ? headers : respHeaders).push(pair);
      }
    }
  }
  const body = s.slice(pos);
  const sp = head.indexOf(" ");
  const kind = sp === -1 ? head : head.slice(0, sp);
  const tail = sp === -1 ? "" : head.slice(sp + 1);
  if (kind === "REPLY") {
    return { kind, status: Number(tail) || 200, headers, body };
  }
  if (kind === "REPLY_B64") {
    return { kind: "REPLY", status: Number(tail) || 200, headers, body: Uint8Array.from(atob(body), (c) => c.charCodeAt(0)) };
  }
  if (kind === "STREAM") {
    const p = tail.split(" ");
    return { kind, reqId: Number(p[0]) >>> 0, status: Number(p[1]) || 200, delayMs: Number(p[2]) >>> 0, headers, body };
  }
  if (kind === "REDIRECT") {
    const i = tail.indexOf(" ");
    const status = i === -1 ? Number(tail) || 302 : Number(tail.slice(0, i)) || 302;
    const location = i === -1 ? "" : tail.slice(i + 1);
    return { kind, status, location };
  }
  if (kind === "PROXY") {
    const i = tail.indexOf(" ");
    return {
      kind,
      method: i === -1 ? "GET" : tail.slice(0, i),
      url: i === -1 ? "" : tail.slice(i + 1),
      headers,
      respHeaders,
    };
  }
  if (kind === "ASSET") {
    const p = tail.split(" ");
    return { kind, cacheImmutableIfV: p[0] === "1", noindex: p[1] === "1", headers };
  }
  if (kind === "FETCH") {
    const a = tail.indexOf(" ");
    const b = a === -1 ? -1 : tail.indexOf(" ", a + 1);
    const c = b === -1 ? -1 : tail.indexOf(" ", b + 1);
    if (a === -1 || b === -1 || c === -1) throw new Error(`blood-worker: bad FETCH head "${head}"`);
    return {
      kind,
      reqId: Number(tail.slice(0, a)) >>> 0,
      cacheTtl: Number(tail.slice(a + 1, b)) >>> 0,
      method: tail.slice(b + 1, c),
      url: tail.slice(c + 1),
      headers,
    };
  }
  throw new Error(`blood-worker: unknown action "${head}"`);
}

function pairsToHeaders(pairs, target = new Headers(), append = true) {
  for (const [name, value] of pairs) {
    if (append) target.append(name, value);
    else target.set(name, value);
  }
  return target;
}

async function sha256Hex(str) {
  const buf = await crypto.subtle.digest("SHA-256", te.encode(str));
  const bytes = new Uint8Array(buf);
  let out = "";
  for (let i = 0; i < bytes.length; i++) out += bytes[i].toString(16).padStart(2, "0");
  return out;
}

function canonicalHeaders(headers) {
  const parts = [];
  headers.forEach((value, name) => {
    const lower = name.toLowerCase();
    if (!lower.startsWith("x-bw-")) parts.push(`${lower}:${value}`);
  });
  parts.sort();
  return parts.join("\n");
}

async function makeCacheUrl(url, canon) {
  if (!canon) return url;
  const digest = await sha256Hex(canon);
  try {
    const u = new URL(url);
    u.searchParams.append("__bw_h", digest);
    return u.toString();
  } catch {
    return `${url}${url.includes("?") ? "&" : "?"}__bw_h=${digest}`;
  }
}

function deleteLastGood(cacheState, key) {
  const prev = cacheState.lastGood.get(key);
  if (!prev) return;
  cacheState.lastGood.delete(key);
  cacheState.lastGoodBytes = Math.max(0, cacheState.lastGoodBytes - (prev.bytes || 0));
}

function getLastGood(cacheState, key, now) {
  const entry = cacheState.lastGood.get(key);
  if (!entry) return null;
  if (now - entry.savedAt > MAX_STALE_MS) {
    deleteLastGood(cacheState, key);
    return null;
  }
  return entry;
}

function setLastGood(cacheState, key, entry, now) {
  deleteLastGood(cacheState, key);
  if (now - entry.savedAt > MAX_STALE_MS) return;
  const bytes = entry.bytes !== undefined ? entry.bytes : te.encode(entry.body).byteLength;
  if (bytes > MAX_CACHE_BYTES) return;
  for (const [k, v] of cacheState.lastGood) {
    if (now - v.savedAt > MAX_STALE_MS) deleteLastGood(cacheState, k);
  }
  while (cacheState.lastGood.size > 0 && (cacheState.lastGood.size >= MAX_CACHE_ENTRIES || cacheState.lastGoodBytes + bytes > MAX_CACHE_BYTES)) {
    deleteLastGood(cacheState, cacheState.lastGood.keys().next().value);
  }
  const stored = entry.bytes === bytes ? entry : { ...entry, bytes };
  cacheState.lastGood.set(key, stored);
  cacheState.lastGoodBytes += bytes;
}

function getRetryAt(cacheState, key, now) {
  const deadline = cacheState.retryAt.get(key);
  if (deadline === undefined) return 0;
  if (now >= deadline) {
    cacheState.retryAt.delete(key);
    return 0;
  }
  return deadline;
}

function setRetryAt(cacheState, key, deadline, now) {
  cacheState.retryAt.delete(key);
  for (const [k, v] of cacheState.retryAt) {
    if (now >= v) cacheState.retryAt.delete(k);
  }
  while (cacheState.retryAt.size >= MAX_RETRY_ENTRIES) {
    cacheState.retryAt.delete(cacheState.retryAt.keys().next().value);
  }
  cacheState.retryAt.set(key, deadline);
}

async function runFetchAction(action, env, ctx, bodyText, runtime) {
  const h = pairsToHeaders(action.headers);
  const bearerEnv = h.get("x-bw-bearer-env");
  const authTtlRaw = h.get("x-bw-auth-ttl");
  const timeoutRaw = h.get("x-bw-timeout-ms");
  const includeMeta = h.get("x-bw-include-meta") === "1";
  const cachePublic = h.get("x-bw-cache-public") === "1";
  const useSwr = h.get("x-bw-swr") === "1";
  h.delete("x-bw-bearer-env");
  h.delete("x-bw-auth-ttl");
  h.delete("x-bw-timeout-ms");
  h.delete("x-bw-include-meta");
  h.delete("x-bw-cache-public");
  h.delete("x-bw-swr");

  let usedBearer = false;
  if (bearerEnv && env && typeof env[bearerEnv] === "string" && env[bearerEnv].length > 0 && action.url.startsWith("https://")) {
    h.set("authorization", `Bearer ${env[bearerEnv]}`);
    usedBearer = true;
  }
  let ttl = action.cacheTtl;
  if (usedBearer && authTtlRaw !== null && authTtlRaw !== "") {
    const parsed = Number(authTtlRaw);
    if (Number.isFinite(parsed) && parsed >= 0) ttl = Math.floor(parsed);
  }
  const timeoutMs = Math.min(positiveLimit(timeoutRaw, DEFAULT_FETCH_TIMEOUT_MS), MAX_TIMEOUT_MS);
  const makeSignal = () => (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
    ? AbortSignal.timeout(timeoutMs)
    : undefined);
  const maxFetchBytes = runtime.maxFetchBytes;
  const formatBody = (status, body, savedAt) => {
    if (includeMeta && (status === 200 || status === 203)) {
      const iso = new Date(savedAt || Date.now()).toISOString();
      return { status, body: `${iso}\n${body}` };
    }
    return { status, body };
  };

  const hasBody = action.method !== "GET" && action.method !== "HEAD";
  if (!(action.method === "GET" && ttl > 0)) {
    try {
      const res = await fetch(action.url, {
        method: action.method,
        headers: h,
        body: hasBody ? bodyText : undefined,
        redirect: "manual",
        signal: makeSignal(),
      });
      const skipBody = action.method === "HEAD" || res.status === 204 || res.status === 304;
      const text = skipBody ? "" : await readBoundedText(res, maxFetchBytes);
      return formatBody(res.status, text, Date.now());
    } catch (e) {
      if (e instanceof BodyTooLargeError) return { status: 502, body: "upstream response too large" };
      return { status: 0, body: String((e && e.message) || e) };
    }
  }

  const cacheState = runtime.cacheState;
  const canon = canonicalHeaders(h);
  const cacheKey = canon ? `${action.url}\n${canon}` : action.url;
  const hasScopedHeader = SCOPED_REQUEST_HEADERS.some((name) => h.has(name));
  const allowSharedCache = !hasScopedHeader || cachePublic;
  const cache = allowSharedCache && typeof caches !== "undefined" && caches && caches.default && typeof caches.default.match === "function"
    ? caches.default
    : null;
  const reqKey = cache ? new Request(await makeCacheUrl(action.url, canon), { method: "GET" }) : null;
  const now = Date.now();
  const ttlMs = ttl * 1000;

  let entry = getLastGood(cacheState, cacheKey, now);
  if (!entry && cache) {
    try {
      const hit = await cache.match(reqKey);
      if (hit) {
        const savedRaw = hit.headers && typeof hit.headers.get === "function" ? hit.headers.get("x-bw-saved-at") : null;
        const parsedSaved = savedRaw ? (Number.isFinite(Number(savedRaw)) ? Number(savedRaw) : Date.parse(savedRaw)) : now;
        const savedAt = Number.isFinite(parsedSaved) ? parsedSaved : now;
        if (now - savedAt <= MAX_STALE_MS) {
          const body = await readBoundedText(hit, maxFetchBytes);
          const etag = (hit.headers && typeof hit.headers.get === "function" && hit.headers.get("x-bw-etag")) || "";
          const contentType = (hit.headers && typeof hit.headers.get === "function" && hit.headers.get("content-type")) || "text/plain; charset=utf-8";
          entry = { body, savedAt, etag, contentType };
          setLastGood(cacheState, cacheKey, entry, now);
        }
      }
    } catch {
      // Cache lookup failures fall through to the network.
    }
  }

  if (entry && now - entry.savedAt < ttlMs) {
    return formatBody(200, entry.body, entry.savedAt);
  }

  const storeEntry = async (next) => {
    setLastGood(cacheState, cacheKey, next, next.savedAt);
    cacheState.retryAt.delete(cacheKey);
    if (cache && typeof cache.put === "function") {
      const ch = {
        "content-type": next.contentType || "text/plain; charset=utf-8",
        "cache-control": `public, max-age=${CACHE_STORE_MAX_AGE}`,
        "x-bw-saved-at": String(next.savedAt),
      };
      if (next.etag) ch["x-bw-etag"] = next.etag;
      const put = Promise.resolve(cache.put(reqKey, new Response(next.body, { status: 200, headers: ch }))).catch(() => {});
      if (ctx && typeof ctx.waitUntil === "function") ctx.waitUntil(put);
      else await put;
    }
  };

  const commitEntry = async (next, resHeaders) => {
    const policy = responseCachePolicy(resHeaders);
    if (policy.store) {
      await storeEntry(next);
      return;
    }
    cacheState.retryAt.delete(cacheKey);
    if (policy.noStore) {
      deleteLastGood(cacheState, cacheKey);
      if (cache && typeof cache.delete === "function") {
        const del = Promise.resolve(cache.delete(reqKey)).catch(() => {});
        if (ctx && typeof ctx.waitUntil === "function") ctx.waitUntil(del);
        else await del;
      }
    }
  };

  const refresh = (prev) => {
    const existing = cacheState.inflight.get(cacheKey);
    if (existing) return existing;
    let p;
    p = (async () => {
      try {
        const reqHeaders = new Headers(h);
        if (prev && prev.etag && !reqHeaders.has("if-none-match")) {
          reqHeaders.set("if-none-match", prev.etag);
        }
        const res = await fetch(action.url, {
          method: "GET",
          headers: reqHeaders,
          redirect: "manual",
          signal: makeSignal(),
        });
        if (res.status === 304 && prev) {
          const next = {
            body: prev.body,
            savedAt: Date.now(),
            etag: (res.headers && typeof res.headers.get === "function" && res.headers.get("etag")) || prev.etag,
            contentType: prev.contentType,
          };
          await commitEntry(next, res.headers);
          return { ok: true, entry: next };
        }
        const skipBody = res.status === 204 || res.status === 304;
        const text = skipBody ? "" : await readBoundedText(res, maxFetchBytes);
        if (res.status === 200) {
          const next = {
            body: text,
            savedAt: Date.now(),
            etag: (res.headers && typeof res.headers.get === "function" && res.headers.get("etag")) || "",
            contentType: (res.headers && typeof res.headers.get === "function" && res.headers.get("content-type")) || "text/plain; charset=utf-8",
          };
          await commitEntry(next, res.headers);
          return { ok: true, entry: next };
        }
        if (res.ok) {
          return { ok: false, passthrough: true, status: res.status, body: text };
        }
        const errNow = Date.now();
        setRetryAt(cacheState, cacheKey, errNow + RETRY_BACKOFF_MS, errNow);
        return { ok: false, status: res.status, body: text };
      } catch (e) {
        const errNow = Date.now();
        setRetryAt(cacheState, cacheKey, errNow + RETRY_BACKOFF_MS, errNow);
        if (e instanceof BodyTooLargeError) return { ok: false, status: 502, body: "upstream response too large" };
        return { ok: false, status: 0, body: String((e && e.message) || e) };
      }
    })();
    cacheState.inflight.set(cacheKey, p);
    p.finally(() => {
      if (cacheState.inflight.get(cacheKey) === p) cacheState.inflight.delete(cacheKey);
    }).catch(() => {});
    if (ctx && typeof ctx.waitUntil === "function") ctx.waitUntil(p.catch(() => {}));
    return p;
  };

  if (entry) {
    if (!useSwr) {
      const r = await refresh(entry);
      if (r.ok) return formatBody(200, r.entry.body, r.entry.savedAt);
      return formatBody(r.status, r.body, Date.now());
    }
    if (getRetryAt(cacheState, cacheKey, now) === 0) {
      if (ctx && typeof ctx.waitUntil === "function") {
        refresh(entry);
        return formatBody(203, entry.body, entry.savedAt);
      }
      const r = await refresh(entry);
      if (r.ok) return formatBody(200, r.entry.body, r.entry.savedAt);
      if (r.passthrough) return formatBody(r.status, r.body, Date.now());
    }
    return formatBody(203, entry.body, entry.savedAt);
  }

  if (useSwr && getRetryAt(cacheState, cacheKey, now) > 0) {
    return { status: 503, body: "retry backoff" };
  }
  const r = await refresh(null);
  if (r.ok) return formatBody(200, r.entry.body, r.entry.savedAt);
  if (r.passthrough) return formatBody(r.status, r.body, Date.now());
  if (useSwr) {
    const fallback = getLastGood(cacheState, cacheKey, Date.now());
    if (fallback) return formatBody(203, fallback.body, fallback.savedAt);
  }
  return formatBody(r.status, r.body, Date.now());
}

// Instances whose export threw (trapped) are retired and must never be re-entered
// (including blood_free or bw_http_close in finally blocks).
const retiredExports = new WeakSet();

function callWasm(ex, fn) {
  if (retiredExports.has(ex)) throw new Error("blood-worker: WASM instance retired after trap");
  try {
    return fn();
  } catch (err) {
    retiredExports.add(ex);
    throw err;
  }
}

function wasmAlloc(ex, cap) {
  if (!Number.isSafeInteger(cap) || cap <= 0) throw new WasmAllocError();
  const ptr = callWasm(ex, () => ex.blood_alloc(cap, 16) >>> 0);
  if (ptr === 0) throw new WasmAllocError();
  if (!ex.memory || ptr + cap > ex.memory.buffer.byteLength) throw new WasmAllocError();
  return ptr;
}

function alloc(ex, bytes) {
  const cap = Math.max(bytes.byteLength, 1);
  const ptr = wasmAlloc(ex, cap);
  if (bytes.byteLength > 0) new Uint8Array(ex.memory.buffer, ptr, bytes.byteLength).set(bytes);
  return { ptr, cap, len: bytes.byteLength };
}

function free(ex, b) {
  if (b && b.ptr) {
    const ptr = b.ptr;
    b.ptr = 0;
    if (!retiredExports.has(ex)) callWasm(ex, () => ex.blood_free(ptr, b.cap));
  }
}

function callOut(ex, fn) {
  let cap = 8192;
  let ptr = 0;
  try {
    ptr = wasmAlloc(ex, cap);
    let need = callWasm(ex, () => fn(ptr, cap) >>> 0);
    while (need > cap) {
      const prev = ptr;
      ptr = 0;
      callWasm(ex, () => ex.blood_free(prev, cap));
      cap = Math.max(need, cap * 2);
      ptr = wasmAlloc(ex, cap);
      need = callWasm(ex, () => fn(ptr, cap) >>> 0);
    }
    return new Uint8Array(ex.memory.buffer, ptr, need).slice();
  } finally {
    if (ptr && !retiredExports.has(ex)) callWasm(ex, () => ex.blood_free(ptr, cap));
  }
}

function callResume(ex, handle, reqId, status, bodyBytes) {
  const body = alloc(ex, bodyBytes);
  let cap = 8192;
  let ptr = 0;
  try {
    ptr = wasmAlloc(ex, cap);
    let need = callWasm(ex, () => ex.bw_http_resume(handle, reqId, status, body.ptr, body.len, ptr, cap) >>> 0);
    while (need > cap) {
      const prev = ptr;
      ptr = 0;
      callWasm(ex, () => ex.blood_free(prev, cap));
      cap = Math.max(need, cap * 2);
      ptr = wasmAlloc(ex, cap);
      need = callWasm(ex, () => (ex.bw_http_flush
        ? ex.bw_http_flush(handle, ptr, cap) >>> 0
        : ex.bw_http_resume(handle, reqId, status, body.ptr, body.len, ptr, cap) >>> 0));
    }
    return new Uint8Array(ex.memory.buffer, ptr, need).slice();
  } finally {
    if (ptr && !retiredExports.has(ex)) callWasm(ex, () => ex.blood_free(ptr, cap));
    free(ex, body);
  }
}

function closeHandle(ex, handle) {
  if (!retiredExports.has(ex) && typeof ex.bw_http_close === "function") {
    callWasm(ex, () => ex.bw_http_close(handle));
  }
}

// Runs FETCH steps until the handler returns an action the caller has to act on.
async function settle(ex, handle, bytes, env, ctx, bodyText, runtime) {
  for (let step = 0; step < MAX_STEPS; step++) {
    const action = decodeWorkerAction(bytes);
    if (action.kind !== "FETCH") return action;
    const res = await runFetchAction(action, env, ctx, bodyText, runtime);
    bytes = callResume(ex, handle, action.reqId, res.status, te.encode(res.body));
  }
  throw new Error("blood-worker: too many fetch steps");
}

// Pulls one chunk per STREAM step. The handle stays open until the handler ends the stream with a
// REPLY, a step fails, or the client disconnects.
function streamBody(ex, handle, first, env, ctx, bodyText, runtime) {
  const none = new Uint8Array(0);
  let action = first;
  let open = true;
  let wake = null;
  const close = () => {
    if (!open) return;
    open = false;
    closeHandle(ex, handle);
  };
  const toBytes = (body) => (typeof body === "string" ? te.encode(body) : body);
  return new ReadableStream({
    start(ctl) {
      const chunk = toBytes(first.body);
      if (chunk.byteLength > 0) ctl.enqueue(chunk);
    },
    async pull(ctl) {
      try {
        // An empty chunk enqueues nothing, and the stream only pulls again after an enqueue.
        for (;;) {
          await new Promise((resolve) => { wake = resolve; setTimeout(resolve, action.delayMs); });
          if (!open) return;
          action = await settle(ex, handle, callResume(ex, handle, action.reqId, 200, none), env, ctx, bodyText, runtime);
          if (!open) return;
          if (action.kind !== "STREAM" && action.kind !== "REPLY") {
            throw new Error(`blood-worker: ${action.kind} cannot follow STREAM`);
          }
          const chunk = toBytes(action.body);
          if (chunk.byteLength > 0) ctl.enqueue(chunk);
          if (action.kind === "REPLY") {
            close();
            ctl.close();
            return;
          }
          if (chunk.byteLength > 0) return;
        }
      } catch (e) {
        if (!open) return;
        close();
        throw e;
      }
    },
    cancel() {
      close();
      wake?.();
    },
  }, { highWaterMark: 0 });
}

async function invoke(ex, inBuf, env, ctx, bodyText, runtime) {
  if (typeof ex.bw_http_start === "function" && typeof ex.bw_http_resume === "function") {
    let handle;
    try {
      handle = callWasm(ex, () => ex.bw_http_start(inBuf.ptr, inBuf.len));
    } finally {
      free(ex, inBuf);
    }
    let streaming = false;
    try {
      const action = await settle(ex, handle, callResume(ex, handle, 0, 0, new Uint8Array(0)), env, ctx, bodyText, runtime);
      if (action.kind === "STREAM") {
        action.stream = streamBody(ex, handle, action, env, ctx, bodyText, runtime);
        streaming = true;
      }
      return action;
    } finally {
      if (!streaming) closeHandle(ex, handle);
    }
  }
  if (typeof ex.bw_http_handle === "function") {
    let out;
    try {
      out = callOut(ex, (ptr, cap) => ex.bw_http_handle(inBuf.ptr, inBuf.len, ptr, cap));
    } finally {
      free(ex, inBuf);
    }
    return decodeWorkerAction(out);
  }
  free(ex, inBuf);
  throw new Error("blood-worker: missing bw_http_handle or bw_http_start/bw_http_resume");
}

async function materialize(action, request, env, bodyText) {
  if (action.kind === "REPLY") {
    const h = pairsToHeaders(action.headers);
    const noBody = request.method === "HEAD" || action.status === 204 || action.status === 205 || action.status === 304 || action.status < 200;
    return new Response(noBody ? null : action.body, { status: action.status, headers: h });
  }
  if (action.kind === "STREAM") {
    if (!action.stream) throw new Error("blood-worker: STREAM needs bw_http_start and bw_http_resume");
    return new Response(action.stream, { status: action.status, headers: pairsToHeaders(action.headers) });
  }
  if (action.kind === "REDIRECT") {
    return new Response(null, { status: action.status, headers: { location: action.location } });
  }
  if (action.kind === "PROXY") {
    const h = pairsToHeaders(action.headers);
    const hasBody = action.method !== "GET" && action.method !== "HEAD";
    const up = await fetch(action.url, { method: action.method, headers: h, body: hasBody ? bodyText : undefined });
    if (!up.ok) return new Response("bad gateway", { status: 502 });
    return new Response(up.body, { status: up.status, headers: pairsToHeaders(action.respHeaders) });
  }
  if (action.kind === "ASSET") {
    if (!env.ASSETS || typeof env.ASSETS.fetch !== "function") return new Response("not found", { status: 404 });
    const assetReq = request.method !== "GET" && request.method !== "HEAD"
      ? new Request(request.url, { method: request.method, headers: request.headers, body: bodyText })
      : request;
    const res = await env.ASSETS.fetch(assetReq);
    return applyAssetResponse(res, new URL(request.url), action.headers, action.cacheImmutableIfV, action.noindex);
  }
  throw new Error(`blood-worker: unresolved action ${action.kind}`);
}

function applyAssetResponse(res, u, headers, cacheImmutableIfV, noindex) {
  const h = pairsToHeaders(headers, new Headers(res.headers), false);
  const ct = (h.get("content-type") || "").toLowerCase();
  if (!h.has("cache-control")) {
    const immutable = cacheImmutableIfV
      && (u.pathname.startsWith("/assets/") || u.pathname.startsWith("/fonts/") || u.searchParams.has("v"));
    if (immutable) h.set("cache-control", "public, max-age=31536000, immutable");
    else if (ct.startsWith("text/html") || u.pathname.endsWith("/") || u.pathname.endsWith(".html")) {
      h.set("cache-control", "max-age=0, must-revalidate");
    }
  }
  if (noindex) h.set("x-robots-tag", "noindex, nofollow");
  return new Response(res.body, { status: res.status, headers: h });
}

// --- BWW2 (web.worker v2) binary step-based runner ---
// Matches pkg/web/worker_v2.blood and pkg/web/worker_v2_codec.blood.

const tdKeepBom = new TextDecoder("utf-8", { ignoreBOM: true });
const tdFatal = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
const EMPTY_U8 = new Uint8Array(0);
const BWW2_MAGIC = 0x32575742;
const BWW2_VERSION = 2;
const MSG_FETCH = 1;
const MSG_SCHEDULED = 2;
const MSG_STEP = 3;
const MSG_OUTCOME = 4;
const WK_INIT = 0;
const WK_FETCH = 1;
const WK_SCHEDULED = 2;
const WK_RESUME = 3;
const WK_CLOSE = 4;
const WK_READ = 5;
const DEFAULT_V2_MAX_STEPS = 64;
const DEFAULT_V2_MAX_SCHEDULED_STEPS = 256;
const MAX_SAFE_BI = 9007199254740991n;
const MIN_SAFE_BI = -9007199254740991n;
const RANGE_SIMPLE_RE = /^bytes=(\d+-\d*|-[1-9]\d*)$/;
const B64URL_RE = /^[A-Za-z0-9_-]+$/;
const DIGITS_RE = /^\d+$/;

const MAX_JWKS_ENTRIES = 64;
const MAX_JWKS_BYTES = 256 * 1024;
const JWKS_TIMEOUT_MS = 5000;

const v2States = new WeakMap();
const jwksCache = new Map();
const jwksInflight = new Map();

function bytesToHex(bytes) {
  let out = "";
  for (let i = 0; i < bytes.length; i++) out += bytes[i].toString(16).padStart(2, "0");
  return out;
}

function errMsg(e) {
  return String((e && e.message) || e);
}

function parseContentLength(msg) {
  const cl = msg && msg.headers && typeof msg.headers.get === "function"
    ? msg.headers.get("content-length")
    : null;
  if (typeof cl !== "string") return null;
  const s = cl.trim();
  return DIGITS_RE.test(s) ? BigInt(s) : null;
}

function cancelBody(body) {
  if (body && typeof body.cancel === "function") {
    try { Promise.resolve(body.cancel()).catch(() => {}); } catch {}
  }
}

function wrapFixedLength(stream, size) {
  if (stream && typeof FixedLengthStream === "function" && Number.isSafeInteger(size) && size >= 0 && typeof stream.pipeTo === "function") {
    const fls = new FixedLengthStream(size);
    Promise.resolve(stream.pipeTo(fls.writable)).catch(() => {});
    return fls.readable;
  }
  return stream;
}

async function readBoundedBytes(bodyOrMsg, maxBytes) {
  if (!bodyOrMsg) return EMPTY_U8;
  checkContentLength(bodyOrMsg, maxBytes);
  const stream = typeof bodyOrMsg.getReader === "function"
    ? bodyOrMsg
    : (bodyOrMsg.body && typeof bodyOrMsg.body.getReader === "function" ? bodyOrMsg.body : null);
  if (stream) {
    const reader = stream.getReader();
    const chunks = [];
    let total = 0;
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        if (!value || value.byteLength === 0) continue;
        total += value.byteLength;
        if (total > maxBytes) {
          try { Promise.resolve(reader.cancel()).catch(() => {}); } catch {}
          throw new BodyTooLargeError();
        }
        chunks.push(value instanceof Uint8Array ? value : new Uint8Array(value));
      }
    } finally {
      try { reader.releaseLock(); } catch {}
    }
    if (total === 0) return EMPTY_U8;
    if (chunks.length === 1) return chunks[0];
    const buf = new Uint8Array(total);
    let off = 0;
    for (const ch of chunks) {
      buf.set(ch, off);
      off += ch.byteLength;
    }
    return buf;
  }
  if (typeof bodyOrMsg.arrayBuffer === "function") {
    const ab = await bodyOrMsg.arrayBuffer();
    if (ab.byteLength > maxBytes) throw new BodyTooLargeError();
    return new Uint8Array(ab);
  }
  return EMPTY_U8;
}

class BinWriter {
  constructor(cap = 256) {
    this.buf = new Uint8Array(cap);
    this.dv = new DataView(this.buf.buffer);
    this.pos = 0;
  }
  grow(n) {
    const need = this.pos + n;
    if (need <= this.buf.byteLength) return;
    let cap = this.buf.byteLength * 2;
    while (cap < need) cap *= 2;
    const next = new Uint8Array(cap);
    next.set(this.buf.subarray(0, this.pos));
    this.buf = next;
    this.dv = new DataView(next.buffer);
  }
  u8(v) { this.grow(1); this.buf[this.pos++] = v & 0xff; }
  bool(v) { this.u8(v ? 1 : 0); }
  u16(v) { this.grow(2); this.dv.setUint16(this.pos, v, true); this.pos += 2; }
  u32(v) { this.grow(4); this.dv.setUint32(this.pos, v >>> 0, true); this.pos += 4; }
  u64(v) { this.grow(8); this.dv.setBigUint64(this.pos, typeof v === "bigint" ? v : BigInt(v), true); this.pos += 8; }
  i64(v) { this.grow(8); this.dv.setBigInt64(this.pos, typeof v === "bigint" ? v : BigInt(v), true); this.pos += 8; }
  bytes(b) {
    const u = b || EMPTY_U8;
    this.u32(u.byteLength);
    if (u.byteLength > 0) {
      this.grow(u.byteLength);
      this.buf.set(u, this.pos);
      this.pos += u.byteLength;
    }
  }
  str(s) { this.bytes(s ? te.encode(String(s)) : EMPTY_U8); }
  optStr(s) { if (s === null || s === undefined) this.u8(0); else { this.u8(1); this.str(s); } }
  pairs(ps) {
    this.u32(ps.length);
    for (let i = 0; i < ps.length; i++) { this.str(ps[i][0]); this.str(ps[i][1]); }
  }
  strs(xs) {
    this.u32(xs.length);
    for (let i = 0; i < xs.length; i++) this.str(xs[i]);
  }
  head(kind) { this.u32(BWW2_MAGIC); this.u16(BWW2_VERSION); this.u8(kind); this.u8(0); }
  finish() { return this.buf.subarray(0, this.pos); }
}

class BinReader {
  constructor(bytes) {
    this.buf = bytes;
    this.dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    this.pos = 0;
  }
  need(n) {
    if (this.pos + n > this.buf.byteLength) throw new Error("blood-worker: truncated BWW2 frame");
  }
  u8() { this.need(1); return this.buf[this.pos++]; }
  bool() {
    const b = this.u8();
    if (b === 0) return false;
    if (b === 1) return true;
    throw new Error(`blood-worker: bad BWW2 bool ${b}`);
  }
  u16() { this.need(2); const v = this.dv.getUint16(this.pos, true); this.pos += 2; return v; }
  u32() { this.need(4); const v = this.dv.getUint32(this.pos, true); this.pos += 4; return v; }
  u64() { this.need(8); const v = this.dv.getBigUint64(this.pos, true); this.pos += 8; return v; }
  i64() { this.need(8); const v = this.dv.getBigInt64(this.pos, true); this.pos += 8; return v; }
  f64() { this.need(8); const v = this.dv.getFloat64(this.pos, true); this.pos += 8; return v; }
  bytes() {
    const n = this.u32();
    this.need(n);
    const out = this.buf.slice(this.pos, this.pos + n);
    this.pos += n;
    return out;
  }
  str() {
    const n = this.u32();
    this.need(n);
    const s = n === 0 ? "" : tdKeepBom.decode(this.buf.subarray(this.pos, this.pos + n));
    this.pos += n;
    return s;
  }
  pairs() {
    const n = this.u32();
    const out = [];
    for (let i = 0; i < n; i++) out.push([this.str(), this.str()]);
    return out;
  }
  strs() {
    const n = this.u32();
    const out = [];
    for (let i = 0; i < n; i++) out.push(this.str());
    return out;
  }
}

function randomSeed() {
  const s = new BigUint64Array(2);
  crypto.getRandomValues(s);
  return s;
}

function collectEnvPairs(env, envKeys) {
  const out = [];
  if (!env || !Array.isArray(envKeys)) return out;
  for (let i = 0; i < envKeys.length; i++) {
    const k = envKeys[i];
    if (typeof k === "string" && typeof env[k] === "string") out.push([k, env[k]]);
  }
  return out;
}

function collectHeaders(headers) {
  const out = [];
  if (!headers) return out;
  if (typeof headers.getSetCookie === "function") {
    const sc = headers.getSetCookie();
    if (typeof headers.forEach === "function") {
      headers.forEach((v, k) => { if (k.toLowerCase() !== "set-cookie") out.push([k, v]); });
    }
    if (Array.isArray(sc)) for (const v of sc) out.push(["set-cookie", v]);
    return out;
  }
  if (typeof headers.forEach === "function") headers.forEach((v, k) => out.push([k, v]));
  return out;
}

function encodeFetchEvent(request, env, envKeys) {
  const method = String(request.method || "GET").toUpperCase();
  const url = String(request.url || "");
  let host = "";
  let path = "/";
  let query = "";
  try {
    const u = new URL(url);
    host = u.hostname;
    path = u.pathname || "/";
    query = (u.search || "").replace(/^\?/, "");
  } catch {}
  const hasBody = method !== "GET" && method !== "HEAD" && request.body !== null && request.body !== undefined;
  const cl = parseContentLength(request);
  let cfJson = "";
  if (request.cf) {
    try { cfJson = JSON.stringify(request.cf) || ""; } catch { cfJson = ""; }
  }
  const seed = randomSeed();
  const w = new BinWriter(512);
  w.head(MSG_FETCH);
  w.str(method);
  w.str(url);
  w.str(host);
  w.str(path);
  w.str(query);
  w.pairs(collectHeaders(request.headers));
  w.bool(hasBody);
  if (cl === null) w.u8(0); else { w.u8(1); w.u64(cl); }
  w.i64(Date.now());
  w.u64(seed[0]);
  w.u64(seed[1]);
  w.str(cfJson);
  w.pairs(collectEnvPairs(env, envKeys));
  return w.finish();
}

function encodeScheduledEvent(controller, env, envKeys) {
  const cron = controller && typeof controller.cron === "string" ? controller.cron : "";
  const schedRaw = controller && Number.isFinite(Number(controller.scheduledTime))
    ? Math.trunc(Number(controller.scheduledTime))
    : Date.now();
  const seed = randomSeed();
  const w = new BinWriter(128);
  w.head(MSG_SCHEDULED);
  w.str(cron);
  w.i64(schedRaw);
  w.i64(Date.now());
  w.u64(seed[0]);
  w.u64(seed[1]);
  w.pairs(collectEnvPairs(env, envKeys));
  return w.finish();
}

function readD1Stmt(r) {
  const sql = r.str();
  const n = r.u32();
  const params = [];
  for (let i = 0; i < n; i++) {
    const t = r.u8();
    if (t === 0) params.push(null);
    else if (t === 1) {
      // D1 binds JS numbers; preserve precision outside IEEE-754 safe-integer range as decimal string.
      const v = r.i64();
      params.push(v >= MIN_SAFE_BI && v <= MAX_SAFE_BI ? Number(v) : v.toString());
    } else if (t === 2) params.push(r.f64());
    else if (t === 3) params.push(r.str());
    else if (t === 4) params.push(r.bytes().slice());
    else throw new Error(`blood-worker: bad D1Value tag ${t}`);
  }
  const mode = r.u8();
  if (mode > 2) throw new Error(`blood-worker: bad D1Mode ${mode}`);
  return { sql, params, mode };
}

function readR2PutOpts(r) {
  return {
    contentType: r.str(),
    cacheControl: r.str(),
    contentDisposition: r.str(),
    custom: r.pairs(),
    etagMatches: r.str(),
    etagDoesNotMatch: r.str(),
  };
}

function decodeStep(bytes) {
  const r = new BinReader(bytes);
  const magic = r.u32();
  const ver = r.u16();
  const kind = r.u8();
  r.u8(); // flags
  if (magic !== BWW2_MAGIC || ver !== BWW2_VERSION || kind !== MSG_STEP) {
    throw new Error("blood-worker: invalid BWW2 step header");
  }
  const ec = r.u32();
  const effects = [];
  for (let i = 0; i < ec; i++) {
    const et = r.u8();
    if (et === 1) effects.push({ tag: 1, level: r.u8(), message: r.str() });
    else if (et === 2) effects.push({ tag: 2, binding: r.str(), recordsJson: r.strs() });
    else throw new Error(`blood-worker: bad Effect tag ${et}`);
  }
  const kt = r.u8();
  if (kt === 0) {
    const t = r.u8();
    let call;
    switch (t) {
      case 1: call = { t, maxBytes: r.u32() }; break;
      case 2: call = { t, maxBytes: r.u64() }; break;
      case 3: call = { t, names: r.strs() }; break;
      case 4: call = { t, method: r.str(), url: r.str(), headers: r.pairs(), body: r.bytes(), timeoutMs: r.u32(), maxBytes: r.u32(), cacheTtlS: r.u32() }; break;
      case 5: call = { t, ms: r.u32() }; break;
      case 6: case 7: call = { t }; break;
      case 8: call = { t, binding: r.str(), stmt: readD1Stmt(r) }; break;
      case 9: {
        const binding = r.str();
        const n = r.u32();
        const stmts = [];
        for (let i = 0; i < n; i++) stmts.push(readD1Stmt(r));
        call = { t, binding, stmts };
        break;
      }
      case 10: call = { t, binding: r.str(), key: r.str(), maxBytes: r.u32() }; break;
      case 11: case 16: call = { t, binding: r.str(), key: r.str() }; break;
      case 12: call = { t, binding: r.str(), key: r.str(), body: r.bytes(), options: readR2PutOpts(r) }; break;
      case 13: call = { t, binding: r.str(), key: r.str(), maxBytes: r.u64(), options: readR2PutOpts(r) }; break;
      case 14: call = { t, binding: r.str(), key: r.str(), handle: r.u32(), options: readR2PutOpts(r) }; break;
      case 15: call = { t, binding: r.str(), srcKey: r.str(), dstKey: r.str(), options: readR2PutOpts(r) }; break;
      case 17: call = { t, binding: r.str(), keys: r.strs() }; break;
      case 18: call = { t, binding: r.str(), prefix: r.str(), cursor: r.str(), limit: r.u32(), delimiter: r.str() }; break;
      case 19: call = { t, binding: r.str(), key: r.str(), options: readR2PutOpts(r) }; break;
      case 20: call = { t, binding: r.str(), key: r.str(), uploadId: r.str(), partNumber: r.u32(), maxBytes: r.u64() }; break;
      case 21: {
        const binding = r.str();
        const key = r.str();
        const uploadId = r.str();
        const n = r.u32();
        const parts = [];
        for (let i = 0; i < n; i++) parts.push({ partNumber: r.u32(), etag: r.str() });
        call = { t, binding, key, uploadId, parts };
        break;
      }
      case 22: call = { t, binding: r.str(), key: r.str(), uploadId: r.str() }; break;
      case 23: call = { t, binding: r.str(), recordsJson: r.strs() }; break;
      case 24: call = {
        t, token: r.str(), jwksUrl: r.str(), issuer: r.str(), audience: r.str(),
        skewS: r.u32(), maxLifetimeS: r.u32(), jwksTtlMs: r.u32(), jwksCooldownMs: r.u32(),
      }; break;
      case 25: call = { t, key: r.bytes(), data: r.bytes() }; break;
      case 26: call = { t, key: r.bytes(), data: r.bytes(), sig: r.bytes() }; break;
      case 27: call = { t, data: r.bytes() }; break;
      case 28: call = { t, name: r.str(), payload: r.bytes() }; break;
      default: throw new Error(`blood-worker: bad Call tag ${t}`);
    }
    return { effects, kind: "call", call };
  }
  if (kt === 1) {
    const t = r.u8();
    let reply;
    switch (t) {
      case 1: reply = { t, status: r.u16(), headers: r.pairs(), body: r.bytes() }; break;
      case 2: reply = { t, pathOverride: r.str(), headers: r.pairs(), cacheImmutableIfV: r.bool(), noindex: r.bool() }; break;
      case 3: reply = { t, url: r.str(), method: r.str(), headers: r.pairs(), respHeaders: r.pairs() }; break;
      case 4: reply = {
        t, binding: r.str(), key: r.str(), headers: r.pairs(),
        forwardRange: r.bool(), forwardConditional: r.bool(),
        cacheKey: r.str(), maxCacheBytes: r.u64(), notFoundStatus: r.u16(),
      }; break;
      case 5: reply = { t, noRetry: r.bool() }; break;
      default: throw new Error(`blood-worker: bad Reply tag ${t}`);
    }
    return { effects, kind: "reply", reply };
  }
  throw new Error(`blood-worker: bad StepKind tag ${kt}`);
}

function writeBodyErr(w, code, msg = "") {
  w.u8(1);
  w.u8(code);
  if (code === 2) w.str(msg);
}

function writeD1Result(w, res) {
  w.bool(res.ok);
  w.u64(res.changes);
  w.i64(res.lastRowId);
  w.str(res.rowsJson);
  w.str(res.error);
}

function writeR2Meta(w, obj) {
  const up = obj.uploaded instanceof Date
    ? obj.uploaded.getTime()
    : (obj.uploaded ? (new Date(obj.uploaded).getTime() || 0) : 0);
  const custom = obj.customMetadata
    ? Object.entries(obj.customMetadata).map(([k, v]) => [String(k), String(v)])
    : [];
  w.str(obj.key || "");
  w.u64(BigInt(obj.size ?? 0));
  w.str(obj.etag || "");
  w.str(obj.httpEtag || "");
  w.i64(BigInt(Math.trunc(up)));
  w.str((obj.httpMetadata && obj.httpMetadata.contentType) || "");
  w.pairs(custom);
}

function outcomeWriter(tag, cap = 128) {
  const w = new BinWriter(cap);
  w.head(MSG_OUTCOME);
  w.u8(tag);
  return w;
}

function outErr(tag, msg) {
  const w = outcomeWriter(tag);
  w.u8(1);
  w.str(msg);
  return w.finish();
}

function outR2Meta(obj) {
  const w = outcomeWriter(10);
  w.u8(0);
  if (!obj) w.u8(0);
  else { w.u8(1); writeR2Meta(w, obj); }
  return w.finish();
}

function outTextOk(s) { const w = outcomeWriter(14); w.u8(0); w.str(s); return w.finish(); }
function outBoolOk(b) { const w = outcomeWriter(15); w.u8(0); w.bool(b); return w.finish(); }
function outBytesOk(b) { const w = outcomeWriter(16, 16 + b.byteLength); w.u8(0); w.bytes(b); return w.finish(); }
function outUnitOk() { const w = outcomeWriter(13); w.u8(0); return w.finish(); }

function makeR2PutOpts(o) {
  const opts = {};
  if (o.contentType || o.cacheControl || o.contentDisposition) {
    const hm = {};
    if (o.contentType) hm.contentType = o.contentType;
    if (o.cacheControl) hm.cacheControl = o.cacheControl;
    if (o.contentDisposition) hm.contentDisposition = o.contentDisposition;
    opts.httpMetadata = hm;
  }
  if (o.custom && o.custom.length > 0) opts.customMetadata = Object.fromEntries(o.custom);
  if (o.etagMatches || o.etagDoesNotMatch) {
    const oi = {};
    if (o.etagMatches) oi.etagMatches = o.etagMatches;
    if (o.etagDoesNotMatch) oi.etagDoesNotMatch = o.etagDoesNotMatch;
    opts.onlyIf = oi;
  }
  return opts;
}

function getBinding(env, name, method, label) {
  const b = env && env[name];
  if (!b || typeof b[method] !== "function") throw new Error(`missing ${label} binding: ${name}`);
  return b;
}

function takeRequestStream(request, reqState, maxBytes) {
  if (!request) return { err: "no_request" };
  if (reqState.bodyUsed || request.bodyUsed) return { err: "already_used" };
  const cl = parseContentLength(request);
  if (maxBytes > 0n && cl !== null && cl > maxBytes) {
    reqState.bodyUsed = true;
    return { err: "too_large" };
  }
  if (!request.body) {
    reqState.bodyUsed = true;
    return { body: EMPTY_U8 };
  }
  if (maxBytes > 0n && cl === null) {
    reqState.bodyUsed = true;
    return { err: "length_required" };
  }
  reqState.bodyUsed = true;
  const body = cl !== null && cl <= MAX_SAFE_BI ? wrapFixedLength(request.body, Number(cl)) : request.body;
  return { body };
}

function b64urlDecode(s) {
  if (!s || !B64URL_RE.test(s) || s.length % 4 === 1) return null;
  const pad = s.length % 4 === 0 ? "" : "=".repeat(4 - (s.length % 4));
  const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/") + pad);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function setJwksEntry(url, entry) {
  jwksCache.delete(url);
  while (jwksCache.size >= MAX_JWKS_ENTRIES) {
    jwksCache.delete(jwksCache.keys().next().value);
  }
  jwksCache.set(url, entry);
}

function fetchJwks(url, nowMs) {
  const existing = jwksInflight.get(url);
  if (existing) return existing;
  const prev = jwksCache.get(url);
  if (prev && Array.isArray(prev.rawKeys)) {
    prev.lastAttemptAt = nowMs;
  } else {
    setJwksEntry(url, { rawKeys: null, keys: null, fetchedAt: 0, lastAttemptAt: nowMs });
  }
  const p = (async () => {
    try {
      const signal = typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
        ? AbortSignal.timeout(JWKS_TIMEOUT_MS)
        : undefined;
      const res = await fetch(url, {
        redirect: "manual",
        signal,
        headers: { accept: "application/json" },
      });
      if (!res || !res.ok) throw new Error(`jwks_http_${res ? res.status : 0}`);
      const raw = await readBoundedBytes(res, MAX_JWKS_BYTES);
      const jwks = JSON.parse(td.decode(raw));
      if (!jwks || !Array.isArray(jwks.keys)) throw new Error("jwks_invalid");
      const doneMs = Date.now();
      const entry = { rawKeys: jwks.keys, keys: new Map(), fetchedAt: doneMs, lastAttemptAt: doneMs };
      setJwksEntry(url, entry);
      return entry;
    } catch (err) {
      const failMs = Date.now();
      const cur = jwksCache.get(url);
      if (cur && Array.isArray(cur.rawKeys)) {
        cur.lastAttemptAt = failMs;
      } else {
        setJwksEntry(url, { rawKeys: null, keys: null, fetchedAt: 0, lastAttemptAt: failMs });
      }
      throw err;
    }
  })();
  jwksInflight.set(url, p);
  p.finally(() => {
    if (jwksInflight.get(url) === p) jwksInflight.delete(url);
  }).catch(() => {});
  return p;
}

async function verifyJwtRs256(o) {
  const parts = o.token.split(".");
  if (parts.length !== 3) return outErr(14, "invalid_token");
  const hBytes = b64urlDecode(parts[0]);
  const pBytes = b64urlDecode(parts[1]);
  const sBytes = b64urlDecode(parts[2]);
  if (!hBytes || !pBytes || !sBytes) return outErr(14, "invalid_base64url");
  let header;
  let claimsText;
  let claims;
  try {
    header = JSON.parse(tdFatal.decode(hBytes));
    claimsText = tdFatal.decode(pBytes);
    claims = JSON.parse(claimsText);
  } catch {
    return outErr(14, "invalid_json");
  }
  if (!header || typeof header !== "object" || Array.isArray(header)) return outErr(14, "invalid_header");
  if (Object.hasOwn(header, "crit")) return outErr(14, "unsupported_crit");
  if (header.alg !== "RS256") return outErr(14, "invalid_alg");
  if (typeof header.kid !== "string" || header.kid.length === 0) return outErr(14, "missing_kid");
  if (!claims || typeof claims !== "object" || Array.isArray(claims)) return outErr(14, "invalid_claims");

  let parsedJwksUrl;
  try { parsedJwksUrl = new URL(o.jwksUrl); } catch { return outErr(14, "invalid_jwks_url"); }
  if (parsedJwksUrl.protocol !== "https:") return outErr(14, "invalid_jwks_url");

  const nowMs = Date.now();
  const hasValidKeys = (e) => Boolean(e && Array.isArray(e.rawKeys));
  const isUsableStale = (e) => hasValidKeys(e) && nowMs - e.fetchedAt <= MAX_STALE_MS;
  const canAttempt = (e) => !e || nowMs - e.lastAttemptAt >= o.jwksCooldownMs;
  let entry = jwksCache.get(o.jwksUrl);
  let attemptedNow = false;
  if (!hasValidKeys(entry) || nowMs - entry.fetchedAt >= o.jwksTtlMs) {
    if (jwksInflight.has(o.jwksUrl) || canAttempt(entry)) {
      attemptedNow = true;
      try {
        entry = await fetchJwks(o.jwksUrl, nowMs);
      } catch (err) {
        const fallback = jwksCache.get(o.jwksUrl);
        if (!isUsableStale(fallback)) throw err;
        entry = fallback;
      }
    } else if (!isUsableStale(entry)) {
      return outErr(14, "jwks_cooldown");
    }
  }
  const findJwk = (e) => e.rawKeys.find((k) =>
    k && k.kid === header.kid && k.kty === "RSA"
    && (k.use === undefined || k.use === "sig")
    && (k.alg === undefined || k.alg === "RS256")
    && (k.key_ops === undefined || (Array.isArray(k.key_ops) && k.key_ops.includes("verify"))));
  let jwk = findJwk(entry);
  if (!jwk && !attemptedNow && (jwksInflight.has(o.jwksUrl) || canAttempt(entry))) {
    try {
      entry = await fetchJwks(o.jwksUrl, nowMs);
      jwk = findJwk(entry);
    } catch (err) {
      const fallback = jwksCache.get(o.jwksUrl);
      if (!isUsableStale(fallback)) throw err;
      entry = fallback;
      jwk = findJwk(entry);
    }
  }
  if (!jwk) return outErr(14, "unknown_kid");
  if (typeof jwk.n !== "string" || typeof jwk.e !== "string") return outErr(14, "invalid_jwk");

  let key = entry.keys.get(header.kid);
  if (!key) {
    key = await crypto.subtle.importKey(
      "jwk",
      { kty: "RSA", n: jwk.n, e: jwk.e, alg: "RS256", ext: true },
      { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" },
      false,
      ["verify"],
    );
    entry.keys.set(header.kid, key);
  }
  const ok = await crypto.subtle.verify(
    { name: "RSASSA-PKCS1-v1_5" },
    key,
    sBytes,
    te.encode(`${parts[0]}.${parts[1]}`),
  );
  if (!ok) return outErr(14, "invalid_signature");

  const nowSec = nowMs / 1000;
  const skew = o.skewS;
  if (claims.iss !== o.issuer) return outErr(14, "invalid_issuer");
  const audOk = typeof claims.aud === "string"
    ? claims.aud === o.audience
    : (Array.isArray(claims.aud) && claims.aud.every((a) => typeof a === "string") && claims.aud.includes(o.audience));
  if (!audOk) return outErr(14, "invalid_audience");
  if (typeof claims.exp !== "number" || !Number.isFinite(claims.exp)) return outErr(14, "missing_exp");
  if (claims.exp + skew < nowSec) return outErr(14, "token_expired");
  if (typeof claims.iat !== "number" || !Number.isFinite(claims.iat)) return outErr(14, "missing_iat");
  if (claims.iat - skew > nowSec) return outErr(14, "invalid_iat");
  if (claims.nbf !== undefined) {
    if (typeof claims.nbf !== "number" || !Number.isFinite(claims.nbf)) return outErr(14, "invalid_nbf");
    if (claims.nbf - skew > nowSec) return outErr(14, "token_not_yet_valid");
  }
  if (o.maxLifetimeS > 0 && claims.exp - claims.iat > o.maxLifetimeS) {
    return outErr(14, "token_lifetime_exceeded");
  }
  return outTextOk(claimsText);
}

function runEffects(effects, env, ctx) {
  for (let i = 0; i < effects.length; i++) {
    const ef = effects[i];
    if (ef.tag === 1) {
      if (ef.level === 1) console.warn(ef.message);
      else if (ef.level === 2) console.error(ef.message);
      else console.log(ef.message);
    } else if (ef.tag === 2) {
      const pipe = env && env[ef.binding];
      if (!pipe || typeof pipe.send !== "function") continue;
      const p = Promise.resolve().then(() => {
        const recs = ef.recordsJson.map((s) => JSON.parse(s));
        return pipe.send(recs);
      }).catch((e) => console.error(`blood-worker: pipeline ${ef.binding} send failed:`, e));
      if (ctx && typeof ctx.waitUntil === "function") ctx.waitUntil(p);
    }
  }
}

function d1Meta(res, rowsJson) {
  const m = res && res.meta;
  return {
    ok: !res || res.success !== false,
    changes: BigInt(Math.max(0, Math.trunc(Number((m && m.changes) ?? 0) || 0))),
    lastRowId: BigInt(Math.trunc(Number((m && m.last_row_id) ?? 0) || 0)),
    rowsJson,
    error: "",
  };
}

function d1Err(e) {
  return { ok: false, changes: 0n, lastRowId: 0n, rowsJson: "", error: errMsg(e) };
}

function prepareD1(db, s) {
  const ps = db.prepare(s.sql);
  return s.params.length > 0 ? ps.bind(...s.params) : ps;
}

async function execV2Call(call, env, ctx, request, reqState, runtime) {
  switch (call.t) {
    case 1: { // ReadBody
      const w = outcomeWriter(1);
      if (!request) { writeBodyErr(w, 2, "no request"); return w.finish(); }
      if (reqState.bodyUsed || request.bodyUsed) { writeBodyErr(w, 1); return w.finish(); }
      reqState.bodyUsed = true;
      const hasBody = request.method !== "GET" && request.method !== "HEAD" && request.body !== null && request.body !== undefined;
      if (!hasBody) { w.u8(0); w.bytes(EMPTY_U8); return w.finish(); }
      try {
        const data = await readBoundedBytes(request, call.maxBytes);
        w.u8(0); w.bytes(data);
      } catch (e) {
        if (e instanceof BodyTooLargeError) writeBodyErr(w, 0);
        else writeBodyErr(w, 2, errMsg(e));
      }
      return w.finish();
    }
    case 2: { // ReadFormData
      const w = outcomeWriter(2);
      if (!request) { writeBodyErr(w, 2, "no request"); return w.finish(); }
      if (reqState.bodyUsed || request.bodyUsed) { writeBodyErr(w, 1); return w.finish(); }
      reqState.bodyUsed = true;
      const cl = parseContentLength(request);
      if (call.maxBytes > 0n && cl !== null && cl > call.maxBytes) {
        writeBodyErr(w, 0); return w.finish();
      }
      try {
        let fd;
        if (call.maxBytes > 0n) {
          const limit = call.maxBytes > MAX_SAFE_BI ? Number.MAX_SAFE_INTEGER : Number(call.maxBytes);
          const bytes = await readBoundedBytes(request, limit);
          fd = await new Response(bytes, { headers: { "content-type": request.headers.get("content-type") || "" } }).formData();
        } else {
          fd = await request.formData();
        }
        const fields = [];
        const files = [];
        let total = 0n;
        for (const [k, v] of fd.entries()) {
          if (typeof v === "string") {
            total += BigInt(te.encode(v).byteLength);
            fields.push([k, v]);
          } else {
            const size = BigInt(v.size || 0);
            total += size;
            const handle = reqState.nextBlob++;
            reqState.blobs.set(handle, v);
            files.push({ field: k, name: v.name || "", contentType: v.type || "", size, handle });
          }
        }
        if (call.maxBytes > 0n && total > call.maxBytes) {
          for (const f of files) reqState.blobs.delete(f.handle);
          writeBodyErr(w, 0); return w.finish();
        }
        w.u8(0);
        w.pairs(fields);
        w.u32(files.length);
        for (const f of files) {
          w.str(f.field); w.str(f.name); w.str(f.contentType); w.u64(f.size); w.u32(f.handle);
        }
      } catch (e) {
        if (e instanceof BodyTooLargeError) writeBodyErr(w, 0);
        else writeBodyErr(w, 2, errMsg(e));
      }
      return w.finish();
    }
    case 3: { // EnvGet
      const w = outcomeWriter(3);
      w.u32(call.names.length);
      for (const name of call.names) {
        w.str(name);
        w.optStr(env && typeof env[name] === "string" ? env[name] : null);
      }
      return w.finish();
    }
    case 4: { // Fetch
      const method = (call.method || "GET").toUpperCase();
      const maxBytes = call.maxBytes > 0 ? call.maxBytes : runtime.maxFetchBytes;
      let signal;
      let timer = null;
      if (call.timeoutMs > 0) {
        const ms = Math.min(call.timeoutMs, MAX_TIMEOUT_MS);
        if (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function") {
          signal = AbortSignal.timeout(ms);
        } else if (typeof AbortController !== "undefined") {
          const ac = new AbortController();
          signal = ac.signal;
          timer = setTimeout(() => ac.abort(new Error("timeout")), ms);
        }
      }
      const w = outcomeWriter(4, 256);
      try {
        const hasBody = method !== "GET" && method !== "HEAD" && call.body.byteLength > 0;
        const headers = pairsToHeaders(call.headers);
        const init = {
          method,
          headers,
          body: hasBody ? call.body : undefined,
          redirect: "manual",
          signal,
        };
        if (call.cacheTtlS > 0 && (method === "GET" || method === "HEAD")
          && !SCOPED_REQUEST_HEADERS.some((name) => headers.has(name))) {
          init.cf = { cacheTtl: call.cacheTtlS };
        }
        const res = await fetch(call.url, init);
        const skip = method === "HEAD" || res.status === 204 || res.status === 205 || res.status === 304 || res.status < 200;
        const body = skip ? EMPTY_U8 : await readBoundedBytes(res, maxBytes);
        w.u16(res.status);
        w.pairs(collectHeaders(res.headers));
        w.bytes(body);
        w.str("");
      } catch (e) {
        w.u16(0); w.u32(0); w.bytes(EMPTY_U8); w.str(errMsg(e));
      } finally {
        if (timer !== null) clearTimeout(timer);
      }
      return w.finish();
    }
    case 5: { // Sleep
      const ms = Math.min(call.ms, MAX_TIMEOUT_MS);
      await new Promise((resolve) => setTimeout(resolve, ms));
      const w = outcomeWriter(5); w.i64(Date.now()); return w.finish();
    }
    case 6: { // Now
      const w = outcomeWriter(5); w.i64(Date.now()); return w.finish();
    }
    case 7: { // RandomUuid
      const w = outcomeWriter(6); w.str(crypto.randomUUID()); return w.finish();
    }
    case 8: { // D1Exec
      const w = outcomeWriter(7);
      try {
        const db = getBinding(env, call.binding, "prepare", "D1");
        const ps = prepareD1(db, call.stmt);
        let out;
        if (call.stmt.mode === 0) out = d1Meta(await ps.run(), "");
        else if (call.stmt.mode === 1) {
          const row = await ps.first();
          out = { ok: true, changes: 0n, lastRowId: 0n, rowsJson: row == null ? "" : JSON.stringify(row), error: "" };
        } else {
          const res = await ps.all();
          out = d1Meta(res, JSON.stringify((res && res.results) ?? []));
        }
        writeD1Result(w, out);
      } catch (e) {
        writeD1Result(w, d1Err(e));
      }
      return w.finish();
    }
    case 9: { // D1Batch
      const w = outcomeWriter(8);
      if (call.stmts.length === 0) { w.u32(0); return w.finish(); }
      try {
        const db = getBinding(env, call.binding, "batch", "D1");
        const results = await db.batch(call.stmts.map((s) => prepareD1(db, s)));
        w.u32(results.length);
        for (let i = 0; i < results.length; i++) {
          const res = results[i];
          const mode = call.stmts[i] ? call.stmts[i].mode : 2;
          let rowsJson = "";
          if (mode === 1) {
            const row = res && Array.isArray(res.results) && res.results.length > 0 ? res.results[0] : null;
            rowsJson = row == null ? "" : JSON.stringify(row);
          } else if (mode === 2) {
            rowsJson = JSON.stringify((res && res.results) ?? []);
          }
          writeD1Result(w, d1Meta(res, rowsJson));
        }
      } catch (e) {
        const err = d1Err(e);
        w.u32(call.stmts.length);
        for (let i = 0; i < call.stmts.length; i++) writeD1Result(w, err);
      }
      return w.finish();
    }
    case 10: { // R2Get
      try {
        const b = getBinding(env, call.binding, "get", "R2");
        const obj = await b.get(call.key);
        if (!obj) { const w = outcomeWriter(9); w.u8(0); w.u8(0); return w.finish(); }
        const maxBytes = call.maxBytes > 0 ? call.maxBytes : runtime.maxFetchBytes;
        if (typeof obj.size === "number" && obj.size > maxBytes) {
          cancelBody(obj.body);
          return outErr(9, "too_large");
        }
        const data = await readBoundedBytes(obj, maxBytes);
        const w = outcomeWriter(9, 128 + data.byteLength);
        w.u8(0); w.u8(1); writeR2Meta(w, obj); w.bytes(data);
        return w.finish();
      } catch (e) {
        return outErr(9, e instanceof BodyTooLargeError ? "too_large" : errMsg(e));
      }
    }
    case 11: { // R2Head
      try {
        const b = getBinding(env, call.binding, "head", "R2");
        return outR2Meta(await b.head(call.key));
      } catch (e) { return outErr(10, errMsg(e)); }
    }
    case 12: { // R2Put
      try {
        const b = getBinding(env, call.binding, "put", "R2");
        return outR2Meta(await b.put(call.key, call.body, makeR2PutOpts(call.options)));
      } catch (e) { return outErr(10, errMsg(e)); }
    }
    case 13: { // R2PutRequest
      try {
        const b = getBinding(env, call.binding, "put", "R2");
        const src = takeRequestStream(request, reqState, call.maxBytes);
        if (src.err) return outErr(10, src.err);
        return outR2Meta(await b.put(call.key, src.body, makeR2PutOpts(call.options)));
      } catch (e) { return outErr(10, errMsg(e)); }
    }
    case 14: { // R2PutBlob
      try {
        const b = getBinding(env, call.binding, "put", "R2");
        const blob = reqState.blobs.get(call.handle);
        if (!blob) return outErr(10, "unknown_blob_handle");
        return outR2Meta(await b.put(call.key, blob, makeR2PutOpts(call.options)));
      } catch (e) { return outErr(10, errMsg(e)); }
    }
    case 15: { // R2Copy
      try {
        const b = getBinding(env, call.binding, "get", "R2");
        const src = await b.get(call.srcKey);
        if (!src || !("body" in src) || src.body == null) return outR2Meta(null);
        const stream = wrapFixedLength(src.body, Number(src.size));
        return outR2Meta(await b.put(call.dstKey, stream, makeR2PutOpts(call.options)));
      } catch (e) { return outErr(10, errMsg(e)); }
    }
    case 16: { // R2Sha256
      try {
        const b = getBinding(env, call.binding, "get", "R2");
        const obj = await b.get(call.key);
        const w = outcomeWriter(11);
        w.u8(0);
        if (!obj) { w.u8(0); return w.finish(); }
        let digest;
        if (typeof crypto.DigestStream === "function" && obj.body && typeof obj.body.pipeTo === "function") {
          const ds = new crypto.DigestStream("SHA-256");
          await obj.body.pipeTo(ds);
          digest = await ds.digest;
        } else {
          digest = await crypto.subtle.digest("SHA-256", await obj.arrayBuffer());
        }
        w.optStr(bytesToHex(new Uint8Array(digest)));
        return w.finish();
      } catch (e) { return outErr(11, errMsg(e)); }
    }
    case 17: { // R2Delete
      try {
        const b = getBinding(env, call.binding, "delete", "R2");
        if (call.keys.length === 1) await b.delete(call.keys[0]);
        else if (call.keys.length > 1) await b.delete(call.keys);
        return outUnitOk();
      } catch (e) { return outErr(13, errMsg(e)); }
    }
    case 18: { // R2List
      try {
        const b = getBinding(env, call.binding, "list", "R2");
        const opts = {};
        if (call.prefix) opts.prefix = call.prefix;
        if (call.cursor) opts.cursor = call.cursor;
        if (call.limit > 0) opts.limit = call.limit;
        if (call.delimiter) opts.delimiter = call.delimiter;
        const res = await b.list(opts);
        const objs = (res && res.objects) || [];
        const w = outcomeWriter(12, 256);
        w.u8(0);
        w.u32(objs.length);
        for (const o of objs) writeR2Meta(w, o);
        w.bool(Boolean(res && res.truncated));
        w.str((res && res.cursor) || "");
        w.strs((res && res.delimitedPrefixes) || []);
        return w.finish();
      } catch (e) { return outErr(12, errMsg(e)); }
    }
    case 19: { // R2MultipartCreate
      try {
        const b = getBinding(env, call.binding, "createMultipartUpload", "R2");
        const mp = await b.createMultipartUpload(call.key, makeR2PutOpts(call.options));
        return outTextOk(mp.uploadId);
      } catch (e) { return outErr(14, errMsg(e)); }
    }
    case 20: { // R2MultipartUploadPart
      try {
        const b = getBinding(env, call.binding, "resumeMultipartUpload", "R2");
        const src = takeRequestStream(request, reqState, call.maxBytes);
        if (src.err) return outErr(14, src.err);
        const mp = b.resumeMultipartUpload(call.key, call.uploadId);
        const part = await mp.uploadPart(call.partNumber, src.body);
        return outTextOk(part.etag);
      } catch (e) { return outErr(14, errMsg(e)); }
    }
    case 21: { // R2MultipartComplete
      try {
        const b = getBinding(env, call.binding, "resumeMultipartUpload", "R2");
        const mp = b.resumeMultipartUpload(call.key, call.uploadId);
        return outR2Meta(await mp.complete(call.parts));
      } catch (e) { return outErr(10, errMsg(e)); }
    }
    case 22: { // R2MultipartAbort
      try {
        const b = getBinding(env, call.binding, "resumeMultipartUpload", "R2");
        const mp = b.resumeMultipartUpload(call.key, call.uploadId);
        await mp.abort();
        return outUnitOk();
      } catch (e) { return outErr(13, errMsg(e)); }
    }
    case 23: { // PipelineSend (awaited)
      try {
        const pipe = env && env[call.binding];
        if (!pipe || typeof pipe.send !== "function") return outBoolOk(false);
        await pipe.send(call.recordsJson.map((s) => JSON.parse(s)));
        return outBoolOk(true);
      } catch (e) { return outErr(15, errMsg(e)); }
    }
    case 24: { // JwtVerifyRs256
      try { return await verifyJwtRs256(call); }
      catch (e) { return outErr(14, errMsg(e)); }
    }
    case 25: { // HmacSha256Sign
      try {
        const k = await crypto.subtle.importKey("raw", call.key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
        const sig = await crypto.subtle.sign("HMAC", k, call.data);
        return outBytesOk(new Uint8Array(sig));
      } catch (e) { return outErr(16, errMsg(e)); }
    }
    case 26: { // HmacSha256Verify
      try {
        const k = await crypto.subtle.importKey("raw", call.key, { name: "HMAC", hash: "SHA-256" }, false, ["verify"]);
        return outBoolOk(await crypto.subtle.verify("HMAC", k, call.sig, call.data));
      } catch (e) { return outErr(15, errMsg(e)); }
    }
    case 27: { // Sha256
      try {
        return outBytesOk(new Uint8Array(await crypto.subtle.digest("SHA-256", call.data)));
      } catch (e) { return outErr(16, errMsg(e)); }
    }
    case 28: { // Custom
      try {
        const fn = runtime.actions && Object.hasOwn(runtime.actions, call.name)
          && typeof runtime.actions[call.name] === "function"
          ? runtime.actions[call.name]
          : null;
        if (!fn) return outErr(16, `unknown action: ${call.name}`);
        const res = await fn(call.payload, { env, ctx, request });
        if (res === null || res === undefined) return outBytesOk(EMPTY_U8);
        if (res instanceof Uint8Array) return outBytesOk(res);
        if (res instanceof ArrayBuffer) return outBytesOk(new Uint8Array(res));
        if (ArrayBuffer.isView(res)) return outBytesOk(new Uint8Array(res.buffer, res.byteOffset, res.byteLength));
        if (typeof res === "string") return outBytesOk(te.encode(res));
        return outErr(16, `invalid result from action: ${call.name}`);
      } catch (e) { return outErr(16, errMsg(e)); }
    }
    default:
      throw new Error(`blood-worker: unhandled Call tag ${call.t}`);
  }
}

function applyR2MetaHeaders(h, obj) {
  const hm = obj.httpMetadata;
  if (hm) {
    if (hm.contentType) h.set("content-type", hm.contentType);
    if (hm.contentLanguage) h.set("content-language", hm.contentLanguage);
    if (hm.contentDisposition) h.set("content-disposition", hm.contentDisposition);
    if (hm.contentEncoding) h.set("content-encoding", hm.contentEncoding);
    if (hm.cacheControl) h.set("cache-control", hm.cacheControl);
  }
  if (obj.httpEtag) h.set("etag", obj.httpEtag);
  if (obj.uploaded) {
    const d = obj.uploaded instanceof Date ? obj.uploaded : new Date(obj.uploaded);
    if (!Number.isNaN(d.getTime())) h.set("last-modified", d.toUTCString());
  }
}

function respInit(status, headers) {
  return { status, headers, encodeBody: headers.has("content-encoding") ? "manual" : "automatic" };
}

function r2ErrorHeaders(pairs) {
  const h = new Headers();
  for (const [name, value] of pairs) {
    const lower = name.toLowerCase();
    if (lower === "cache-control" || lower === "etag" || lower === "last-modified" || lower.startsWith("content-")) {
      continue;
    }
    h.set(name, value);
  }
  h.set("cache-control", "no-store");
  return h;
}

async function materializeR2Stream(opts, request, env, ctx) {
  const bucket = env && env[opts.binding];
  if (!bucket || typeof bucket.get !== "function") {
    return new Response("missing R2 binding", { status: 500 });
  }
  const isHead = request.method === "HEAD";
  const rangeHdr = request.headers.get("range");
  const hasRange = opts.forwardRange && request.method === "GET" && request.headers.has("range") && !request.headers.has("if-range");
  let cacheKeyReq = null;
  if (opts.cacheKey && typeof caches !== "undefined" && caches && caches.default
    && typeof caches.default.match === "function") {
    try {
      const parsed = new URL(opts.cacheKey);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        cacheKeyReq = new Request(opts.cacheKey);
      }
    } catch {}
  }
  const cache = cacheKeyReq ? caches.default : null;
  const bypass = request.headers.has("if-match")
    || request.headers.has("if-unmodified-since")
    || request.headers.has("if-range")
    || (rangeHdr !== null && !RANGE_SIMPLE_RE.test(rangeHdr.trim()));
  if (cache && !bypass) {
    const fwd = new Headers();
    if (hasRange && rangeHdr !== null) fwd.set("range", rangeHdr);
    if (opts.forwardConditional) {
      for (const name of ["if-none-match", "if-modified-since"]) {
        const v = request.headers.get(name);
        if (v !== null) fwd.set(name, v);
      }
    }
    try {
      const hit = await cache.match(new Request(opts.cacheKey, { headers: fwd }));
      if (hit) {
        const hh = pairsToHeaders(opts.headers, new Headers(hit.headers), false);
        if (isHead) { cancelBody(hit.body); return new Response(null, respInit(hit.status, hh)); }
        return new Response(hit.body, respInit(hit.status, hh));
      }
    } catch {}
  }

  const getOpts = {};
  if (hasRange) getOpts.range = request.headers;
  if (opts.forwardConditional) getOpts.onlyIf = request.headers;
  let obj;
  try {
    obj = await bucket.get(opts.key, getOpts);
  } catch (err) {
    if (hasRange && String(err?.message || err).includes("(10039)")) {
      const head = await bucket.head(opts.key);
      if (head === null || head === undefined) {
        return new Response(null, { status: opts.notFoundStatus || 404, headers: r2ErrorHeaders(opts.headers) });
      }
      const eh = r2ErrorHeaders(opts.headers);
      eh.set("content-range", `bytes */${head.size}`);
      return new Response(null, { status: 416, headers: eh });
    }
    throw err;
  }
  if (obj === null || obj === undefined) {
    return new Response(null, { status: opts.notFoundStatus || 404, headers: r2ErrorHeaders(opts.headers) });
  }

  const h = new Headers();
  if (!("body" in obj) || obj.body == null) {
    const isGetHead = request.method === "GET" || isHead;
    const isNotMod = isGetHead
      && (request.headers.has("if-none-match") || request.headers.has("if-modified-since"))
      && !request.headers.has("if-match")
      && !request.headers.has("if-unmodified-since");
    if (!isNotMod) {
      return new Response(null, { status: 412, headers: r2ErrorHeaders(opts.headers) });
    }
    if (obj.httpMetadata && obj.httpMetadata.cacheControl) h.set("cache-control", obj.httpMetadata.cacheControl);
    if (obj.httpEtag) h.set("etag", obj.httpEtag);
    if (obj.uploaded) {
      const d = obj.uploaded instanceof Date ? obj.uploaded : new Date(obj.uploaded);
      if (!Number.isNaN(d.getTime())) h.set("last-modified", d.toUTCString());
    }
    pairsToHeaders(opts.headers, h, false);
    return new Response(null, { status: 304, headers: h });
  }

  const size = Number(obj.size ?? 0);
  if (hasRange && obj.range) {
    const rg = obj.range;
    let start = 0;
    let len = 0;
    let valid = true;
    if (typeof rg.suffix === "number") {
      if (rg.suffix <= 0 || size <= 0) valid = false;
      else { len = Math.min(rg.suffix, size); start = size - len; }
    } else {
      start = typeof rg.offset === "number" ? rg.offset : 0;
      if (start < 0 || start >= size) valid = false;
      else {
        const maxLen = size - start;
        len = typeof rg.length === "number" ? Math.min(rg.length, maxLen) : maxLen;
        if (len <= 0) valid = false;
      }
    }
    if (!valid) {
      cancelBody(obj.body);
      const eh = r2ErrorHeaders(opts.headers);
      eh.set("content-range", `bytes */${size}`);
      return new Response(null, { status: 416, headers: eh });
    }
    const end = start + len - 1;
    applyR2MetaHeaders(h, obj);
    h.set("accept-ranges", "bytes");
    pairsToHeaders(opts.headers, h, false);
    h.set("content-range", `bytes ${start}-${end}/${size}`);
    h.set("content-length", String(len));
    if (isHead) { cancelBody(obj.body); return new Response(null, respInit(206, h)); }
    return new Response(obj.body, respInit(206, h));
  }

  applyR2MetaHeaders(h, obj);
  h.set("accept-ranges", "bytes");
  h.set("content-length", String(size));
  pairsToHeaders(opts.headers, h, false);
  if (isHead) { cancelBody(obj.body); return new Response(null, respInit(200, h)); }
  if (cache && !bypass && typeof cache.put === "function" && request.method === "GET"
    && opts.maxCacheBytes > 0n && BigInt(size) <= opts.maxCacheBytes
    && typeof obj.body.tee === "function") {
    const [clientBody, cacheBody] = obj.body.tee();
    const toCache = wrapFixedLength(cacheBody, size);
    const put = Promise.resolve(cache.put(cacheKeyReq, new Response(toCache, respInit(200, h)))).catch(() => {});
    if (ctx && typeof ctx.waitUntil === "function") ctx.waitUntil(put);
    return new Response(clientBody, respInit(200, h));
  }
  return new Response(obj.body, respInit(200, h));
}

async function materializeV2Reply(reply, request, env, ctx, reqState) {
  if (reply.t === 1) { // Http
    const h = pairsToHeaders(reply.headers);
    const noBody = request.method === "HEAD" || reply.status === 204 || reply.status === 205 || reply.status === 304 || reply.status < 200;
    return new Response(noBody ? null : reply.body, respInit(reply.status, h));
  }
  if (reply.t === 2) { // Asset
    if (!env.ASSETS || typeof env.ASSETS.fetch !== "function") return new Response("not found", { status: 404 });
    const u = new URL(request.url);
    if (reply.pathOverride) u.pathname = reply.pathOverride;
    const isBodyMethod = request.method !== "GET" && request.method !== "HEAD";
    const canBody = isBodyMethod && !reqState.bodyUsed && !request.bodyUsed;
    let assetReq = request;
    if (reply.pathOverride || isBodyMethod) {
      if (canBody) reqState.bodyUsed = true;
      assetReq = new Request(u.toString(), {
        method: request.method,
        headers: request.headers,
        body: canBody ? request.body : undefined,
      });
    }
    const res = await env.ASSETS.fetch(assetReq);
    return applyAssetResponse(res, u, reply.headers, reply.cacheImmutableIfV, reply.noindex);
  }
  if (reply.t === 3) { // Proxy
    const method = (reply.method || "GET").toUpperCase();
    const canBody = method !== "GET" && method !== "HEAD" && !reqState.bodyUsed && !request.bodyUsed && request.body != null;
    if (canBody) reqState.bodyUsed = true;
    const up = await fetch(reply.url, {
      method,
      headers: pairsToHeaders(reply.headers),
      body: canBody ? request.body : undefined,
    });
    if (!up.ok) return new Response("bad gateway", { status: 502 });
    return new Response(up.body, { status: up.status, headers: pairsToHeaders(reply.respHeaders) });
  }
  if (reply.t === 4) return materializeR2Stream(reply, request, env, ctx);
  if (reply.t === 5) return new Response(null, { status: 204 });
  throw new Error(`blood-worker: unknown v2 reply tag ${reply.t}`);
}

function getV2State(ex) {
  let st = v2States.get(ex);
  if (!st) {
    const h = callWasm(ex, () => ex.bw_worker_call(WK_INIT, 0n, 0, 0, 0, 0, 0));
    st = { h, nextReqId: 0 };
    v2States.set(ex, st);
  }
  return st;
}

function callV2(ex, h, op, reqId, inputBytes) {
  const inBuf = inputBytes && inputBytes.byteLength > 0 ? alloc(ex, inputBytes) : null;
  let cap = 8192;
  let ptr = 0;
  try {
    ptr = wasmAlloc(ex, cap);
    const inPtr = inBuf ? inBuf.ptr : 0;
    const inLen = inBuf ? inBuf.len : 0;
    let need = Number(callWasm(ex, () => ex.bw_worker_call(op, h, reqId, inPtr, inLen, ptr, cap)));
    if (need > cap) {
      const prev = ptr;
      ptr = 0;
      callWasm(ex, () => ex.blood_free(prev, cap));
      cap = Math.max(need, cap * 2);
      ptr = wasmAlloc(ex, cap);
      need = Number(callWasm(ex, () => ex.bw_worker_call(WK_READ, h, reqId, 0, 0, ptr, cap)));
    }
    if (need === 0) return EMPTY_U8;
    return new Uint8Array(ex.memory.buffer, ptr, need).slice();
  } finally {
    if (ptr && !retiredExports.has(ex)) callWasm(ex, () => ex.blood_free(ptr, cap));
    free(ex, inBuf);
  }
}

async function runV2Loop(ex, startOp, startBytes, maxSteps, env, ctx, request, runtime, reqState) {
  const st = getV2State(ex);
  st.nextReqId = (st.nextReqId % 0xffffffff) + 1;
  const reqId = st.nextReqId >>> 0;
  let open = true;
  try {
    let raw = callV2(ex, st.h, startOp, reqId, startBytes);
    for (let i = 0; i <= maxSteps; i++) {
      if (raw.byteLength === 0) {
        open = false;
        throw new Error(startOp === WK_SCHEDULED && i === 0
          ? "blood-worker: scheduled handler returned empty step (not registered or invalid event)"
          : "blood-worker: empty BWW2 step from bw_worker_call");
      }
      const step = decodeStep(raw);
      if (step.effects.length > 0) runEffects(step.effects, env, ctx);
      if (step.kind === "reply") {
        open = false;
        return step.reply;
      }
      if (i === maxSteps) throw new Error(`blood-worker: exceeded maxSteps (${maxSteps})`);
      const outcome = await execV2Call(step.call, env, ctx, request, reqState, runtime);
      raw = callV2(ex, st.h, WK_RESUME, reqId, outcome);
    }
    throw new Error(`blood-worker: exceeded maxSteps (${maxSteps})`);
  } finally {
    if (open && !retiredExports.has(ex)) {
      callWasm(ex, () => ex.bw_worker_call(WK_CLOSE, st.h, reqId, 0, 0, 0, 0));
    }
  }
}
async function loadModule(src) {
  if (src instanceof WebAssembly.Module) return src;
  if (typeof src === "string") {
    const res = await fetch(src);
    if (WebAssembly.compileStreaming) {
      try { return await WebAssembly.compileStreaming(res.clone()); } catch {
        // Fall back to buffering when the response lacks an wasm MIME type.
      }
    }
    return WebAssembly.compile(await res.arrayBuffer());
  }
  return WebAssembly.compile(src);
}

export function createWorker(wasmModuleOrBytes, options = {}) {
  let ex = null;
  let booting = null;
  const rawOptMaxReq = options ? options.maxRequestBytes : undefined;
  const hasOptMaxReq = rawOptMaxReq !== undefined && rawOptMaxReq !== null
    && !(typeof rawOptMaxReq === "string" && rawOptMaxReq.trim() === "");
  const optMaxReq = hasOptMaxReq
    ? nonNegativeLimit(rawOptMaxReq, DEFAULT_MAX_REQUEST_BYTES)
    : null;
  const maxFetchBytes = positiveLimit(options && options.maxFetchBytes, DEFAULT_MAX_FETCH_BYTES);
  const maxSteps = positiveLimit(options && options.maxSteps, DEFAULT_V2_MAX_STEPS);
  const maxScheduledSteps = positiveLimit(options && options.maxScheduledSteps, DEFAULT_V2_MAX_SCHEDULED_STEPS);
  const envKeys = options && Array.isArray(options.envKeys) ? options.envKeys.slice() : null;
  const actions = options && options.actions && typeof options.actions === "object" ? options.actions : null;
  const cacheState = { lastGood: new Map(), lastGoodBytes: 0, inflight: new Map(), retryAt: new Map() };
  const runtime = { cacheState, maxFetchBytes, actions };
  const ready = () => {
    if (ex && !retiredExports.has(ex)) return Promise.resolve(ex);
    if (ex && retiredExports.has(ex)) { ex = null; booting = null; }
    if (!booting) {
      const p = (async () => {
        const mod = await loadModule(wasmModuleOrBytes);
        const imports = WebAssembly.Module.imports(mod);
        if (imports.length !== 0) throw new Error(`blood-worker: expected 0 imports, got ${imports.length}`);
        const inst = await WebAssembly.instantiate(mod, {});
        const e = inst.exports;
        if (e.__wasm_call_ctors) e.__wasm_call_ctors();
        ex = e;
        return e;
      })().catch((err) => {
        if (booting === p) booting = null;
        throw err;
      });
      booting = p;
    }
    return booting;
  };
  return {
    async fetch(request, env = {}, ctx) {
      const e = await ready();
      if (typeof e.bw_worker_call === "function") {
        const reqState = { bodyUsed: false, blobs: new Map(), nextBlob: 1 };
        try {
          const startBytes = encodeFetchEvent(request, env, envKeys);
          const reply = await runV2Loop(e, WK_FETCH, startBytes, maxSteps, env, ctx, request, runtime, reqState);
          return await materializeV2Reply(reply, request, env, ctx, reqState);
        } catch (err) {
          if (err instanceof WasmAllocError) return new Response("service unavailable", { status: 503 });
          throw err;
        } finally {
          reqState.blobs.clear();
          if (retiredExports.has(e) && ex === e) { ex = null; booting = null; }
        }
      }
      const maxReqBytes = optMaxReq !== null
        ? optMaxReq
        : nonNegativeLimit(env && env.MAX_REQUEST_BYTES, DEFAULT_MAX_REQUEST_BYTES);
      let bodyText = "";
      if (request.method !== "GET" && request.method !== "HEAD") {
        try {
          bodyText = await readBoundedText(request, maxReqBytes);
        } catch (err) {
          if (err instanceof BodyTooLargeError) return new Response("payload too large", { status: 413 });
          throw err;
        }
      }
      const reqBytes = te.encode(encodeWorkerReq(request.method, request.url, request.headers, bodyText, env));
      let inBuf = null;
      try {
        inBuf = alloc(e, reqBytes);
        const action = await invoke(e, inBuf, env, ctx, bodyText, runtime);
        return await materialize(action, request, env, bodyText);
      } catch (err) {
        if (err instanceof WasmAllocError) return new Response("service unavailable", { status: 503 });
        throw err;
      } finally {
        free(e, inBuf);
        if (retiredExports.has(e) && ex === e) { ex = null; booting = null; }
      }
    },
    async scheduled(controller, env = {}, ctx) {
      const e = await ready();
      if (typeof e.bw_worker_call !== "function") {
        throw new Error("blood-worker: scheduled() requires a v2 module exporting bw_worker_call");
      }
      const reqState = { bodyUsed: true, blobs: new Map(), nextBlob: 1 };
      try {
        const startBytes = encodeScheduledEvent(controller, env, envKeys);
        const reply = await runV2Loop(e, WK_SCHEDULED, startBytes, maxScheduledSteps, env, ctx, null, runtime, reqState);
        if (reply.t === 5 && reply.noRetry && controller && typeof controller.noRetry === "function") {
          controller.noRetry();
        }
      } finally {
        reqState.blobs.clear();
        if (retiredExports.has(e) && ex === e) { ex = null; booting = null; }
      }
    },
  };
}
