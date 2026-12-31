// Makes build/: the Worker's module (app.wasm) and the browser's (islands.wasm) from the Blood code, and the static
// files. Before that, what is made from other files: the schema and gate_exempt.mjs.
import { execFileSync } from "node:child_process";
import { mkdirSync, renameSync } from "node:fs";
import path from "node:path";
import { blood } from "./blood.mjs";

const root = path.join(import.meta.dirname, "..");
const build = path.join(root, "build");
const run = (step) => execFileSync(process.execPath, [path.join(import.meta.dirname, `${step}.mjs`)], { cwd: root, stdio: "inherit" });
const compile = (name, file, ...options) => {
	const made = path.join(build, `${process.pid}.${file}`);
	blood("build", name, "--target", "wasm32-unknown-unknown", "--emit", "cdylib", ...options, "-o", made);
	renameSync(made, path.join(build, file));
};

mkdirSync(build, { recursive: true });
run("gen_gate");
run("gen_schema");
compile("vtodo_browser", "islands.wasm", "--opt", "z", "--lto", "full");
// Packs islands.wasm too, and tells the Blood code the names of the files, so it goes before the Worker's module.
run("static");
compile("vtodo_worker", "app.wasm");
compile("vtodo_steps", "steps.wasm", "--opt", "z", "--lto", "full");
