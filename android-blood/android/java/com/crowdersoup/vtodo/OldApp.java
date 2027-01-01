package com.crowdersoup.vtodo;

import android.content.Context;

/** Removes what the Kotlin app that this one replaced (up to 0.4.2) left on the phone, its token above all. */
final class OldApp {
    private OldApp() {}

    static void clear(Context context) {
        for (String database : context.databaseList()) context.deleteDatabase(database);
        for (String name : new String[] {"vtodo_session", "main", "reminders"}) context.deleteSharedPreferences(name);
        SyncJob.stop(context);
    }
}
