package com.crowdersoup.vtodo.today

import java.time.LocalDate

/**
 * My work, as the website draws it (apps/boards/views_my_work.py): your open
 * tasks by when. Overdue, Today, what's in progress without a date that soon,
 * the next week, and everything else (Later).
 */
enum class MyWorkGroup { Overdue, Today, Doing, Upcoming, Later }

const val UPCOMING_DAYS = 7L
private const val IN_PROGRESS = "in_progress"

fun myWorkGroups(tasks: List<OpenTask>, today: LocalDate): Map<MyWorkGroup, List<OpenTask>> {
    val soon = today.plusDays(UPCOMING_DAYS)
    val grouped = tasks.groupBy { task ->
        val due = task.dueDate
        when {
            due != null && due < today -> MyWorkGroup.Overdue
            due == today -> MyWorkGroup.Today
            due != null && due <= soon -> MyWorkGroup.Upcoming
            task.statusSlug == IN_PROGRESS -> MyWorkGroup.Doing
            else -> MyWorkGroup.Later
        }
    }
    // Dated groups: by day, timed ones first, then board order (the website's _due_key).
    val byDue = compareBy<OpenTask>({ it.dueDate }, { it.dueTime == null }, { it.dueTime }, { it.sortOrder })
    val undatedLast = compareBy<OpenTask>({ it.dueDate == null }, { it.dueDate })
    val order = mapOf(
        MyWorkGroup.Overdue to byDue,
        MyWorkGroup.Today to byDue,
        MyWorkGroup.Upcoming to byDue,
        MyWorkGroup.Doing to undatedLast.thenBy { it.sortOrder },
        MyWorkGroup.Later to undatedLast.thenBy { it.workspaceName.lowercase() }.thenBy { it.sortOrder },
    )
    return MyWorkGroup.entries
        .mapNotNull { group -> grouped[group]?.sortedWith(order.getValue(group))?.let { group to it } }
        .toMap()
}
