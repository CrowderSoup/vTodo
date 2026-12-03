package com.crowdersoup.vtodo.notify

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.crowdersoup.vtodo.VtodoApp
import com.crowdersoup.vtodo.refreshOnPhone
import com.crowdersoup.vtodo.today.Reminders
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.time.Instant
import java.time.ZoneId

private val receiverScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

/** Runs [block] off the main thread, inside the ~10 seconds a receiver gets. */
private fun BroadcastReceiver.work(block: suspend () -> Unit) {
    val pending = goAsync()
    receiverScope.launch {
        try {
            withTimeoutOrNull(9_000) { block() }
        } finally {
            pending.finish()
        }
    }
}

/** A reminder's alarm, and its Done button. */
class ReminderReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val taskId = intent.data?.schemeSpecificPart?.toLongOrNull() ?: return
        val at = Instant.ofEpochMilli(intent.getLongExtra(EXTRA_AT, 0L))
        if (intent.action == ACTION_DONE) {
            work { complete(context, taskId, at) }
        } else {
            work { fireReminder(context, taskId, at) }
        }
    }

    /**
     * Same as checking it off in the app: it goes to the server's move, so a
     * repeating task comes back with its next due date (and its next reminder).
     */
    private suspend fun complete(context: Context, taskId: Long, at: Instant) {
        val app = context.applicationContext as VtodoApp
        val task = app.graph.repository.findTask(taskId)
        dismissReminder(context, taskId)
        if (task == null) return // already done, or gone
        val result = app.graph.repository.complete(taskId)
        if (result.isFailure) {
            // Put it back with the reason, so the tap isn't lost silently.
            val reminder = Reminders.from(listOf(task), ZoneId.systemDefault()).singleOrNull()
                ?: return
            val reason = result.exceptionOrNull()?.message?.takeIf { it.isNotBlank() } ?: "No connection."
            showReminder(context, reminder, late = reminder.at != at, error = "Couldn't mark it done. $reason")
            return
        }
        refreshOnPhone(context)
    }
}

/**
 * Android drops alarms at reboot, and a clock or time zone change moves when
 * "3:00 PM" is. Set them all again.
 */
class RescheduleRemindersReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            Intent.ACTION_BOOT_COMPLETED,
            Intent.ACTION_MY_PACKAGE_REPLACED,
            Intent.ACTION_TIME_CHANGED,
            Intent.ACTION_TIMEZONE_CHANGED,
            -> work { rescheduleReminders(context) }
        }
    }
}
