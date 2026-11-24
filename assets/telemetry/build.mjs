// static/telemetry.js: the Sentry browser SDK and its settings
// (telemetry.js), bundled. The site runs without Node, so the result is
// committed. Run from here: npm ci && npm run build
//
// The bundle gets a debug ID (sentry-cli sourcemaps inject, derived from the
// content, so builds are reproducible) and its map goes to maps/, which is
// neither committed nor served. The deploy uploads it to GlitchTip, which
// matches a stack trace in the SDK to its source by that ID.
import { execFileSync } from "node:child_process";
import { mkdir, readFile, rename, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";

import * as esbuild from "esbuild";

const require = createRequire(import.meta.url);
const out = "../../static/telemetry.js";

await esbuild.build({
  entryPoints: ["telemetry.js"],
  bundle: true,
  format: "iife",
  outfile: out,
  minify: true,
  sourcemap: true,
  legalComments: "none",
  target: ["es2022"],
});
execFileSync(require.resolve("@sentry/cli/bin/sentry-cli"), ["sourcemaps", "inject", "--quiet", out], {
  stdio: "inherit",
});
await rm("maps", { recursive: true, force: true });
await mkdir("maps");
await rename(`${out}.map`, "maps/telemetry.js.map");
const code = await readFile(out, "utf8");
await writeFile(out, code.replace(/^\/\/# sourceMappingURL=.*\n?/m, ""));
