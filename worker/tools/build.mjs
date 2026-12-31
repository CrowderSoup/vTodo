// Makes build/: the Worker's module (worker.wasm) and the browser's (islands.wasm) from the Blood code, and the static files.
import { execFileSync } from "node:child_process";
import { mkdirSync, renameSync } from "node:fs";
import path from "node:path";
import { blood } from "./blood.mjs";

const root = path.join(import.meta.dirname, "..");
const build = path.join(root, "build");
const compile = (name, file, ...options) => {
	const made = path.join(build, `${process.pid}.${file}`);
	blood("build", name, "--target", "wasm32-unknown-unknown", "--emit", "cdylib", ...options, "-o", made);
	renameSync(made, path.join(build, file));
};

mkdirSync(build, { recursive: true });
compile("vtodo_browser", "islands.wasm", "--opt", "z", "--lto", "full");
// Takes islands.wasm along, and tells the Blood code the names of the files, so it goes before the Worker's module.
execFileSync(process.execPath, [path.join(import.meta.dirname, "static.mjs")], { stdio: "inherit" });
compile("vtodo_worker", "worker.wasm", "--opt", "z", "--lto", "full");
