package com.crowdersoup.vtodo;

import android.content.Context;
import android.util.Log;

import java.io.IOException;

import io.sentry.ISpan;
import io.sentry.Sentry;
import io.sentry.SentryEvent;
import io.sentry.SentryLevel;
import io.sentry.SpanStatus;
import io.sentry.TransactionOptions;
import io.sentry.android.core.SentryAndroid;
import io.sentry.protocol.Message;

/**
 * Crashes, in Java and in Blood, failed API calls and how long each call takes, sent to GlitchTip (errors.crowder.cloud).
 * Only builds with an address for it send anything (build.sh). Never sent: what tasks say, tokens, or who the person is.
 */
final class Telemetry {
    private Telemetry() {}

    interface Call {
        Server.Answer send(ISpan span) throws IOException;
    }

    static void start(Context context) {
        if (Made.REPORTS.isEmpty()) return;
        SentryAndroid.init(context, options -> {
            options.setDsn(Made.REPORTS);
            options.setRelease("vtodo-android@" + Made.VERSION);
            options.setEnvironment(Made.IS_TRIAL ? "debug" : "production");
            options.setTag("component", "android");
            options.setSendDefaultPii(false);
            options.setTracesSampleRate(1.0);
            // GlitchTip has no sessions.
            options.setEnableAutoSessionTracking(false);
            // Android keeps the trace of a crash in Blood, which goes out when the app starts again.
            options.setTombstoneEnabled(true);
            options.setEnableNdk(false);
            // These need libraries that the app doesn't have, or say more than is needed.
            options.setEnableAutoActivityLifecycleTracing(false);
            options.setEnableUserInteractionTracing(false);
            options.setEnableUserInteractionBreadcrumbs(false);
        });
    }

    /** Times a request. `path` loses its numbers, so that the same calls are counted together. */
    static Server.Answer timed(String method, String path, Call call) throws IOException {
        String name = method + " " + path.replaceAll("\\?.*", "").replaceAll("/\\d+", "/{id}");
        TransactionOptions options = new TransactionOptions();
        options.setBindToScope(false);
        ISpan span = Sentry.startTransaction(name, "http.client", options);
        try {
            Server.Answer answer = call.send(span);
            span.setData("http.response.status_code", answer.status);
            span.finish(SpanStatus.fromHttpStatusCode(answer.status, SpanStatus.UNKNOWN_ERROR));
            if (answer.status >= 500) failed(name, answer.status);
            return answer;
        } catch (IOException e) {
            // Having no connection is no mistake in the app.
            span.finish(SpanStatus.UNAVAILABLE);
            throw e;
        }
    }

    private static void failed(String name, int status) {
        Message message = new Message();
        message.setMessage(name + " answered " + status);
        SentryEvent event = new SentryEvent();
        event.setMessage(message);
        event.setLevel(SentryLevel.ERROR);
        event.setTag("http.status_code", Integer.toString(status));
        Sentry.captureEvent(event);
    }

    /** Something went wrong that the app can go on after. */
    static void note(String what, Exception e) {
        Log.w("vtodo", what, e);
        Sentry.captureException(e);
    }
}
