// vTodo is written in Blood, and blood-web's Worker runs it. This only connects the two to Cloudflare.
import module from "./build/steps.wasm";
import { createWorker } from "./host/blood-worker.js";

export default createWorker(module, {
	envKeys: ["VTODO_PUBLIC_URL", "VTODO_OLD_ORIGIN", "VUPLOAD_UPLOAD_ORIGIN", "SENTRY_BROWSER_DSN", "VJOURNAL_URL", "TIME_ZONE", "ADMIN_EMAILS"],
});
