// blood-web's js/blood-worker.js at 7455e0ebf55a, with `imports` added so that a module can have host functions.
// MIT, https://github.com/anomalyco/blood-web: see LICENSE-blood-web. Goes when the Worker answers in steps, as blood-web wants it.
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
const DEFAULT_MAX_IDLE_INSTANCES = 16;
const DEFAULT_MAX_IDLE_INSTANCE_BYTES = 16 * 1024 * 1024;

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

const NO_BYTES = new Uint8Array(0);

async function readBoundedText(bodyOrMsg, maxBytes) {
  return td.decode(await readBoundedBytes(bodyOrMsg, maxBytes));
}

async function readBoundedBytes(bodyOrMsg, maxBytes) {
  if (!bodyOrMsg) return NO_BYTES;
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
    if (total === 0) return NO_BYTES;
    if (chunks.length === 1) return chunks[0];
    const buf = new Uint8Array(total);
    let off = 0;
    for (const ch of chunks) {
      buf.set(ch, off);
      off += ch.byteLength;
    }
    return buf;
  }
  if (typeof bodyOrMsg.text === "function") {
    const bytes = te.encode(await bodyOrMsg.text());
    if (bytes.byteLength > maxBytes) throw new BodyTooLargeError();
    return bytes;
  }
  return NO_BYTES;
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

async function runFetchAction(action, env, ctx, reqBody, runtime) {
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
        body: hasBody ? reqBody : undefined,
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

function wasmAlloc(ex, cap) {
  if (!Number.isSafeInteger(cap) || cap <= 0) throw new WasmAllocError();
  const ptr = ex.blood_alloc(cap, 16) >>> 0;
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
    ex.blood_free(ptr, b.cap);
  }
}

function callOut(ex, fn) {
  let cap = 8192;
  let ptr = 0;
  try {
    ptr = wasmAlloc(ex, cap);
    let need = fn(ptr, cap) >>> 0;
    while (need > cap) {
      ex.blood_free(ptr, cap);
      ptr = 0;
      cap = Math.max(need, cap * 2);
      ptr = wasmAlloc(ex, cap);
      need = fn(ptr, cap) >>> 0;
    }
    return new Uint8Array(ex.memory.buffer, ptr, need).slice();
  } finally {
    if (ptr) ex.blood_free(ptr, cap);
  }
}

async function callResume(ex, handle, reqId, status, bodyBytes) {
  const body = alloc(ex, bodyBytes);
  let cap = 8192;
  let ptr = 0;
  try {
    ptr = wasmAlloc(ex, cap);
    let need = (await ex.bw_http_resume(handle, reqId, status, body.ptr, body.len, ptr, cap)) >>> 0;
    while (need > cap) {
      ex.blood_free(ptr, cap);
      ptr = 0;
      cap = Math.max(need, cap * 2);
      ptr = wasmAlloc(ex, cap);
      need = ex.bw_http_flush
        ? ex.bw_http_flush(handle, ptr, cap) >>> 0
        : (await ex.bw_http_resume(handle, reqId, status, body.ptr, body.len, ptr, cap)) >>> 0;
    }
    return new Uint8Array(ex.memory.buffer, ptr, need).slice();
  } catch (e) {
    // A pooled instance that trapped is dropped as it is.
    if (ex.pooled) { ex.pooled = false; ptr = 0; body.ptr = 0; }
    throw e;
  } finally {
    if (ptr) ex.blood_free(ptr, cap);
    free(ex, body);
  }
}

function closeHandle(ex, handle) {
  if (ex.pooled === false) return;
  if (typeof ex.bw_http_close === "function") ex.bw_http_close(handle);
  if (ex.pooled) ex.release();
}

// Runs FETCH steps until the handler returns an action the caller has to act on.
async function settle(ex, handle, bytes, env, ctx, reqBody, runtime) {
  for (let step = 0; step < MAX_STEPS; step++) {
    const action = decodeWorkerAction(bytes);
    if (action.kind !== "FETCH") return action;
    const res = await runFetchAction(action, env, ctx, reqBody, runtime);
    bytes = await callResume(ex, handle, action.reqId, res.status, te.encode(res.body));
  }
  throw new Error("blood-worker: too many fetch steps");
}

