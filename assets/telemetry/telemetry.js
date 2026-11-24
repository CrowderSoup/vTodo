// Browser errors and page/request traces to GlitchTip (errors.crowder.cloud,
// project vtodo-web). templates/base.html loads this only when
// SENTRY_BROWSER_DSN is set, with the settings on this script's data
// attributes. The page-load trace continues the server's (the sentry-trace
// and baggage meta tags), and htmx's requests to this site carry the trace
// on, so one trace runs from the click through Django to the database.
import { browserTracingIntegration, init } from "@sentry/browser";

const script = document.currentScript;
const dsn = script?.dataset.dsn;

if (dsn) {
  init({
    dsn,
    release: script.dataset.release || undefined,
    environment: script.dataset.environment || "production",
    // GlitchTip reads transactions, not v11's default streamed spans, and
    // has no sessions.
    traceLifecycle: "static",
    integrations: (defaults) => [
      ...defaults.filter((integration) => integration.name !== "BrowserSession"),
      browserTracingIntegration(),
    ],
    tracesSampleRate: 1.0,
    // Only vTodo's own requests get trace headers (not vUpload's bucket).
    tracePropagationTargets: [/^\//, new RegExp(`^${location.origin.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`)],
    sendDefaultPii: false,
  });
}
