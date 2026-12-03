package com.crowdersoup.vtodo

import com.crowdersoup.vtodo.data.AppLink
import com.crowdersoup.vtodo.data.parseAppLink
import org.junit.Assert.assertEquals
import org.junit.Test

class AppLinkTest {
    private val server = "https://vtodo.crowdersoup.com"

    @Test
    fun opensTheTaskInAWebsiteLink() {
        assertEquals(AppLink.Task(679), parseAppLink("https://vtodo.crowdersoup.com/projects/8/?task=679", server))
        assertEquals(AppLink.Task(12), parseAppLink("https://vtodo.crowdersoup.com/board/?task=12", server))
        assertEquals(AppLink.Task(5), parseAppLink("https://vtodo.crowdersoup.com/workspaces/7/inbox/?view=list&task=5", server))
    }

    @Test
    fun hostMatchIgnoresCaseAndDefaultPort() {
        assertEquals(AppLink.Task(3), parseAppLink("https://VTODO.crowdersoup.com:443/board/?task=3", server))
    }

    @Test
    fun otherPagesOpenHome() {
        assertEquals(AppLink.Home, parseAppLink("https://vtodo.crowdersoup.com/my-work/", server))
        assertEquals(AppLink.Home, parseAppLink("https://vtodo.crowdersoup.com/", server))
    }

    @Test
    fun badTaskIdsOpenHome() {
        assertEquals(AppLink.Home, parseAppLink("https://vtodo.crowdersoup.com/board/?task=abc", server))
        assertEquals(AppLink.Home, parseAppLink("https://vtodo.crowdersoup.com/board/?task=0", server))
        assertEquals(AppLink.Home, parseAppLink("https://vtodo.crowdersoup.com/board/?task=", server))
        assertEquals(AppLink.Home, parseAppLink("https://vtodo.crowdersoup.com/board/?mytask=4", server))
        assertEquals(AppLink.Home, parseAppLink("not a url at all", server))
        assertEquals(AppLink.Home, parseAppLink(null, server))
    }

    @Test
    fun aLinkForAnotherServerNeverOpensATask() {
        // Task 679 on that server is a different task here.
        assertEquals(AppLink.Home, parseAppLink("https://vtodo.crowdersoup.com/board/?task=679", "https://todo.example.com"))
        assertEquals(AppLink.Home, parseAppLink("https://vtodo.crowdersoup.com/board/?task=679", "https://vtodo.crowdersoup.com:8443"))
        assertEquals(AppLink.Home, parseAppLink("https://vtodo.crowdersoup.com/board/?task=679", null))
    }
}
