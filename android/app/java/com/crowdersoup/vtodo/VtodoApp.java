package com.crowdersoup.vtodo;

import android.app.Application;

/** Made before anything else in the process, whatever started it: a touch, the widget, an alarm or a job. */
public final class VtodoApp extends Application {
    static {
        System.loadLibrary("vtodo");
    }

    @Override
    public void onCreate() {
        super.onCreate();
        Telemetry.start(this);
        Orders.open(this);
    }
}
