package com.crowdersoup.vtodo.notify

import android.Manifest
import android.annotation.SuppressLint
import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.crowdersoup.vtodo.MainActivity
import com.crowdersoup.vtodo.R
import com.crowdersoup.vtodo.VtodoApp
import com.crowdersoup.vtodo.today.Reminder
import com.crowdersoup.vtodo.today.Reminders
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * Phone notifications at a task's due time (#475). The phone sets an alarm for
 * each of your open tasks with a due time, from what it last synced; there's no
 * push from the server. [rescheduleReminders] runs after every sync and change,
 * at boot and when the clock or time zone changes.
 */
internal const val CHANNEL_REMINDERS = "reminders"
internal const val EXTRA_AT = "at"
internal const val ACTION_DONE = "com.crowdersoup.vtodo.REMINDER_DONE"

private const val PREFS = "reminders"
private const val KEY_SCHEDULED = "scheduled"
private const val KEY_NOTIFIED = "notified"

private val rescheduling = Mutex()

fun createReminderChannel(context: Context) {
    val channel = NotificationChannel(
        CHANNEL_REMINDERS,
        context.getString(R.string.reminders_channel),
        NotificationManager.IMPORTANCE_HIGH,
    ).apply { description = context.getString(R.string.reminders_channel_description) }
    context.getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
}

/** Sets an alarm for each upcoming reminder, cancels the stale ones, and shows any just missed. */
suspend fun rescheduleReminders(context: Context) = withContext(Dispatchers.IO) {
    val app = context.applicationContext as VtodoApp
    rescheduling.withLock {
        val prefs = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val before = prefs.getStringSet(KEY_SCHEDULED, emptySet()).orEmpty()
        val now = Instant.now()
        val signedIn = app.graph.sessionStore.current() != null
        val reminders = if (signedIn) Reminders.from(app.graph.repository.openSnapshot(), ZoneId.systemDefault()) else emptyList()
        val notified = Reminders.pruneNotified(prefs.getStringSet(KEY_NOTIFIED, emptySet()).orEmpty(), now)
        val plan = Reminders.plan(reminders, now, notified)

        val alarms = app.getSystemService(AlarmManager::class.java)
        val keep = plan.schedule.map { it.taskId.toString() }.toSet()
        for (id in before - keep) {
            id.toLongOrNull()?.let { alarmIntent(app, it, null, PendingIntent.FLAG_NO_CREATE) }?.let {
                alarms.cancel(it)
                it.cancel()
            }
        }
        for (reminder in plan.schedule) {
            val pending = alarmIntent(app, reminder.taskId, reminder.at, PendingIntent.FLAG_UPDATE_CURRENT)!!
            val at = reminder.at.toEpochMilli()
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S || alarms.canScheduleExactAlarms()) {
                alarms.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pending)
            } else {
                // Without exact alarms Android may hold it a few minutes.
                alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pending)
            }
        }
        for (reminder in plan.late) showReminder(app, reminder, late = true)

        // Reminders for tasks that are done or gone come down.
        val open = reminders.map { it.taskId }.toSet()
        val manager = NotificationManagerCompat.from(app)
        for (shown in manager.activeNotifications) {
            if (shown.notification.channelId == CHANNEL_REMINDERS && shown.tag?.toLongOrNull() !in open) {
                manager.cancel(shown.tag, shown.id)
            }
        }

        prefs.edit()
            .putStringSet(KEY_SCHEDULED, keep)
            .putStringSet(KEY_NOTIFIED, notified + plan.late.map { it.key })
            .apply()
    }
}

/** The alarm went off: show it if the task is still open and still due then. */
internal suspend fun fireReminder(context: Context, taskId: Long, at: Instant) = withContext(Dispatchers.IO) {
    val app = context.applicationContext as VtodoApp
    if (app.graph.sessionStore.current() == null) return@withContext
    val task = app.graph.repository.findTask(taskId) ?: return@withContext
    val reminder = Reminders.from(listOf(task), ZoneId.systemDefault()).singleOrNull() ?: return@withContext
    // The due time changed since the alarm was set; the reschedule that came
    // with the change has the right one.
    if (reminder.at != at) return@withContext
    rescheduling.withLock {
        val prefs = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val notified = prefs.getStringSet(KEY_NOTIFIED, emptySet()).orEmpty()
        if (reminder.key in notified) return@withLock
        showReminder(app, reminder, late = false)
        prefs.edit().putStringSet(KEY_NOTIFIED, notified + reminder.key).apply()
    }
}

@SuppressLint("MissingPermission") // canNotify checks it first
internal fun showReminder(context: Context, reminder: Reminder, late: Boolean, error: String? = null) {
    if (!canNotify(context)) return
    // VtodoApp makes the channel off the main thread at startup, so an alarm
    // that starts the process can get here first. Making it again is a no-op.
    createReminderChannel(context)
    val clock = reminder.at.atZone(ZoneId.systemDefault())
        .format(DateTimeFormatter.ofPattern("h:mm a", Locale.getDefault()))
    val due = if (late) "Was due $clock" else "Due $clock"
    val text = error ?: listOf(due, reminder.place).filter { it.isNotBlank() }.joinToString(" · ")
    val notification = NotificationCompat.Builder(context, CHANNEL_REMINDERS)
        .setSmallIcon(R.drawable.ic_notification)
        .setContentTitle(reminder.title)
        .setContentText(text)
        .setCategory(NotificationCompat.CATEGORY_REMINDER)
        .setPriority(NotificationCompat.PRIORITY_HIGH)
        .setWhen(reminder.at.toEpochMilli())
        .setShowWhen(true)
        .setAutoCancel(true)
        .setContentIntent(openTaskIntent(context, reminder.taskId))
        .addAction(0, context.getString(R.string.reminder_done), doneIntent(context, reminder))
        .build()
    NotificationManagerCompat.from(context).notify(reminder.taskId.toString(), 0, notification)
}

internal fun dismissReminder(context: Context, taskId: Long) {
    NotificationManagerCompat.from(context).cancel(taskId.toString(), 0)
}

fun canNotify(context: Context): Boolean {
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
        ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
    ) {
        return false
    }
    return NotificationManagerCompat.from(context).areNotificationsEnabled()
}

// The data URI makes each task's PendingIntent its own; extras don't count.
private fun taskUri(taskId: Long) = Uri.parse("vtodo-reminder:$taskId")

private fun alarmIntent(context: Context, taskId: Long, at: Instant?, flags: Int): PendingIntent? {
    val intent = Intent(context, ReminderReceiver::class.java).apply {
        data = taskUri(taskId)
        if (at != null) putExtra(EXTRA_AT, at.toEpochMilli())
    }
    return PendingIntent.getBroadcast(context, 0, intent, flags or PendingIntent.FLAG_IMMUTABLE)
}

private fun openTaskIntent(context: Context, taskId: Long): PendingIntent {
    val intent = Intent(context, MainActivity::class.java).apply {
        action = MainActivity.ACTION_OPEN
        data = taskUri(taskId)
        putExtra(MainActivity.EXTRA_TASK_ID, taskId)
        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
    }
    return PendingIntent.getActivity(
        context,
        0,
        intent,
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
    )
}

private fun doneIntent(context: Context, reminder: Reminder): PendingIntent {
    val intent = Intent(context, ReminderReceiver::class.java).apply {
        action = ACTION_DONE
        data = taskUri(reminder.taskId)
        putExtra(EXTRA_AT, reminder.at.toEpochMilli())
    }
    return PendingIntent.getBroadcast(
        context,
        0,
        intent,
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
    )
}
