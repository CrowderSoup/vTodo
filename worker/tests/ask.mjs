// Encodes the Calendar island's Ask wire bytes for the JS checks:
// 8-byte schema fingerprint, then an 8-byte little-endian variant tag
// (0 Month, 1 Undated, 2 Reschedule, 3 Complete), then fields in declaration
// order: i64 little-endian, str = u32 length + UTF-8, bool = one byte.
const SCHEMA = Buffer.from("bf09bcb4118669d0", "hex");
const i64 = (n) => { const b = Buffer.alloc(8); b.writeBigInt64LE(BigInt(n)); return b; };
const u64 = (n) => { const b = Buffer.alloc(8); b.writeBigUInt64LE(BigInt(n)); return b; };
const str = (s) => { const b = Buffer.from(s, "utf8"); const n = Buffer.alloc(4); n.writeUInt32LE(b.length); return Buffer.concat([n, b]); };
const bool = (b) => Buffer.from([b ? 1 : 0]);
const view = (v) => Buffer.concat([i64(v.year), i64(v.month), str(v.scope ?? ""), bool(v.everyone ?? false)]);
const ask = (tag, ...fields) => Buffer.concat([SCHEMA, u64(tag), ...fields]);

export const askMonth = (v) => ask(0, view(v));
export const askUndated = ({ scope = "", everyone = false, page = 1 } = {}) => ask(1, str(scope), bool(everyone), i64(page));
export const askReschedule = ({ taskId, dueDate, view: v }) => ask(2, i64(taskId), str(dueDate), view(v));
export const askComplete = ({ taskId, view: v }) => ask(3, i64(taskId), view(v));

// My work island: Ask variants Later (0), Complete (1), Refresh (2).
const WORK_SCHEMA = Buffer.from("eab2c3a6035825ee", "hex");
const workAsk = (tag, ...fields) => Buffer.concat([WORK_SCHEMA, u64(tag), ...fields]);

export const askWorkLater = (page = 1) => workAsk(0, i64(page));
export const askWorkComplete = ({ taskId }) => workAsk(1, i64(taskId));
export const askWorkRefresh = () => workAsk(2);
