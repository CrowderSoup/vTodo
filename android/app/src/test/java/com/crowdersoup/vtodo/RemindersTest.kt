package com.crowdersoup.vtodo

import com.crowdersoup.vtodo.today.OpenTask
import com.crowdersoup.vtodo.today.Reminder
import com.crowdersoup.vtodo.today.Reminders
import org.junit.Assert.assertEquals
import org.junit.Test
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId

class RemindersTest {
    private val zone = ZoneId.of("America/Denver")
    private val now = Instant.parse("2026-12-03T17:00:00Z") // 10:00 in Denver

    private fun task(
        id: Long,
        date: String?,
        time: String?,
        isMine: Boolean = true,
        project: String = "",
        workspace: String = "",
    ) = OpenTask(
        id = id,
        title = "Task $id",
        statusSlug = "todo",
        statusName = "To Do",
        dueDate = date?.let(LocalDate::parse),
        dueTime = time?.let(LocalTime::parse),
        notes = "",
        sortOrder = 0,
        isMine = isMine,
        projectName = project,
        workspaceName = workspace,
    )

    private fun reminder(id: Long, at: String) = Reminder(id, "Task $id", Instant.parse(at), "")

    @Test
    fun onlyYourTasksWithADateAndTime() {
        val reminders = Reminders.from(
            listOf(
                task(1, "2026-12-03", "15:00"),
                task(2, "2026-12-03", null),
                task(3, null, null),
                task(4, "2026-12-03", "15:00", isMine = false),
            ),
            zone,
        )
        assertEquals(listOf(1L), reminders.map { it.taskId })
    }

    @Test
    fun dueTimeIsOnThePhonesClock() {
        val reminder = Reminders.from(listOf(task(1, "2026-12-03", "15:00")), zone).single()
        assertEquals(Instant.parse("2026-12-03T22:00:00Z"), reminder.at)
    }

    @Test
    fun placeIsTheProjectElseTheWorkspace() {
        val reminders = Reminders.from(
            listOf(
                task(1, "2026-12-03", "15:00", project = "vTodo", workspace = "Crowder Cloud"),
                task(2, "2026-12-03", "15:00", workspace = "CPU"),
                task(3, "2026-12-03", "15:00"),
            ),
            zone,
        )
        assertEquals(listOf("vTodo", "CPU", ""), reminders.map { it.place })
    }

    @Test
    fun futureRemindersAreScheduledSoonestFirst() {
        val plan = Reminders.plan(
            listOf(reminder(1, "2026-12-04T17:00:00Z"), reminder(2, "2026-12-03T18:00:00Z")),
            now,
            emptySet(),
        )
        assertEquals(listOf(2L, 1L), plan.schedule.map { it.taskId })
        assertEquals(emptyList<Reminder>(), plan.late)
    }

    @Test
    fun scheduledCountIsCapped() {
        val many = (1L..150L).map { reminder(it, "2026-12-05T00:00:00Z") }
        assertEquals(Reminders.MAX_SCHEDULED, Reminders.plan(many, now, emptySet()).schedule.size)
    }

    @Test
    fun recentlyMissedRemindersNotifyOnceNow() {
        val missed = reminder(1, "2026-12-03T16:50:00Z") // 10 minutes ago
        val old = reminder(2, "2026-12-03T16:00:00Z") // an hour ago: just overdue
        assertEquals(listOf(1L), Reminders.plan(listOf(missed, old), now, emptySet()).late.map { it.taskId })
        assertEquals(emptyList<Reminder>(), Reminders.plan(listOf(missed), now, setOf(missed.key)).late)
    }

    @Test
    fun theNextOccurrenceOfARepeatingTaskIsANewReminder() {
        val today = reminder(1, "2026-12-03T16:50:00Z")
        val tomorrow = reminder(1, "2026-12-04T16:50:00Z")
        assertEquals(listOf(tomorrow), Reminders.plan(listOf(tomorrow), now, setOf(today.key)).schedule)
    }

    @Test
    fun pruneKeepsOnlyKeysThatCouldStillBeLate() {
        val recent = reminder(1, "2026-12-03T16:50:00Z").key
        val old = reminder(2, "2026-12-03T10:00:00Z").key
        assertEquals(setOf(recent), Reminders.pruneNotified(setOf(recent, old, "junk"), now))
    }
}