// Pulls one chunk per STREAM step. The handle stays open until the handler ends the stream with a
// REPLY, a step fails, or the client disconnects.
function streamBody(ex, handle, first, env, ctx, reqBody, runtime) {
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
          action = await settle(ex, handle, await callResume(ex, handle, action.reqId, 200, none), env, ctx, reqBody, runtime);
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

async function invoke(ex, inBuf, env, ctx, reqBody, runtime) {
  if (typeof ex.bw_http_start === "function" && typeof ex.bw_http_resume === "function") {
    let handle;
    try {
      handle = ex.bw_http_start(inBuf.ptr, inBuf.len);
    } finally {
      free(ex, inBuf);
    }
    let streaming = false;
    try {
      const action = await settle(ex, handle, await callResume(ex, handle, 0, 0, NO_BYTES), env, ctx, reqBody, runtime);
      if (action.kind === "STREAM") {
        action.stream = streamBody(ex, handle, action, env, ctx, reqBody, runtime);
        streaming = true;
      }
      return action;
    } finally {
      if (!streaming) closeHandle(ex, handle);
    }
  }
  // `callOut` calls again when the reply is larger than its buffer, which would repeat host calls.
  if (typeof ex.bw_http_handle === "function" && ex.pooled === undefined) {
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

async function materialize(action, request, env, reqBody) {
  if (action.kind === "REPLY") {
    const h = pairsToHeaders(action.headers);
    const noBody = request.method === "HEAD" || action.status === 204 || action.status === 205 || action.status === 304 || action.status < 200;
    // An empty string would still get a content-type of its own.
    return new Response(noBody || action.body.length === 0 ? null : action.body, { status: action.status, headers: h });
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
    const up = await fetch(action.url, { method: action.method, headers: h, body: hasBody ? reqBody : undefined });
    if (!up.ok) return new Response("bad gateway", { status: 502 });
    return new Response(up.body, { status: up.status, headers: pairsToHeaders(action.respHeaders) });
  }
  if (action.kind === "ASSET") {
    if (!env.ASSETS || typeof env.ASSETS.fetch !== "function") return new Response("not found", { status: 404 });
    const assetReq = request.method !== "GET" && request.method !== "HEAD"
      ? new Request(request.url, { method: request.method, headers: request.headers, body: reqBody })
      : request;
    const res = await env.ASSETS.fetch(assetReq);
    const h = pairsToHeaders(action.headers, new Headers(res.headers), false);
    const u = new URL(request.url);
    const ct = (h.get("content-type") || "").toLowerCase();
    if (!h.has("cache-control")) {
      const immutable = action.cacheImmutableIfV
        && (u.pathname.startsWith("/assets/") || u.pathname.startsWith("/fonts/") || u.searchParams.has("v"));
      if (immutable) h.set("cache-control", "public, max-age=31536000, immutable");
      else if (ct.startsWith("text/html") || u.pathname.endsWith("/") || u.pathname.endsWith(".html")) {
        h.set("cache-control", "max-age=0, must-revalidate");
      }
    }
    if (action.noindex) h.set("x-robots-tag", "noindex, nofollow");
    return new Response(res.body, { status: res.status, headers: h });
  }
  throw new Error(`blood-worker: unresolved action ${action.kind}`);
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
  const cacheState = { lastGood: new Map(), lastGoodBytes: 0, inflight: new Map(), retryAt: new Map() };
  const runtime = { cacheState, maxFetchBytes };
  // `imports(slot)` gives a module its own host functions; `slot.request`, `slot.env` and `slot.ctx`
  // are those of the request the instance is working on. An import wrapped in
  // `WebAssembly.Suspending` may wait. Suspended stacks can't share one linear memory, so every
  // request in flight gets an instance to itself, and idle ones are used again.
  const makeImports = options && typeof options.imports === "function" ? options.imports : null;
  const maxIdle = nonNegativeLimit(options && options.maxIdleInstances, DEFAULT_MAX_IDLE_INSTANCES);
  const maxIdleBytes = positiveLimit(options && options.maxIdleInstanceBytes, DEFAULT_MAX_IDLE_INSTANCE_BYTES);
  const idle = [];
  let compiled = null;
  const takeInstance = async () => {
    if (idle.length > 0) return idle.pop();
    const mod = await (compiled ??= loadModule(wasmModuleOrBytes));
    const slot = { exports: null, request: null, env: null, ctx: null };
    const raw = (await WebAssembly.instantiate(mod, makeImports(slot))).exports;
    if (raw.__wasm_call_ctors) raw.__wasm_call_ctors();
    slot.exports = raw;
    const ex = { ...raw, slot, pooled: true };
    if (raw.bw_http_resume) ex.bw_http_resume = WebAssembly.promising(raw.bw_http_resume);
    ex.release = () => {
      slot.request = slot.env = slot.ctx = null;
      if (idle.length < maxIdle && raw.memory.buffer.byteLength <= maxIdleBytes) idle.push(ex);
    };
    return ex;
  };
  const ready = () => {
    if (ex) return Promise.resolve(ex);
    if (!booting) {
      booting = (async () => {
        const mod = await loadModule(wasmModuleOrBytes);
        const imports = WebAssembly.Module.imports(mod);
        if (imports.length !== 0) throw new Error(`blood-worker: expected 0 imports, got ${imports.length}`);
        const inst = await WebAssembly.instantiate(mod, {});
        const e = inst.exports;
        if (e.__wasm_call_ctors) e.__wasm_call_ctors();
        ex = e;
        return e;
      })();
    }
    return booting;
  };
  return {
    async fetch(request, env = {}, ctx) {
      const maxReqBytes = optMaxReq !== null
        ? optMaxReq
        : nonNegativeLimit(env && env.MAX_REQUEST_BYTES, DEFAULT_MAX_REQUEST_BYTES);
      let body = NO_BYTES;
      if (request.method !== "GET" && request.method !== "HEAD") {
        try {
          body = await readBoundedBytes(request, maxReqBytes);
        } catch (err) {
          if (err instanceof BodyTooLargeError) return new Response("payload too large", { status: 413 });
          throw err;
        }
      }
      const head = te.encode(encodeWorkerReq(request.method, request.url, request.headers, "", env));
      let reqBytes = head;
      if (body.byteLength > 0) {
        reqBytes = new Uint8Array(head.byteLength + body.byteLength);
        reqBytes.set(head);
        reqBytes.set(body, head.byteLength);
      }
      const e = makeImports ? await takeInstance() : await ready();
      if (makeImports) Object.assign(e.slot, { request, env, ctx });
      let inBuf = null;
      try {
        inBuf = alloc(e, reqBytes);
        const action = await invoke(e, inBuf, env, ctx, body, runtime);
        return await materialize(action, request, env, body);
      } catch (err) {
        if (err instanceof WasmAllocError) return new Response("service unavailable", { status: 503 });
        throw err;
      } finally {
        free(e, inBuf);
      }
    },
  };
}
