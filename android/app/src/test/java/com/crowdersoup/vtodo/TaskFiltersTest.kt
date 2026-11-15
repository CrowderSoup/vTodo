package com.crowdersoup.vtodo

import com.crowdersoup.vtodo.today.ChipFilter
import com.crowdersoup.vtodo.today.ListQuery
import com.crowdersoup.vtodo.today.OpenTask
import com.crowdersoup.vtodo.today.ProjectScope
import com.crowdersoup.vtodo.today.TodayTask
import com.crowdersoup.vtodo.today.matching
import com.crowdersoup.vtodo.today.taskNumber
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate

class TaskFiltersTest {
    private fun task(
        id: Long,
        title: String,
        notes: String = "",
        status: String = "To do",
        tags: List<String> = emptyList(),
        workspaceId: Long = 1,
        workspaceName: String = "",
        projectId: Long? = null,
        projectName: String = "",
    ) = OpenTask(
        id = id,
        title = title,
        statusSlug = status.lowercase(),
        statusName = status,
        dueDate = null,
        dueTime = null,
        notes = notes,
        sortOrder = 0,
        tags = tags,
        workspaceId = workspaceId,
        workspaceName = workspaceName,
        projectId = projectId,
        projectName = projectName,
    )

    private val tasks = listOf(
        task(12, "Pay rent", tags = listOf("Home", "money"), projectId = 40, projectName = "Bills"),
        task(120, "Call plumber", notes = "Kitchen sink leaks", tags = listOf("home")),
        task(7, "Ship release 12", status = "Doing", workspaceId = 2, workspaceName = "Aaron & Avery"),
    )

    private fun ids(query: ListQuery) = tasks.matching(query).map { it.id }

    @Test
    fun noQueryReturnsTheSameList() {
        assertSame(tasks, tasks.matching(ListQuery()))
        assertSame(tasks, tasks.matching(ListQuery(text = "   ")))
    }

    @Test
    fun searchMatchesTitleNotesTagsStatusAndWorkspace() {
        assertEquals(listOf(12L), ids(ListQuery(text = "RENT")))
        assertEquals(listOf(120L), ids(ListQuery(text = "sink")))
        assertEquals(listOf(12L), ids(ListQuery(text = "mon")))
        assertEquals(listOf(7L), ids(ListQuery(text = "doing")))
        assertEquals(listOf(7L), ids(ListQuery(text = "avery")))
    }

    @Test
    fun everyWordHasToMatch() {
        assertEquals(listOf(120L), ids(ListQuery(text = "home plumber")))
        assertEquals(emptyList<Long>(), ids(ListQuery(text = "rent plumber")))
    }

    @Test
    fun hashNumberMatchesOnlyThatTask() {
        assertEquals(listOf(12L), ids(ListQuery(text = "#12")))
        assertEquals(emptyList<Long>(), ids(ListQuery(text = "#1")))
    }

    @Test
    fun bareNumberMatchesTheTaskOrTheText() {
        // Task 12, plus "Ship release 12" by its title. Not task 120.
        assertEquals(listOf(12L, 7L), ids(ListQuery(text = "12")))
    }

    @Test
    fun tagFilterIgnoresCase() {
        assertEquals(listOf(12L, 120L), ids(ListQuery(filters = listOf(ChipFilter.Tag("HOME")))))
    }

    @Test
    fun statusFilterMatchesByNameAcrossWorkspaces() {
        val more = tasks + task(8, "Draft post", status = "Doing", workspaceId = 1)
        val query = ListQuery(filters = listOf(ChipFilter.Status("doing")))
        assertEquals(listOf(7L, 8L), more.matching(query).map { it.id })
    }

    @Test
    fun aProjectScopeShowsItsTasks() {
        assertEquals(listOf(12L), ids(ListQuery(scope = ProjectScope.Project(40))))
    }

    @Test
    fun anInboxScopeShowsThatWorkspacesUnfiledTasks() {
        assertEquals(listOf(120L), ids(ListQuery(scope = ProjectScope.Inbox(1))))
        assertEquals(listOf(7L), ids(ListQuery(scope = ProjectScope.Inbox(2))))
    }

    @Test
    fun theScopeIsntASearch() {
        val query = ListQuery(scope = ProjectScope.Project(40))
        assertFalse(query.isActive)
        val searching = query.copy(text = "rent")
        assertEquals(listOf(12L), ids(searching))
        assertEquals(ProjectScope.Project(40), searching.cleared().scope)
        assertFalse(searching.cleared().isActive)
    }

    @Test
    fun mineIsTheDefaultAndEveryoneShowsTheRest() {
        val theirs = task(9, "Aaron's chore", workspaceId = 2).copy(isMine = false, assigneeName = "Aaron")
        val all = tasks + theirs
        assertEquals(listOf(12L, 120L, 7L), all.matching(ListQuery()).map { it.id })
        assertEquals(listOf(12L, 120L, 7L, 9L), all.matching(ListQuery(everyone = true)).map { it.id })
        val everyone = ListQuery(everyone = true, text = "chore")
        assertFalse(ListQuery(everyone = true).isActive)
        assertTrue(everyone.cleared().everyone)
    }

    @Test
    fun searchMatchesTheProjectName() {
        assertEquals(listOf(12L), ids(ListQuery(text = "bills")))
    }

    @Test
    fun filtersAndSearchCombine() {
        val query = ListQuery(text = "rent", filters = listOf(ChipFilter.Tag("home")))
        assertEquals(listOf(12L), ids(query))
        assertEquals(
            emptyList<Long>(),
            ids(query.copy(filters = query.filters + ChipFilter.Status("Doing"))),
        )
    }

    @Test
    fun toggleAddsThenRemoves() {
        val on = ListQuery().toggle(ChipFilter.Tag("Home"))
        assertTrue(on.has(ChipFilter.Tag("home")))
        assertTrue(on.isActive)
        val off = on.toggle(ChipFilter.Tag("HOME"))
        assertFalse(off.has(ChipFilter.Tag("Home")))
        assertFalse(off.isActive)
    }

    @Test
    fun tagAndStatusWithTheSameNameAreDifferentFilters() {
        val query = ListQuery().toggle(ChipFilter.Tag("Doing")).toggle(ChipFilter.Status("Doing"))
        assertEquals(2, query.filters.size)
    }

    @Test
    fun todayTasksAreSearchableToo() {
        val today = listOf(
            TodayTask(3, "Standup", LocalDate.of(2026, 11, 14), null, 0, notes = "bring the demo"),
        )
        assertEquals(1, today.matching(ListQuery(text = "demo")).size)
        assertEquals(1, today.matching(ListQuery(text = "#3")).size)
    }

    @Test
    fun taskNumberFormatsLikeTheWebsite() {
        assertEquals("#42", taskNumber(42))
    }
}
