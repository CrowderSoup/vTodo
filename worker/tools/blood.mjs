// Runs the pinned Blood 0.0.19 toolchain (same version as vSuite-blood/common) for native tests.
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import os from "node:os";
import path from "node:path";
const pinned = path.join(os.homedir(), ".blood", "toolchains", "v0.0.19", "blood");
const bin = existsSync(pinned) ? pinned : "blood";
const r = spawnSync(bin, process.argv.slice(2), { stdio: "inherit" });
process.exit(r.status ?? 1);
