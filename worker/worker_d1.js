// vTodo is written in Blood, and blood-web's Worker runs it. This only connects the two to Cloudflare.
import module from "./build/steps.wasm";
import { createWorker } from "./host/blood-worker.js";

export default createWorker(module, {
	envKeys: ["VTODO_PUBLIC_URL", "VTODO_OLD_ORIGIN", "VUPLOAD_UPLOAD_ORIGIN", "SENTRY_BROWSER_DSN", "VJOURNAL_URL", "TIME_ZONE", "ADMIN_EMAILS", "SECRET_KEY", "ANTIGEN_ISSUER", "ANTIGEN_CLIENT_ID", "ANTIGEN_CLIENT_SECRET", "ANDROID_APP_LINK_FINGERPRINTS", "VTODO_DEVICE_FLOW_CLIENT_IDS", "DEVICE_AUTH_RATE_LIMIT", "DEVICE_AUTH_RATE_WINDOW", "DEVICE_VERIFY_USER_RATE_LIMIT", "DEVICE_VERIFY_IP_RATE_LIMIT", "DEVICE_VERIFY_RATE_WINDOW"],
});
