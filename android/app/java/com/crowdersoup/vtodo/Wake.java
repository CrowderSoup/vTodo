package com.crowdersoup.vtodo;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.os.Handler;
import android.os.Looper;

/** Ends a broadcast when its work is done, or when its time is nearly over. */
public final class Wake implements Runnable {
    private static final long NEARLY_TEN_SECONDS = 9_000;
    private BroadcastReceiver.PendingResult result;

    Wake(BroadcastReceiver.PendingResult result) {
        this.result = result;
        new Handler(Looper.getMainLooper()).postDelayed(this, NEARLY_TEN_SECONDS);
    }

    @Override
    public synchronized void run() {
        if (result != null) result.finish();
        result = null;
    }

    /** Android wants the widget drawn. */
    public static void widget(Context context, BroadcastReceiver.PendingResult result) {
        Wake done = new Wake(result);
        if (Orders.isSignedIn()) {
            Orders.tell(0, Orders.object(), done);
        } else {
            TodayWidget.show(context, null);
            done.run();
        }
    }
}
