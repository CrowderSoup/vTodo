package com.crowdersoup.vtodo;

import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * The app without its screen, for ticks on the widget and on reminders, and for the background. There is one app at a time: while
 * the screen is there it does this work too, and when it opens, this one ends. What was ticked off is on disk by then.
 */
final class Quiet {
    /** Everything here happens on this thread, as the app in Blood has to be used from one. */
    private static final ExecutorService thread = Executors.newSingleThreadExecutor();
    private static final List<Runnable> waiting = new ArrayList<>();
    private static long app;
    private static String run = "";
    private static boolean rests;

    private Quiet() {}

    private static native long open();

    private static native void close(long app);

    private static native void hear(long app, int what, byte[] data);

    /** Tells the app, and runs `done` when nothing is on its way any more. With `what` 0 it only looks at the clock. */
    static void tell(int what, JSONObject data, Runnable done) {
        thread.execute(() -> {
            if (!Orders.isSignedIn()) {
                done.run();
                return;
            }
            if (app == 0 && !begin()) {
                // The screen opened meanwhile.
                Orders.wakeScreen(what, data);
                done.run();
                return;
            }
            waiting.add(done);
            if (what != 0) hearing(what, data);
            if (rests) end();
        });
    }

    /** An answer to a request. */
    static void answer(JSONObject heard) {
        thread.execute(() -> {
            if (app == 0 || !run.equals(heard.optString("run"))) return;
            hearing(Orders.REPLY, heard);
            if (rests) end();
        });
    }

    /** The screen takes over. */
    static void stop() {
        thread.execute(Quiet::end);
    }

    /** Called while the app in Blood hears something, so on this thread. */
    static void rest(String which) {
        if (which.equals(run)) rests = true;
    }

    private static boolean begin() {
        String now = SignIn.random();
        if (!Orders.beginQuiet(now)) return false;
        run = now;
        app = open();
        hearing(Orders.BEGIN, Orders.beginning(run));
        rests = true;
        return true;
    }

    private static void hearing(int what, JSONObject data) {
        rests = false;
        hear(app, what, data.toString().getBytes(StandardCharsets.UTF_8));
    }

    private static void end() {
        if (app != 0) close(app);
        app = 0;
        run = "";
        List<Runnable> all = new ArrayList<>(waiting);
        waiting.clear();
        // Only after what it asked to keep is kept.
        for (Runnable done : all) Orders.afterKeeping(done);
    }
}
