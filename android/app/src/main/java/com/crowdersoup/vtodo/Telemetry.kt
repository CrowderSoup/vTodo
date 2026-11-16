package com.crowdersoup.vtodo

import android.app.Application
import io.sentry.android.core.SentryAndroid

/**
 * Crash and error reports, plus traces of API calls, sent to GlitchTip
 * (errors.crowder.cloud). On only in builds with a DSN (CI release builds);
 * see SENTRY_DSN in app/build.gradle.kts.
 *
 * Sent: crashes, ANRs, failed API calls (5xx), and a trace per API call.
 * Not sent: request or response bodies, headers, the person's name or email,
 * or screenshots.
 */
object Telemetry {
    /**
     * URLs that get the trace header, so the server's side of a call joins the
     * trace. Sentry matches each as a whole-URL regex (or a substring).
     */
    val TRACE_TARGETS = listOf("""https://vtodo\.crowdersoup\.com/.*""")

    fun enabled(dsn: String = BuildConfig.SENTRY_DSN): Boolean = dsn.isNotBlank()

    fun release(versionName: String = BuildConfig.VERSION_NAME): String =
        "vtodo-android@" + versionName.substringBefore(' ')

    fun start(app: Application) {
        if (!enabled()) return
        SentryAndroid.init(app) { options ->
            options.dsn = BuildConfig.SENTRY_DSN
            options.release = release()
            options.environment = if (BuildConfig.DEBUG) "debug" else "production"
            // GlitchTip has no sessions.
            options.isEnableAutoSessionTracking = false
            options.isSendDefaultPii = false
            options.tracesSampleRate = 1.0
            options.setTracePropagationTargets(TRACE_TARGETS)
            options.setTag("component", "android")
        }
    }
}
