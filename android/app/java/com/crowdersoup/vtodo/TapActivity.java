package com.crowdersoup.vtodo;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;

/** A touch on the widget's list. All of a list's touches have to go to one place, which is this, and nobody sees it. */
public final class TapActivity extends Activity {
    private static final String TICKS = "ticks";

    static Intent any(Context context) {
        return new Intent(context, TapActivity.class);
    }

    static Intent on(long task, boolean ticks) {
        return new Intent().setData(Reminders.address(task)).putExtra(TICKS, ticks);
    }

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        Intent touch = getIntent();
        if (touch.getData() != null) {
            long task = Long.parseLong(touch.getData().getSchemeSpecificPart());
            if (touch.getBooleanExtra(TICKS, false)) sendBroadcast(WakeReceiver.ticking(this, task)); else startActivity(MainActivity.opening(this, task));
        }
        finish();
    }
}
