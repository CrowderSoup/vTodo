package com.crowdersoup.vtodo

import com.crowdersoup.vtodo.today.Destination
import com.crowdersoup.vtodo.today.ProjectRecord
import com.crowdersoup.vtodo.today.ProjectScope
import com.crowdersoup.vtodo.today.WorkspaceRecord
import com.crowdersoup.vtodo.today.destinationFor
import com.crowdersoup.vtodo.today.placeLabel
import com.crowdersoup.vtodo.today.scope
import org.junit.Assert.assertEquals
import org.junit.Test

class ProjectsTest {
    private val workspaces = listOf(
        WorkspaceRecord(1, "Personal", personal = true, canWrite = true, projects = listOf(ProjectRecord(10, 1, "Chores", "teal"))),
        WorkspaceRecord(2, "CPU", personal = false, canWrite = true, projects = listOf(ProjectRecord(20, 2, "Races", "sky"))),
        WorkspaceRecord(3, "Family", personal = false, canWrite = false, projects = listOf(ProjectRecord(30, 3, "Trips", "rose"))),
    )

    @Test
    fun newTasksGoWhereYoureLooking() {
        assertEquals(Destination(1), workspaces.destinationFor(ProjectScope.All))
        assertEquals(Destination(1, 10), workspaces.destinationFor(ProjectScope.Project(10)))
        assertEquals(Destination(2, 20), workspaces.destinationFor(ProjectScope.Project(20)))
        assertEquals(Destination(2), workspaces.destinationFor(ProjectScope.Inbox(2)))
    }

    @Test
    fun aWorkspaceYouCantAddToFallsBackToYourInbox() {
        assertEquals(Destination(1), workspaces.destinationFor(ProjectScope.Project(30)))
        assertEquals(Destination(1), workspaces.destinationFor(ProjectScope.Inbox(3)))
    }

    @Test
    fun placesAreNamedLikeTheWebsite() {
        assertEquals("Chores", workspaces.placeLabel(1, 10, "Inbox"))
        assertEquals("Inbox", workspaces.placeLabel(1, null, "Inbox"))
        assertEquals("CPU · Races", workspaces.placeLabel(2, 20, "Inbox"))
        assertEquals("CPU · Inbox", workspaces.placeLabel(2, null, "Inbox"))
    }

    @Test
    fun aDestinationsScopeShowsIt() {
        assertEquals(ProjectScope.Project(20), Destination(2, 20).scope())
        assertEquals(ProjectScope.Inbox(2), Destination(2).scope())
    }
}
