import { defineWranglerConfig } from "wrangler/experimental-config";

// What Cloudflare serves without asking the Worker (tools/static.mjs makes it).
export default defineWranglerConfig({ assetsDirectory: "./build/public" });
