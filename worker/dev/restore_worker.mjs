// Test-only local Worker for dev/check_restore.py: persistent state, fixed port, closed.
import { start } from "./local.mjs";

const [persist, portText] = process.argv.slice(2);
const port = Number(portText);
const ctx = await start({ persist, port, autoOpen: false, env: { TEST_MODE: "1" } });
await ctx.mf.ready;
const stop = async () => { try { await ctx.mf.dispose(); } finally { process.exit(0); } };
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
setInterval(() => {}, 1 << 30);
