package com.crowdersoup.vtodo;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.res.Configuration;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.View;

import org.bloodlang.ui.BloodView;
import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.time.LocalTime;

/** The window. What is in it is drawn in Blood. */
public final class MainActivity extends Activity implements Orders.Screen {
    static {
        System.loadLibrary("vtodo");
    }

    private BloodView view;
    private boolean hasBegun;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        Orders.open(getApplicationContext());
        // Blends as Android's own views do, so that light text on dark isn't thinner than elsewhere.
        view = new BloodView(this, BloodView.Blending.SRGB);
        view.addOnAttachStateChangeListener(new View.OnAttachStateChangeListener() {
            @Override
            public void onViewAttachedToWindow(View v) {
                begin();
            }

            @Override
            public void onViewDetachedFromWindow(View v) {
                Orders.hide(MainActivity.this);
            }
        });
        view.setDarkStatusBarIcons(!isDark());
        // From Android 15 on, apps always draw behind the system's bars.
        if (Build.VERSION.SDK_INT >= 30) getWindow().setDecorFitsSystemWindows(false);
        setContentView(view);
        if (saved == null) takeReturn(getIntent());
    }

    /** Before the first frame, because it is sent before there is a surface to draw on. */
    private void begin() {
        Orders.show(this);
        tell(Orders.BEGIN, Orders.object("run", SignIn.random(), "day", LocalDate.now().toEpochDay(), "minute", minute(),
                "is_dark", isDark(), "is_signed_in", Orders.isSignedIn(), "kept", Orders.keptTasks()));
        hasBegun = true;
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (hasBegun) tellClock();
    }

    @Override
    public void onConfigurationChanged(Configuration now) {
        super.onConfigurationChanged(now);
        view.setDarkStatusBarIcons(!isDark());
        tellClock();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        takeReturn(intent);
    }

    private void takeReturn(Intent intent) {
        if (SignIn.isReturn(intent.getData())) Orders.finishSignIn(intent.getData());
    }

    private void tellClock() {
        tell(Orders.CLOCK, Orders.object("day", LocalDate.now().toEpochDay(), "minute", minute(), "is_dark", isDark()));
    }

    private static int minute() {
        return LocalTime.now().toSecondOfDay() / 60;
    }

    private boolean isDark() {
        return (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
    }

    @Override
    public void tell(int what, JSONObject data) {
        view.postEvent(what, data.toString().getBytes(StandardCharsets.UTF_8));
    }

    @Override
    public void browse(Uri page) {
        runOnUiThread(() -> {
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, page));
            } catch (ActivityNotFoundException e) {
                Orders.notSignedIn("There is no browser on this phone to sign in with.");
            }
        });
    }
}
