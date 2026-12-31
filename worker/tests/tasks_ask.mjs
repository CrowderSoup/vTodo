// Encodes the List/Board island's Ask wire bytes for JS checks: 8-byte schema fingerprint, then a
// little-endian u64 variant tag and each field in declaration order.
const SCHEMA = Buffer.from("92121ca614a81887", "hex");
const u32 = (n) => { const b = Buffer.alloc(4); b.writeUInt32LE(n); return b; };
const u64 = (n) => { const b = Buffer.alloc(8); b.writeBigUInt64LE(BigInt(n)); return b; };
const i64 = (n) => { const b = Buffer.alloc(8); b.writeBigInt64LE(BigInt(n)); return b; };
const bool = (v) => Buffer.from([v ? 1 : 0]);
const str = (s) => { const b = Buffer.from(s, "utf8"); return Buffer.concat([u32(b.length), b]); };
const vec = (items, put) => Buffer.concat([u32(items.length), ...items.map(put)]);
const ask = (tag, ...fields) => Buffer.concat([SCHEMA, u64(tag), ...fields]);
const view = (v) => u64(v === "board" ? 1 : 0);
const page = (p) => Buffer.concat([view(p.view), i64(p.board_id)]);
const fieldValues = (f) => Buffer.concat([str(f.key), vec(f.values ?? [], str)]);
const pick = ({ tags = [], exclude_tags = [], due = [], q = "", show_done = true, fields = [], drop = "" } = {}) =>
	Buffer.concat([vec(tags, str), vec(exclude_tags, str), vec(due, str), str(q), bool(show_done), vec(fields, fieldValues), str(drop)]);
const LAYOUT = ["group", "columns", "sort", "direction", "properties"];
const layout = (kind, value) => {
	const tag = LAYOUT.indexOf(kind);
	if (tag < 0) throw new Error(`layout ${kind}`);
	return Buffer.concat([u64(tag), tag === 4 ? vec(value, str) : str(value)]);
};
const BULK = ["move", "due", "status", "complete"];
const bulkAction = (action) => {
	const tag = BULK.indexOf(action);
	if (tag < 0) throw new Error(`bulk ${action}`);
	return u64(tag);
};

export const askLoad = (p) => ask(0, page(p));
export const askFilter = (p, value = {}) => ask(1, page(p), pick(value));
export const askAddTag = (p, tag) => ask(2, page(p), str(tag));
export const askExcludeTag = (p, tag) => ask(3, page(p), str(tag));
export const askLayout = (p, kind, value) => ask(4, page(p), layout(kind, value));
export const askGroupToggle = (p, key) => ask(5, page(p), str(key));
export const askLaneHide = (p, laneKey) => ask(6, page(p), str(laneKey));
export const askSavedSave = (p, name) => ask(7, page(p), str(name));
export const askSavedLoad = (p, pk) => ask(8, page(p), i64(pk));
export const askSavedDelete = (p, pk) => ask(9, page(p), i64(pk));
export const askArchiveDone = (p) => ask(10, page(p));
export const askMove = (p, taskId, newStatus, fieldLane = "") => ask(11, page(p), i64(taskId), str(newStatus), str(fieldLane));
export const askDelete = (p, taskId) => ask(12, page(p), i64(taskId));
export const askReorder = (p, order) => ask(13, page(p), vec(order, i64));
export const askBulk = (p, taskIds, action, { destination = "", due = "", dueDate = "", status = "" } = {}) =>
	ask(14, page(p), vec(taskIds, i64), bulkAction(action), str(destination), str(due), str(dueDate), str(status));
