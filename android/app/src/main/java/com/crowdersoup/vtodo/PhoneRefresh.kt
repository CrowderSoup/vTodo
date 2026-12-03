package com.crowdersoup.vtodo

import android.content.Context
import com.crowdersoup.vtodo.notify.rescheduleReminders
import com.crowdersoup.vtodo.widget.refreshTodayWidget

/**
 * After a sync, an edit, a sign-in or sign-out: bring the parts of the phone
 * outside the app up to date with the tasks it now has (the Today widget and
 * the due-time reminders).
 */
suspend fun refreshOnPhone(context: Context) {
    refreshTodayWidget(context)
    rescheduleReminders(context)
}
