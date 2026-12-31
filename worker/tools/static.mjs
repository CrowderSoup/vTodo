// Packs static/ and build/islands.wasm into build/static.mjs under hashed names, with the url()s in CSS and
// blood-boot's own imports rewritten to them, and writes app/web/assets_gen.blood so pages use those
// /static/<hashed> addresses. The names are made as Django's ManifestStaticFilesStorage makes them.
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const dir = path.join(root, "static");
const out = path.join(root, "build");
fs.mkdirSync(out, { recursive: true });

// WhiteNoise's MediaTypes adds charset="utf-8" for text/* and application/javascript/json.
const TYPES = {
	".css": 'text/css; charset="utf-8"',
	".js": 'text/javascript; charset="utf-8"',
	".json": "application/json",
	".svg": "image/svg+xml",
	".png": "image/png",
	".jpg": "image/jpeg",
	".jpeg": "image/jpeg",
	".webp": "image/webp",
	".woff2": "font/woff2",
	".mp4": "video/mp4",
	".md": 'text/markdown; charset="utf-8"',
	".ico": "image/x-icon",
	".wasm": "application/wasm",
	".txt": 'text/plain; charset="utf-8"',
};
const COMPRESSIBLE = /^(text\/|application\/(json|javascript|xml|manifest|wasm)|image\/svg)/;
function walk(at, rel = "") {
	const found = [];
	for (const e of fs.readdirSync(at, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
		if (e.name.startsWith(".")) continue;
		const r = rel ? `${rel}/${e.name}` : e.name;
		const p = path.join(at, e.name);
		if (e.isDirectory()) found.push(...walk(p, r));
		else if (e.isFile()) found.push([r, p]);
	}
	return found;
}
const md5_12 = (buf) => createHash("md5").update(buf).digest("hex").slice(0, 12);
const entries = [];
for (const [rel, full] of [...walk(dir), ["islands.wasm", path.join(out, "islands.wasm")]]) {
	const bytes = fs.readFileSync(full);
	const ext = path.extname(rel).toLowerCase();
	entries.push({ rel, ext, bytes, type: TYPES[ext] ?? "application/octet-stream" });
}
// Django hashes every file's original bytes first, then rewrites CSS url() references to the
// hashed target and re-hashes the rewritten CSS (up to 5 passes for CSS chains).
const baseHash = new Map();
for (const e of entries) {
	const at = e.rel.lastIndexOf(".");
	baseHash.set(e.rel, `${e.rel.slice(0, at)}.${md5_12(e.bytes)}${e.rel.slice(at)}`);
}
const hashedRel = new Map(baseHash);
const rewrittenBytes = new Map();
const posix = path.posix;
function rewriteCss(rel, text, hashMap) {
	let changed = false;
	const out = text.replace(/url\((['"]?)\s*(.*?)\1\)/g, (whole, quote, rawUrl) => {
		const url = rawUrl;
		if (/^[a-z][a-z0-9+.-]*:/i.test(url) || url.startsWith("//")) return whole;
		if (url.startsWith("/") && !url.startsWith("/static/")) return whole;
		const hashAt = url.indexOf("#");
		const fragment = hashAt >= 0 ? url.slice(hashAt) : "";
		const noFrag = hashAt >= 0 ? url.slice(0, hashAt) : url;
		const queryAt = noFrag.indexOf("?");
		const urlPath = queryAt >= 0 ? noFrag.slice(0, queryAt) : noFrag;
		if (!urlPath) return whole;
		let target;
		if (urlPath.startsWith("/static/")) target = urlPath.slice("/static/".length);
		else target = posix.join(posix.dirname(rel), urlPath);
		target = decodeURIComponent(target);
		const hashed = hashMap.get(target);
		if (!hashed) return whole;
		const parts = urlPath.split("/");
		const transformed = parts.slice(0, -1).concat(hashed.split("/").slice(-1)).join("/");
		changed = true;
		const suffix = (queryAt >= 0 ? noFrag.slice(queryAt) : "") + fragment;
		return `url(${quote}${transformed}${suffix}${quote})`;
	});
	return changed ? { text: out, bytes: Buffer.from(out, "utf8") } : null;
}
// blood-boot imports the other blood-web scripts when a page first needs them.
const boot = entries.find((e) => e.rel === "vendor/blood-web/blood-boot.min.js");
const bootBytes = Buffer.from(boot.bytes.toString("utf8").replace(/"\.\/(blood-[a-z]+\.min\.js)"/g, (whole, name) => {
	const hashed = baseHash.get(`vendor/blood-web/${name}`);
	return hashed ? `"./${posix.basename(hashed)}"` : whole;
}));
rewrittenBytes.set(boot.rel, bootBytes);
hashedRel.set(boot.rel, `vendor/blood-web/blood-boot.min.${md5_12(bootBytes)}.js`);
// The web app manifest names its icons.
const manifest = entries.find((e) => e.rel === "manifest.json");
const manifestBytes = Buffer.from(manifest.bytes.toString("utf8").replace(/"\/static\/([^"]+)"/g, (whole, name) => (baseHash.has(name) ? `"/static/${baseHash.get(name)}"` : whole)));
rewrittenBytes.set(manifest.rel, manifestBytes);
hashedRel.set(manifest.rel, `manifest.${md5_12(manifestBytes)}.json`);
// Iterate CSS files from deepest to shallowest like Django; re-hash after each change.
for (let pass = 0; pass < 5; pass++) {
	let any = false;
	const cssEntries = entries.filter((e) => e.ext === ".css").sort((a, b) => b.rel.split("/").length - a.rel.split("/").length);
	for (const e of cssEntries) {
		const srcText = e.bytes.toString("utf8");
		const curText = rewrittenBytes.has(e.rel) ? rewrittenBytes.get(e.rel).toString("utf8") : srcText;
		const rewritten = rewriteCss(e.rel, curText, hashedRel);
		if (rewritten && rewritten.text !== curText) {
			rewrittenBytes.set(e.rel, rewritten.bytes);
			const at = e.rel.lastIndexOf(".");
			hashedRel.set(e.rel, `${e.rel.slice(0, at)}.${md5_12(rewritten.bytes)}${e.rel.slice(at)}`);
			any = true;
		}
	}
	if (!any) break;
}
const files = {};
const blobs = {};
const blobKey = (bytes) => {
	const key = createHash("sha256").update(bytes).digest("hex");
	if (!Object.hasOwn(blobs, key)) blobs[key] = bytes.toString("base64");
	return key;
};
const assets = [];
for (const e of entries) {
	files[e.rel] = { t: e.type, k: blobKey(e.bytes), h: md5_12(e.bytes), c: COMPRESSIBLE.test(e.type) ? 1 : 0, i: 0, n: e.rel };
	const hrel = hashedRel.get(e.rel);
	const hbytes = rewrittenBytes.get(e.rel) ?? e.bytes;
	if (hrel && hrel !== e.rel) {
		files[hrel] = { t: e.type, k: blobKey(hbytes), h: md5_12(hbytes), c: COMPRESSIBLE.test(e.type) ? 1 : 0, i: 1, n: e.rel };
	}
	assets.push([e.rel, hrel ?? e.rel]);
}
fs.writeFileSync(path.join(out, "static.mjs"), `// Generated by tools/static.mjs. Do not edit.\nexport const staticData = ${JSON.stringify(blobs)};\nexport const staticFiles = ${JSON.stringify(files)};\n`);
// The same as files, which Cloudflare serves without asking the Worker. A name with a hash in it is always the same file, so
// browsers keep it. Others link to our logos and the manifest without one.
const open = path.join(out, "public");
const LINKED = ["logo.png", "logo.svg", "manifest.json"];
fs.rmSync(open, { recursive: true, force: true });
const put = (rel, bytes) => { const at = path.join(open, "static", rel); fs.mkdirSync(path.dirname(at), { recursive: true }); fs.writeFileSync(at, bytes); };
for (const e of entries) {
	put(hashedRel.get(e.rel), rewrittenBytes.get(e.rel) ?? e.bytes);
	if (LINKED.includes(e.rel)) put(e.rel, rewrittenBytes.get(e.rel) ?? e.bytes);
}
const HEADERS = ["/static/*", "  Cache-Control: public, max-age=31536000, immutable", "  Access-Control-Allow-Origin: *", "  X-Content-Type-Options: nosniff"];
for (const rel of LINKED) HEADERS.push(`/static/${rel}`, "  ! Cache-Control", "  Cache-Control: public, max-age=60");
fs.writeFileSync(path.join(open, "_headers"), HEADERS.join("\n") + "\n");
let blood = "/// Generated by tools/static.mjs. Do not edit by hand.\nnamespace vtodo\n\npub fn hashed_asset(path: str) -> str {\n";
for (const [rel, hashed] of assets) {
	blood += `    if path == ${JSON.stringify(rel)} { return ${JSON.stringify(hashed)} }\n`;
}
blood += "    path.clone()\n}\n";
fs.writeFileSync(path.join(root, "app", "web", "assets_gen.blood"), blood);
console.log(`static: ${entries.length} files -> build/static.mjs (${Object.keys(files).length} names)`);
