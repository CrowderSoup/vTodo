// Makes build/: the module (app.wasm) from the Blood code, and the static files. Before that, what is made from other
// files: the schema and gate_exempt.mjs.
import { execFileSync } from "node:child_process";
import { mkdirSync, renameSync } from "node:fs";
import path from "node:path";
import { blood } from "./blood.mjs";

const root = path.join(import.meta.dirname, "..");
for (const step of ["gen_gate", "gen_schema", "static", "templates"]) execFileSync(process.execPath, [path.join(import.meta.dirname, `${step}.mjs`)], { cwd: root, stdio: "inherit" });
mkdirSync(path.join(root, "build"), { recursive: true });
const made = path.join(root, "build", `app.${process.pid}.wasm`);
blood("build", "vtodo_worker", "--target", "wasm32-unknown-unknown", "--emit", "cdylib", "-o", made);
renameSync(made, path.join(root, "build", "app.wasm"));
