// Runs Blood: `node tools/blood.mjs test vtodo`. It is the one that workspace.blood names, when that is installed.
import { spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";

const root = path.join(import.meta.dirname, "..");
const version = /toolchain: "([^"]+)"/.exec(readFileSync(path.join(root, "workspace.blood"), "utf8"))[1];
const installed = path.join(os.homedir(), ".blood", "toolchains", `v${version}`, "blood");

/** Runs it with `args`, and ends this program too when it fails. */
export function blood(...args) {
	const { status, error } = spawnSync(existsSync(installed) ? installed : "blood", args, { cwd: root, stdio: "inherit" });
	if (error) console.error(`Couldn't run Blood ${version}: ${error.message}`);
	if (status !== 0) process.exit(status ?? 1);
}

if (process.argv[1] === import.meta.filename) blood(...process.argv.slice(2));
