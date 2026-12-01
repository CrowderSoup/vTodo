package com.crowdersoup.vtodo

import com.crowdersoup.vtodo.today.MyWorkGroup
import com.crowdersoup.vtodo.today.OpenTask
import com.crowdersoup.vtodo.today.myWorkGroups
import org.junit.Assert.assertEquals
import org.junit.Test
import java.time.LocalDate
import java.time.LocalTime

class MyWorkTest {
    private val today = LocalDate.of(2026, 11, 18)
    private var nextId = 1L

    private fun task(
        title: String,
        due: LocalDate? = null,
        time: LocalTime? = null,
        status: String = "todo",
        order: Int = 0,
        workspace: String = "Personal",
    ) = OpenTask(
        id = nextId++,
        title = title,
        statusSlug = status,
        statusName = status,
        dueDate = due,
        dueTime = time,
        notes = "",
        sortOrder = order,
        workspaceName = workspace,
    )

    private fun titles(groups: Map<MyWorkGroup, List<OpenTask>>) =
        groups.mapValues { (_, tasks) -> tasks.map { it.title } }

    @Test
    fun groupsByWhenAsTheWebsiteDoes() {
        val groups = myWorkGroups(
            listOf(
                task("Late", due = today.minusDays(2)),
                task("Now", due = today),
                task("Soon", due = today.plusDays(3)),
                task("Doing", status = "in_progress"),
                task("Someday"),
                task("Far off", due = today.plusDays(30)),
            ),
            today,
        )
        assertEquals(
            mapOf(
                MyWorkGroup.Overdue to listOf("Late"),
                MyWorkGroup.Today to listOf("Now"),
                MyWorkGroup.Doing to listOf("Doing"),
                MyWorkGroup.Upcoming to listOf("Soon"),
                MyWorkGroup.Later to listOf("Far off", "Someday"),
            ),
            titles(groups),
        )
        assertEquals(
            listOf(
                MyWorkGroup.Overdue,
                MyWorkGroup.Today,
                MyWorkGroup.Doing,
                MyWorkGroup.Upcoming,
                MyWorkGroup.Later,
            ),
            groups.keys.toList(),
        )
    }

    @Test
    fun aDateThisWeekBeatsInProgressAndTheWeekEndsOnDaySeven() {
        val groups = myWorkGroups(
            listOf(
                task("Doing, due soon", due = today.plusDays(2), status = "in_progress"),
                task("Day seven", due = today.plusDays(7)),
                task("Day eight", due = today.plusDays(8)),
            ),
            today,
        )
        assertEquals(listOf("Doing, due soon", "Day seven"), titles(groups)[MyWorkGroup.Upcoming])
        assertEquals(listOf("Day eight"), titles(groups)[MyWorkGroup.Later])
        assertEquals(null, groups[MyWorkGroup.Doing])
    }

    @Test
    fun ordersTimedTasksFirstThenBoardOrderAndLaterByWorkspace() {
        val groups = myWorkGroups(
            listOf(
                task("Untimed", due = today, order = 0),
                task("At nine", due = today, time = LocalTime.of(9, 0)),
                task("At eight", due = today, time = LocalTime.of(8, 0)),
                task("Zoo", workspace = "zoo"),
                task("Alpha", workspace = "Alpha"),
            ),
            today,
        )
        assertEquals(listOf("At eight", "At nine", "Untimed"), titles(groups)[MyWorkGroup.Today])
        assertEquals(listOf("Alpha", "Zoo"), titles(groups)[MyWorkGroup.Later])
    }
}
