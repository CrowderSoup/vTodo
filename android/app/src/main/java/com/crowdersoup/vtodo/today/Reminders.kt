package com.crowdersoup.vtodo.today

import java.time.Duration
import java.time.Instant
import java.time.ZoneId

/** One notification: a task, at its due date and time on this phone's clock. */
data class Reminder(
    val taskId: Long,
    val title: String,
    val at: Instant,
    // Project or workspace, for the notification's second line. Blank: none.
    val place: String,
) {
    /** Tells occurrences apart: a repeating task's next due time is a new reminder. */
    val key: String get() = "$taskId@${at.epochSecond}"
}

data class ReminderPlan(
    // Due later: set an alarm for each.
    val schedule: List<Reminder>,
    // Came due while the phone couldn't notify (off, or the task arrived in a
    // sync after its time): notify now.
    val late: List<Reminder>,
)

object Reminders {
    // A task synced up to this long after its due time still notifies, late.
    // Older than that, it's just overdue on the Today list.
    val LATE_WINDOW: Duration = Duration.ofMinutes(30)

    // Android caps alarms per app (500), so only the soonest are set. The rest
    // get theirs on a later sync, long before they come due.
    const val MAX_SCHEDULED = 100

    /** Reminders for your open tasks that have a due time. */
    fun from(tasks: List<OpenTask>, zone: ZoneId): List<Reminder> = tasks.mapNotNull { task ->
        val date = task.dueDate ?: return@mapNotNull null
        val time = task.dueTime ?: return@mapNotNull null
        if (!task.isMine) return@mapNotNull null
        Reminder(
            taskId = task.id,
            title = task.title,
            at = date.atTime(time).atZone(zone).toInstant(),
            place = task.projectName.ifBlank { task.workspaceName },
        )
    }

    /**
     * [notified] holds the keys of reminders already shown, so a later sync
     * doesn't show one twice.
     */
    fun plan(reminders: List<Reminder>, now: Instant, notified: Set<String>): ReminderPlan {
        val schedule = reminders.filter { it.at.isAfter(now) }
            .sortedWith(compareBy<Reminder> { it.at }.thenBy { it.taskId })
            .take(MAX_SCHEDULED)
        val late = reminders.filter {
            !it.at.isAfter(now) && it.at.isAfter(now.minus(LATE_WINDOW)) && it.key !in notified
        }.sortedWith(compareBy<Reminder> { it.at }.thenBy { it.taskId })
        return ReminderPlan(schedule, late)
    }

    /** Keys worth remembering: older ones can't come up as late again. */
    fun pruneNotified(notified: Set<String>, now: Instant): Set<String> {
        val cutoff = now.minus(LATE_WINDOW).epochSecond
        return notified.filterTo(HashSet()) { key ->
            key.substringAfter('@', "").toLongOrNull()?.let { it > cutoff } ?: false
        }
    }
}
