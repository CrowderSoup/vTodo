package com.crowdersoup.vtodo;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;
import android.service.notification.StatusBarNotification;
import android.text.format.DateFormat;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.time.LocalDate;
import java.time.LocalTime;
import java.time.ZoneId;
import java.util.Date;
import java.util.HashSet;
import java.util.Set;

/** A notification when a task with a time comes due. The app in Blood says which, and when to ask it again (core/reminders.blood). */
final class Reminders {
    private static final String CHANNEL = "reminders";
    private static final String SHOWN = "shown";
    /** Minutes, after which nobody asks any more whether a reminder was shown. */
    private static final long A_DAY = 24 * 60;

    private Reminders() {}

    /** True when the person has any reminders, now or later. */
    static boolean show(Context context, JSONObject wish) throws JSONException {
        setAlarm(context, wish.isNull("next") ? null : wish.getLong("next"));
        SharedPreferences kept = kept(context);
        Set<String> shown = new HashSet<>();
        long now = LocalDate.now().toEpochDay() * A_DAY + LocalTime.now().toSecondOfDay() / 60;
        for (String one : kept.getStringSet(SHOWN, Set.of())) {
            if (Long.parseLong(one.substring(one.indexOf('@') + 1)) > now - A_DAY) shown.add(one);
        }
        JSONArray due = wish.getJSONArray("due");
        boolean isAllowed = notifications(context).areNotificationsEnabled();
        for (int i = 0; isAllowed && i < due.length(); i++) {
            JSONObject one = due.getJSONObject(i);
            long task = one.getLong("task");
            String trouble = one.getString("trouble");
            // Why a tick was refused goes to who ticked outside the app. In the app it is on the page.
            boolean isAnswer = !trouble.isEmpty() && kept.getLong("ticked", 0) == task;
            if (!trouble.isEmpty() && !isAnswer) continue;
            if (shown.add(task + "@" + one.getLong("at")) || isAnswer) notify(context, one, now);
            if (isAnswer) kept.edit().remove("ticked").apply();
        }
        kept.edit().putStringSet(SHOWN, shown).apply();
        takeDown(context, wish.getJSONArray("open"));
        return due.length() > 0 || !wish.isNull("next");
    }

    /** The person ticked this task off on its reminder or on the widget. */
    static void ticked(Context context, long task) {
        kept(context).edit().putLong("ticked", task).apply();
        notifications(context).cancel(Long.toString(task), 0);
    }

    static void clear(Context context) {
        setAlarm(context, null);
        takeDown(context, new JSONArray());
        kept(context).edit().clear().apply();
    }

    private static void setAlarm(Context context, Long minutes) {
        AlarmManager alarms = context.getSystemService(AlarmManager.class);
        PendingIntent ring = PendingIntent.getBroadcast(context, 0, new Intent(context, WakeReceiver.class),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        if (minutes == null) {
            alarms.cancel(ring);
        } else if (Build.VERSION.SDK_INT < 31 || alarms.canScheduleExactAlarms()) {
            alarms.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, moment(minutes), ring);
        } else {
            alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, moment(minutes), ring);
        }
    }

    /** Which moment the phone's clock shows this at. */
    private static long moment(long minutes) {
        LocalTime time = LocalTime.ofSecondOfDay(Math.floorMod(minutes, A_DAY) * 60);
        return LocalDate.ofEpochDay(Math.floorDiv(minutes, A_DAY)).atTime(time).atZone(ZoneId.systemDefault()).toInstant().toEpochMilli();
    }

    private static void takeDown(Context context, JSONArray open) {
        Set<String> tasks = new HashSet<>();
        for (int i = 0; i < open.length(); i++) tasks.add(Long.toString(open.optLong(i)));
        for (StatusBarNotification one : notifications(context).getActiveNotifications()) {
            if (one.getTag() != null && !tasks.contains(one.getTag())) notifications(context).cancel(one.getTag(), one.getId());
        }
    }

    private static void notify(Context context, JSONObject reminder, long now) throws JSONException {
        NotificationManager manager = notifications(context);
        NotificationChannel channel = new NotificationChannel(CHANNEL, context.getString(R.string.reminders), NotificationManager.IMPORTANCE_HIGH);
        channel.setDescription(context.getString(R.string.reminders_about));
        manager.createNotificationChannel(channel);

        long task = reminder.getLong("task");
        long at = reminder.getLong("at");
        String words = reminder.getString("trouble");
        if (words.isEmpty()) {
            words = (at < now ? "Was due " : "Due ") + DateFormat.getTimeFormat(context).format(new Date(moment(at)));
            if (!reminder.getString("place").isEmpty()) words += " · " + reminder.getString("place");
        }
        int flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
        PendingIntent open = PendingIntent.getActivity(context, 0, MainActivity.opening(context, task), flags);
        PendingIntent done = PendingIntent.getBroadcast(context, 0, WakeReceiver.ticking(context, task), flags);
        manager.notify(Long.toString(task), 0, new Notification.Builder(context, CHANNEL)
                .setSmallIcon(R.drawable.ic_notification)
                .setColor(context.getColor(R.color.teal))
                .setContentTitle(reminder.getString("title"))
                .setContentText(words)
                .setStyle(new Notification.BigTextStyle().bigText(words))
                .setCategory(Notification.CATEGORY_REMINDER)
                .setWhen(moment(at))
                .setShowWhen(true)
                .setAutoCancel(true)
                .setContentIntent(open)
                .addAction(new Notification.Action.Builder(null, context.getString(R.string.done), done).build())
                .build());
    }

    private static NotificationManager notifications(Context context) {
        return context.getSystemService(NotificationManager.class);
    }

    private static SharedPreferences kept(Context context) {
        return context.getSharedPreferences("phone", Context.MODE_PRIVATE);
    }

    static Uri address(long task) {
        // Android takes two intents for the same when only their extras differ.
        return Uri.parse("vtodo-task:" + task);
    }
}
