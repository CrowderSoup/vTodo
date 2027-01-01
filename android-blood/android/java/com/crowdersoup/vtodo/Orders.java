package com.crowdersoup.vtodo;

import android.content.Context;
import android.net.Uri;
import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.GeneralSecurityException;
import java.time.LocalDate;
import java.time.LocalTime;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Does what the app in Blood asks (android/wire.blood), and tells it how that went. */
final class Orders {
    // The numbers of what is told, as in wire.blood.
    static final int BEGIN = 1;
    static final int CLOCK = 2;
    static final int REPLY = 3;
    private static final int SIGNED_IN = 4;
    private static final int NOT_SIGNED_IN = 5;
    static final int OPEN = 6;
    static final int PICKED_DAY = 7;
    static final int PICKED_TIME = 8;
    static final int FINISH = 9;
    static final int REFRESH = 10;
    static final int CARET = 11;

    /** The screen that is there now, if any. */
    interface Screen {
        void tell(int what, JSONObject data);

        /** Tells what the clock shows now, which also makes the app ask the server for news. */
        void tellClock();

        void browse(Uri page);

        void pickDay(long day);

        void pickTime(int minute);

        /** The person has a task with a time, so asking for notifications makes sense. */
        void wantsReminders();
    }

    private static final ExecutorService network = Executors.newFixedThreadPool(4);
    /** What is kept is written in the order in which it was asked. */
    private static final ExecutorService files = Executors.newSingleThreadExecutor();
    private static Context context;
    private static Vault vault;
    private static File kept;
    private static volatile Screen screen;
    /** The app that may keep things: the one that began last. */
    private static volatile String current = "";

    private Orders() {}

    static void open(Context app) {
        context = app;
        vault = new Vault(app);
        kept = new File(app.getNoBackupFilesDir(), "tasks.json");
    }

    /** From now on this screen does everything. */
    static synchronized JSONObject beginScreen(Screen now) {
        String run = SignIn.random();
        screen = now;
        current = run;
        Quiet.stop();
        if (isSignedIn()) SyncJob.plan(context);
        return beginning(run);
    }

    static synchronized boolean beginQuiet(String run) {
        if (screen != null) return false;
        current = run;
        return true;
    }

    static synchronized void hide(Screen gone) {
        if (screen == gone) screen = null;
    }

    static JSONObject beginning(String run) {
        JSONObject begin = clock();
        put(begin, "run", run, "is_signed_in", isSignedIn(), "kept", keptTasks());
        return begin;
    }

    static JSONObject clock() {
        return object("day", LocalDate.now().toEpochDay(), "minute", LocalTime.now().toSecondOfDay() / 60);
    }

    static boolean isSignedIn() {
        return vault.has(Vault.TOKEN);
    }

    /** After everything that was asked to be kept before. */
    private static String keptTasks() {
        try {
            return files.submit(() -> kept.exists() ? new String(Files.readAllBytes(kept.toPath()), StandardCharsets.UTF_8) : "").get();
        } catch (ExecutionException | InterruptedException e) {
            Telemetry.note("Couldn't read the tasks", e);
            return "";
        }
    }

    static void afterKeeping(Runnable done) {
        files.execute(done);
    }

    /** False when there is no screen. */
    static boolean wakeScreen(int what, JSONObject data) {
        Screen now = screen;
        if (now == null) return false;
        now.tellClock();
        if (what == FINISH) now.tell(what, data);
        return true;
    }

    /** Tells whichever app there is. `done` runs when Android may end the process. */
    static void tell(int what, JSONObject data, Runnable done) {
        if (wakeScreen(what, data)) afterKeeping(done); else Quiet.tell(what, data, done);
    }

    static boolean toScreen(int what, JSONObject data) {
        Screen now = screen;
        if (now == null) return false;
        now.tell(what, data);
        return true;
    }

