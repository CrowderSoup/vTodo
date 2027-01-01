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
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Does what the app in Blood asks (android/wire.blood), and tells it how that went. */
final class Orders {
    // The numbers of what is told, as in wire.blood.
    static final int BEGIN = 1;
    static final int CLOCK = 2;
    private static final int REPLY = 3;
    private static final int SIGNED_IN = 4;
    private static final int NOT_SIGNED_IN = 5;

    /** The screen that is there now, if any. */
    interface Screen {
        void tell(int what, JSONObject data);

        void browse(Uri page);
    }

    private static final ExecutorService network = Executors.newFixedThreadPool(4);
    /** What is kept is written in the order in which it was asked. */
    private static final ExecutorService files = Executors.newSingleThreadExecutor();
    private static volatile Screen screen;
    private static volatile Vault vault;
    private static volatile File kept;

    private Orders() {}

    static void open(Context context) {
        vault = new Vault(context);
        kept = new File(context.getNoBackupFilesDir(), "tasks.json");
    }

    static void show(Screen now) {
        screen = now;
    }

    static void hide(Screen gone) {
        if (screen == gone) screen = null;
    }

    static boolean isSignedIn() {
        return vault.has(Vault.TOKEN);
    }

    static String keptTasks() {
        try {
            return new String(Files.readAllBytes(kept.toPath()), StandardCharsets.UTF_8);
        } catch (IOException e) {
            return "";
        }
    }

    /** Called from bridge.c, on the thread that draws. */
    static void take(byte[] text) {
        try {
            JSONObject wish = new JSONObject(new String(text, StandardCharsets.UTF_8));
            switch (wish.getString("what")) {
                case "send": network.execute(() -> send(wish)); break;
                case "keep": files.execute(() -> keep(wish.optString("body"))); break;
                case "forget": files.execute(Orders::forget); break;
                case "browser": network.execute(Orders::startSignIn); break;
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
                Server server = new Server(wish.getString("method"), Server.ADDRESS + wish.getString("path"))
                        .with("Authorization", "Token " + token);
                if (!wish.isNull("space")) server.with("X-Workspace-Id", wish.getString("space"));
                if (!wish.getString("key").isEmpty()) server.with("Idempotency-Key", wish.getString("key"));
                Server.Answer answer = server.send(Server.JSON, wish.getString("method").equals("GET") ? null : wish.getString("body"));
                status = answer.status;
                body = answer.body;
            }
        } catch (IOException e) {
            Log.i("vtodo", "No answer: " + e.getClass().getSimpleName());
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        tell(REPLY, object("run", wish.optString("run"), "ticket", wish.optLong("ticket"), "status", status, "body", body));
    }

    private static void keep(String tasks) {
        // Someone who signed out meanwhile leaves nothing behind.
        if (!isSignedIn()) return;
        try {
            Vault.write(kept, tasks.getBytes(StandardCharsets.UTF_8));
        } catch (IOException e) {
            Log.w("vtodo", "Couldn't keep the tasks", e);
        }
    }

    private static void forget() {
        vault.remove(Vault.TOKEN);
        kept.delete();
    }

    private static void startSignIn() {
        try {
            Uri page = SignIn.start(vault);
            Screen now = screen;
            if (now != null) now.browse(page);
        } catch (SignIn.Refused e) {
            notSignedIn(e.getMessage());
        } catch (IOException | JSONException | GeneralSecurityException e) {
            Log.w("vtodo", "Couldn't start signing in", e);
            notSignedIn("Couldn't reach vTodo. Check your connection.");
        }
    }

    static void finishSignIn(Uri returned) {
        network.execute(() -> {
            try {
                SignIn.finish(vault, returned);
                tell(SIGNED_IN, new JSONObject());
            } catch (SignIn.Refused e) {
                // An address that some other app opened doesn't sign anybody out.
                if (!isSignedIn()) notSignedIn(e.getMessage());
            } catch (IOException | JSONException | GeneralSecurityException e) {
                Log.w("vtodo", "Couldn't finish signing in", e);
                notSignedIn("Signing in didn't work. Try again.");
            }
        });
    }

    static void notSignedIn(String why) {
        tell(NOT_SIGNED_IN, object("why", why));
    }

    private static void tell(int what, JSONObject data) {
        Screen now = screen;
        if (now != null) now.tell(what, data);
    }

    static JSONObject object(Object... pairs) {
        try {
            JSONObject o = new JSONObject();
            for (int i = 0; i < pairs.length; i += 2) o.put((String) pairs[i], pairs[i + 1]);
            return o;
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
    }
}
