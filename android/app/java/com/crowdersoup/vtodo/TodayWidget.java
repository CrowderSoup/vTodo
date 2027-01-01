package com.crowdersoup.vtodo;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Context;
import android.os.Build;
import android.view.View;
import android.widget.RemoteViews;

import com.crowdersoup.vtodo.widget.TodayWidgetReceiver;

import org.json.JSONArray;
import org.json.JSONObject;

/** Draws the widget: what is due today or overdue (core/widget.blood). */
final class TodayWidget {
    /** Before Android 12 a list needs a service of its own. There the widget has as many rows as fit, and doesn't scroll. */
    private static final int MOST_WITHOUT_LIST = 8;

    private TodayWidget() {}

    /** With null when nobody is signed in. */
    static void show(Context context, JSONArray rows) {
        AppWidgetManager widgets = AppWidgetManager.getInstance(context);
        if (widgets == null) return;
        ComponentName widget = new ComponentName(context, TodayWidgetReceiver.class);
        if (widgets.getAppWidgetIds(widget).length > 0) widgets.updateAppWidget(widget, draw(context, rows));
    }

    private static RemoteViews draw(Context context, JSONArray rows) {
        RemoteViews all = new RemoteViews(context.getPackageName(), R.layout.widget);
        all.setOnClickPendingIntent(R.id.top, PendingIntent.getActivity(context, 0, MainActivity.opening(context, 0),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE));
        boolean isEmpty = rows == null || rows.length() == 0;
        all.setTextViewText(R.id.words, context.getString(rows == null ? R.string.widget_sign_in : R.string.widget_empty));
        all.setViewVisibility(R.id.words, isEmpty ? View.VISIBLE : View.GONE);
        all.setViewVisibility(R.id.list, isEmpty ? View.GONE : View.VISIBLE);
        all.removeAllViews(R.id.rows);
        if (isEmpty) return all;
        if (Build.VERSION.SDK_INT < 31) {
            for (int i = 0; i < Math.min(rows.length(), MOST_WITHOUT_LIST); i++) all.addView(R.id.rows, row(context, rows.optJSONObject(i), false));
            return all;
        }
        RemoteViews.RemoteCollectionItems.Builder items = new RemoteViews.RemoteCollectionItems.Builder().setHasStableIds(true).setViewTypeCount(1);
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.optJSONObject(i);
            items.addItem(row.optLong("task"), row(context, row, true));
        }
        all.setRemoteAdapter(R.id.list, items.build());
        // Each row fills in which task it is.
        all.setPendingIntentTemplate(R.id.list, PendingIntent.getActivity(context, 1, TapActivity.any(context),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_MUTABLE));
        return all;
    }

    private static RemoteViews row(Context context, JSONObject row, boolean isInList) {
        long task = row.optLong("task");
        RemoteViews view = new RemoteViews(context.getPackageName(), R.layout.widget_row);
        view.setTextViewText(R.id.title, row.optString("title"));
        view.setTextViewText(R.id.due, row.optString("due"));
        view.setTextColor(R.id.due, context.getColor(row.optBoolean("is_late") ? R.color.danger : R.color.ink_soft));
        view.setTextViewText(R.id.about, row.optString("about"));
        view.setViewVisibility(R.id.about, row.optString("about").isEmpty() ? View.GONE : View.VISIBLE);
        view.setViewVisibility(R.id.tick, row.optBoolean("can_finish") ? View.VISIBLE : View.INVISIBLE);
        view.setContentDescription(R.id.tick, context.getString(R.string.complete, row.optString("title")));
        if (isInList) {
            view.setOnClickFillInIntent(R.id.tick, TapActivity.on(task, true));
            view.setOnClickFillInIntent(R.id.row, TapActivity.on(task, false));
        } else {
            int flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
            view.setOnClickPendingIntent(R.id.tick, PendingIntent.getBroadcast(context, 0, WakeReceiver.ticking(context, task), flags));
            view.setOnClickPendingIntent(R.id.row, PendingIntent.getActivity(context, 0, MainActivity.opening(context, task), flags));
        }
        return view;
    }
}