    /** Called from bridge.c, on the thread of the app that asks. */
    static void take(byte[] text) {
        try {
            JSONObject wish = new JSONObject(new String(text, StandardCharsets.UTF_8));
            String body = wish.getString("body");
            Screen now = screen;
            switch (wish.getString("what")) {
                case "send": network.execute(() -> send(wish)); break;
                case "keep": files.execute(() -> keep(wish)); break;
                case "forget": files.execute(Orders::forget); break;
                case "sign-out": files.execute(Orders::signOut); break;
                case "rest": Quiet.rest(wish.getString("run")); break;
                case "sign-in": network.execute(Orders::startSignIn); break;
                case "token": network.execute(() -> signInWith(body)); break;
                case "browse": if (now != null) now.browse(Uri.parse(body)); break;
                case "pick-day": if (now != null) now.pickDay(wish.getLong("number")); break;
                case "pick-time": if (now != null) now.pickTime(wish.getInt("number")); break;
                default: throw new JSONException("unknown wish");
            }
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
    }

    private static void send(JSONObject wish) {
        int status = 0;
        String body = "";
        try {
            String token = vault.get(Vault.TOKEN);
            if (token == null) {
                // The phone can't open it any more, which is the same as a token that the server doesn't know.
                status = 401;
            } else {
                String method = wish.getString("method");
                String path = wish.getString("path");
                Server.Answer answer = Telemetry.timed(method, path, span -> {
                    Server server = new Server(method, Server.ADDRESS + path).with("Authorization", "Token " + token)
                            .with("sentry-trace", span.toSentryTrace().getValue());
                    if (!wish.isNull("space")) server.with("X-Workspace-Id", wish.optString("space"));
                    if (!wish.optString("key").isEmpty()) server.with("Idempotency-Key", wish.optString("key"));
                    return server.send(Server.JSON, method.equals("GET") || method.equals("DELETE") ? null : wish.optString("body"));
                });
                status = answer.status;
                body = answer.body;
            }
        } catch (IOException e) {
            Log.i("vtodo", "No answer: " + e.getClass().getSimpleName());
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        JSONObject heard = object("run", wish.optString("run"), "ticket", wish.optLong("ticket"), "status", status, "body", body);
        if (!toScreen(REPLY, heard)) Quiet.answer(heard);
    }

    private static void keep(JSONObject wish) {
        // Someone who signed out meanwhile leaves nothing behind, and neither does an app that another has taken over from.
        if (!isSignedIn() || !current.equals(wish.optString("run"))) return;
        try {
            Vault.write(kept, wish.getString("body").getBytes(StandardCharsets.UTF_8));
            TodayWidget.show(context, wish.getJSONArray("widget"));
            boolean hasReminders = Reminders.show(context, wish);
            SyncJob.soon(context, wish.getBoolean("is_waiting"));
            Screen now = screen;
            if (hasReminders && now != null) now.wantsReminders();
        } catch (IOException e) {
            Telemetry.note("Couldn't keep the tasks", e);
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
    }

    private static void forget() {
        vault.remove(Vault.TOKEN);
        kept.delete();
        TodayWidget.show(context, null);
        Reminders.clear(context);
        SyncJob.stop(context);
    }

    /** The phone forgets at once. That the server does too is only tried: without a connection its token stays valid there. */
    private static void signOut() {
        String token = vault.get(Vault.TOKEN);
        forget();
        if (token == null) return;
        network.execute(() -> {
            try {
                new Server("POST", Server.ADDRESS + "/api/v1/auth/sign-out/").with("Authorization", "Token " + token).send(Server.JSON, "{}");
            } catch (IOException e) {
                Log.i("vtodo", "The server didn't hear of signing out");
            }
        });
    }

    private interface Step {
        void run() throws IOException, JSONException, GeneralSecurityException, SignIn.Refused;
    }

    private static void startSignIn() {
        trying(() -> {
            Uri page = SignIn.start(vault);
            Screen now = screen;
            if (now != null) now.browse(page);
        });
    }

    static void finishSignIn(Uri returned) {
        network.execute(() -> trying(() -> {
            SignIn.finish(vault, returned);
            signedIn();
        }));
    }

    private static void signInWith(String token) {
        trying(() -> {
            SignIn.check(vault, token);
            signedIn();
        });
    }

    private static void signedIn() {
        SyncJob.plan(context);
        toScreen(SIGNED_IN, new JSONObject());
    }

    private static void trying(Step step) {
        try {
            step.run();
        } catch (SignIn.Refused e) {
            // An address that some other app opened doesn't sign anybody out.
            if (!isSignedIn()) notSignedIn(e.getMessage());
        } catch (IOException e) {
            notSignedIn("Couldn't reach vTodo. Check your connection.");
        } catch (JSONException | GeneralSecurityException e) {
            Telemetry.note("Signing in failed", e);
            notSignedIn("Signing in didn't work. Try again.");
        }
    }

    static void notSignedIn(String why) {
        toScreen(NOT_SIGNED_IN, object("why", why));
    }

    static JSONObject object(Object... pairs) {
        JSONObject o = new JSONObject();
        put(o, pairs);
        return o;
    }

    static void put(JSONObject o, Object... pairs) {
        try {
            for (int i = 0; i < pairs.length; i += 2) o.put((String) pairs[i], pairs[i + 1]);
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
    }
}
