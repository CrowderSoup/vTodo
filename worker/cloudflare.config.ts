import { bindings, defineConfig, exports } from "cf/config";

// One SQLite-backed Durable Object holds every vTodo table. No D1 for vTodo.
export default defineConfig({
	worker: {
		name: process.env.VTODO_WORKER || "vtodo-blood",
		compatibilityDate: "2026-12-22",
		entrypoint: "./worker.js",
		exports: {
			Data: exports.durableObject({ storage: "sqlite" }),
		},
		env: {
			VTODO_PUBLIC_URL: bindings.text(process.env.VTODO_PUBLIC_URL || "https://todo.crowder.cloud"),
			VTODO_OLD_ORIGIN: bindings.text(process.env.VTODO_OLD_ORIGIN || "https://vtodo.crowdersoup.com"),
			VTODO_MCP_PUBLIC_URL: bindings.text(process.env.VTODO_MCP_PUBLIC_URL || "https://todo.crowder.cloud/mcp"),
			LOADER_TOKEN: bindings.text(process.env.LOADER_TOKEN || ""),
			LOADER_TESTING: bindings.text(process.env.LOADER_TESTING || ""),
		},
	},
});
