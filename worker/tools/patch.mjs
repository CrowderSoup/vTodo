// Applies the pinned toolchain's patches to artery-workers 0.3.0: the vsuite crypto patch
// (WebCrypto + HMAC) and the small Intl host patch (time zone rules come from Worker Intl).
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const pkg = path.join(root, "node_modules", "artery-workers");
const cryptoAt = path.join(pkg, "artery", "crypto.blood");
const intlAt = path.join(pkg, "artery", "intl.blood");
const hostAt = path.join(pkg, "artery_host", "host.blood");
const patches = [
	{ file: "artery-crypto.patch", check: () => existsSync(cryptoAt) && readFileSync(hostAt, "utf8").includes("artery.Crypto.Live"), want: (shim) => shim.includes("artery_crypto") && existsSync(cryptoAt) },
	{ file: "artery-intl.patch", check: () => existsSync(intlAt) && readFileSync(hostAt, "utf8").includes("artery.Intl.Live"), want: (shim) => shim.includes("artery_intl") && existsSync(intlAt) },
];
if (!existsSync(pkg)) {
	console.error("vtodo patch: node_modules/artery-workers missing; run npm install first");
	process.exit(1);
}
for (const p of patches) {
	if (!p.check()) {
		execFileSync("patch", ["-p1", "-d", pkg, "-i", path.join(root, "patches", p.file)], { stdio: "inherit" });
	}
}
const shim = readFileSync(path.join(pkg, "js", "shim.mjs"), "utf8");
for (const p of patches) {
	if (!p.check() || !p.want(shim)) {
		console.error(`vtodo patch: ${p.file} did not apply cleanly to artery-workers`);
		process.exit(1);
	}
}
