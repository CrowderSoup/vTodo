package com.crowdersoup.vtodo.widget;

import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.Context;

import com.crowdersoup.vtodo.Wake;

/** Widgets on home screens belong to a class by its full name, so this one keeps the name that it had in the app before this one. */
public final class TodayWidgetReceiver extends AppWidgetProvider {
    @Override
    public void onUpdate(Context context, AppWidgetManager widgets, int[] ids) {
        Wake.widget(context, goAsync());
    }
}
