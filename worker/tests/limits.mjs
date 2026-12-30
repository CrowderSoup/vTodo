// Cloudflare's limit for an object's storage, which Miniflare doesn't have: a value or a row is at most 2,000,000 bytes.
// https://developers.cloudflare.com/durable-objects/platform/limits/
const MAX = 2_000_000;

export function checkDOValueBytes(label, bytes) {
	if (bytes > MAX) throw new Error(`Durable Object ${label} is ${bytes} bytes; the limit is ${MAX}`);
}

export function checkDORowValues(values) {
	let total = 0;
	for (const v of values) {
		const b = v instanceof Uint8Array || v instanceof ArrayBuffer ? v.byteLength : typeof v === "string" ? Buffer.byteLength(v, "utf8") : 0;
		checkDOValueBytes("value", b);
		total += b;
	}
	if (total > MAX) throw new Error(`Durable Object row is ${total} bytes; the limit is ${MAX}`);
}

export function checkDOValueRows(rows) {
	for (const row of rows) checkDORowValues(row);
}
