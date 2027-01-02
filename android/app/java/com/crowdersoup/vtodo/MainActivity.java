package com.crowdersoup.vtodo;

import android.Manifest;
import android.app.Activity;
import android.app.DatePickerDialog;
import android.app.TimePickerDialog;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.text.Layout;
import android.text.format.DateFormat;
import android.view.View;
import android.view.WindowInsets;
import android.widget.EditText;

import org.bloodlang.ui.BloodView;
import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.time.LocalDate;

/** The window. What is in it is drawn in Blood. */
public final class MainActivity extends Activity implements Orders.Screen {
    private BloodView view;
    private boolean hasBegun;
    /** What decided where the caret was when Blood was last told. */
    private String caret;

    /** Opens a task, or the list with 0. */
    static Intent opening(Context context, long task) {
        return new Intent(context, MainActivity.class).setAction(Intent.ACTION_VIEW).setData(Reminders.address(task))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
    }

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        // Blends as Android's own views do, so that light text on dark isn't thinner than elsewhere.
        view = new BloodView(this, BloodView.Blending.SRGB);
        view.addOnAttachStateChangeListener(new View.OnAttachStateChangeListener() {
            @Override
            public void onViewAttachedToWindow(View v) {
                begin(saved == null);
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
        view.getViewTreeObserver().addOnPreDrawListener(() -> {
            tellCaret();
            return true;
        });
    }

    /** Before the first frame, because it is sent before there is a surface to draw on. */
    private void begin(boolean isNew) {
        JSONObject begin = Orders.beginScreen(this);
        Orders.put(begin, "is_dark", isDark());
        tell(Orders.BEGIN, begin);
        hasBegun = true;
        // When Android starts the activity again, what it was first opened with is old.
        if (isNew) open(getIntent());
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
        open(intent);
    }

    /** A link to the website, the widget, a notification, or the way back from signing in. */
    private void open(Intent intent) {
        Uri address = intent.getData();
        if (address == null) return;
        if (SignIn.isReturn(address)) {
            Orders.finishSignIn(address);
            return;
        }
        String task = address.isOpaque() ? address.getSchemeSpecificPart() : address.getQueryParameter("task");
        tell(Orders.OPEN, Orders.object("task", task != null && task.matches("\\d{1,18}") ? Long.parseLong(task) : 0));
    }

    @Override
    public void tellClock() {
        JSONObject clock = Orders.clock();
        Orders.put(clock, "is_dark", isDark());
        tell(Orders.CLOCK, clock);
    }

    /** The page is Blood's, but only Android's text field knows which line is being written. Scrolling by hand isn't undone: it changes none of these. */
    private void tellCaret() {
        if (!(view.findFocus() instanceof EditText) || ((EditText) view.findFocus()).getLayout() == null) {
            caret = null;
            return;
        }
        EditText field = (EditText) view.findFocus();
        Layout lines = field.getLayout();
        int line = lines.getLineForOffset(Math.max(0, field.getSelectionEnd()));
        WindowInsets covered = view.getRootWindowInsets();
        String now = field.getId() + " " + field.getSelectionEnd() + " " + field.length() + " " + line + " " + field.getHeight()
                + " " + (covered == null ? 0 : covered.getSystemWindowInsetBottom());
        if (now.equals(caret)) return;
        caret = now;
        int[] page = new int[2], at = new int[2];
        view.getLocationInWindow(page);
        field.getLocationInWindow(at);
        float zero = at[1] - page[1] + field.getTotalPaddingTop() - field.getScrollY();
        float density = getResources().getDisplayMetrics().density;
        JSONObject seen = Orders.object("top", (zero + lines.getLineTop(line)) / density);
        Orders.put(seen, "bottom", (zero + lines.getLineBottom(line)) / density);
        tell(Orders.CARET, seen);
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
                Orders.notSignedIn("No app on this phone opens that.");
            }
        });
    }

    @Override
    public void pickDay(long day) {
        LocalDate start = LocalDate.ofEpochDay(day);
        runOnUiThread(() -> new DatePickerDialog(this, (picker, year, month, date) ->
                tell(Orders.PICKED_DAY, Orders.object("number", LocalDate.of(year, month + 1, date).toEpochDay())),
                start.getYear(), start.getMonthValue() - 1, start.getDayOfMonth()).show());
    }

    @Override
    public void pickTime(int minute) {
        runOnUiThread(() -> new TimePickerDialog(this, (picker, hour, past) -> tell(Orders.PICKED_TIME, Orders.object("number", hour * 60 + past)),
                minute / 60, minute % 60, DateFormat.is24HourFormat(this)).show());
    }

    /** Asks once. Whoever says no can still turn notifications on in Android's settings. */
    @Override
    public void wantsReminders() {
        if (Build.VERSION.SDK_INT < 33 || checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) return;
        SharedPreferences kept = getPreferences(MODE_PRIVATE);
        if (kept.getBoolean("asked", false)) return;
        runOnUiThread(() -> {
            if (!hasWindowFocus()) return;
            kept.edit().putBoolean("asked", true).apply();
            requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, 1);
        });
    }

    @Override
    public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        tellClock();
    }
}
