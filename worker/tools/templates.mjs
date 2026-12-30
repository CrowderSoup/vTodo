// Compiles templates/ into app/web/templates_gen.blood, which is part of the module: a Worker has no disk to read them from.
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { blood } from "./blood.mjs";

const root = path.join(import.meta.dirname, "..");
const names = readdirSync(path.join(root, "templates"), { recursive: true }).filter((n) => n.endsWith(".html")).sort();
const tool = path.join(root, "build", "compile_templates"), program = path.join(root, "build", "templates.bin");
const generated = path.join(root, "app", "web", "templates_gen.blood");
const write = (count, literal) => writeFileSync(generated, `/// Written by tools/templates.mjs from templates/. Don't edit.
namespace vtodo

/// Every template, compiled (dtl.Program).
pub const TEMPLATES: [u8; ${count}] = b"${literal}"
`);
mkdirSync(path.dirname(tool), { recursive: true });
// Blood builds nothing in a workspace where a name is missing.
if (!existsSync(generated)) write(1, "0");
blood("build", "compile_templates", "-o", tool);
try { execFileSync(tool, ["templates", program, ...names], { cwd: root, stdio: "inherit" }); } catch { process.exit(1); }
const bytes = readFileSync(program);
const literal = Array.from(bytes, (b) => (b >= 32 && b < 127 && b !== 34 && b !== 92 ? String.fromCharCode(b) : `\\x${b.toString(16).padStart(2, "0")}`)).join("");
write(bytes.length, literal);
console.log(`templates: ${names.length} files, ${bytes.length} bytes compiled`);
