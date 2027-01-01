package com.crowdersoup.vtodo;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** A reminder's alarm, its Done button, a tick on the widget, and what makes Android forget alarms or moves the clock. */
public final class WakeReceiver extends BroadcastReceiver {
    private static final String TICK = "com.crowdersoup.vtodo.TICK";

    static Intent ticking(Context context, long task) {
        return new Intent(context, WakeReceiver.class).setAction(TICK).setData(Reminders.address(task)).addFlags(Intent.FLAG_RECEIVER_FOREGROUND);
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        // Android gives a receiver ten seconds. A tick that takes longer is on disk, and SyncJob goes on with it.
        PendingResult result = goAsync();
        if (TICK.equals(intent.getAction())) {
            long task = Long.parseLong(intent.getData().getSchemeSpecificPart());
            Reminders.ticked(context, task);
            Orders.tell(Orders.FINISH, Orders.object("task", task, "key", SignIn.random()), new Wake(result));
            return;
        }
        if (Intent.ACTION_MY_PACKAGE_REPLACED.equals(intent.getAction())) OldApp.clear(context);
        if (Orders.isSignedIn()) SyncJob.plan(context);
        Orders.tell(0, Orders.object(), new Wake(result));
    }
}
