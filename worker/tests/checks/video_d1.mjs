// The front page's video, in parts, as Safari asks for it.
import assert from "node:assert/strict";
import fs from "node:fs";
import { startD1 } from "../d1.mjs";

const dir = new URL("../../build/public/static/landing/", import.meta.url);
const name = fs.readdirSync(dir).find((f) => f.endsWith(".mp4")), whole = fs.readFileSync(new URL(name, dir)), size = whole.length;
const { mf } = await startD1();
try {
	for (const [range, status, start, end] of [["bytes=0-1", 206, 0, 1], ["bytes=1000-1999", 206, 1000, 1999], ["bytes=9000000-", 206, 9000000, size - 1], ["bytes=-500", 206, size - 500, size - 1], ["bytes=5-99999999", 206, 5, size - 1], [undefined, 200, 0, size - 1], ["bytes=-", 200, 0, size - 1], ["bytes=99999999-", 416, 0, -1]]) {
		const r = await mf.dispatchFetch(`https://todo.crowder.cloud/video/landing/${name}`, { headers: range ? { range } : {} });
		const body = Buffer.from(await r.arrayBuffer());
		assert.equal(r.status, status, range);
		assert.ok(body.equals(whole.subarray(start, end + 1)), range);
		assert.equal(r.headers.get("content-range"), status === 206 ? `bytes ${start}-${end}/${size}` : status === 416 ? `bytes */${size}` : null);
	}
	assert.equal((await mf.dispatchFetch("https://todo.crowder.cloud/video/landing/nope.mp4")).status, 404);
	console.log("PASS the video comes in parts");
} finally { await mf.dispose(); }
