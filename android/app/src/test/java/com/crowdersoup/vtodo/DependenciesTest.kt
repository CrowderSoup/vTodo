package com.crowdersoup.vtodo

import com.crowdersoup.vtodo.data.TaskDto
import com.crowdersoup.vtodo.data.WorkspaceDto
import com.crowdersoup.vtodo.data.toEntity
import com.crowdersoup.vtodo.data.toRecord
import com.crowdersoup.vtodo.today.OpenTasks
import com.crowdersoup.vtodo.today.TaskLink
import com.crowdersoup.vtodo.today.TodayTasks
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate

class DependenciesTest {
    private val json = Json { ignoreUnknownKeys = true }
    private val personal = WorkspaceDto(id = 1, name = "Personal", kind = "personal")

    private fun parse(body: String): TaskDto = json.decodeFromString(TaskDto.serializer(), body)

    @Test
    fun linksSurviveTheTripThroughTheDatabase() {
        val dto = parse(
            """
            {"id": 12, "title": "Build the API", "status": "todo", "due_date": "2026-12-07",
             "blocked_by": [{"id": 11, "title": "Design the API", "status": "todo", "is_done": false},
                            {"id": 9, "title": "Pick a name", "status": "done", "is_done": true}],
             "blocks": [{"id": 13, "title": "Ship it", "status": "backlog", "is_done": false}],
             "is_blocked": true}
            """.trimIndent(),
        )

        val record = dto.toEntity(personal).toRecord()

        assertEquals(
            listOf(TaskLink(11, "Design the API", "todo", false), TaskLink(9, "Pick a name", "done", true)),
            record.blockedBy,
        )
        assertEquals(listOf(TaskLink(13, "Ship it", "backlog", false)), record.blocks)
        assertTrue(record.isBlocked)

        val open = OpenTasks.select(listOf(record), emptyList()).single()
        assertEquals(record.blockedBy, open.blockedBy)
        assertEquals(record.blocks, open.blocks)
        assertTrue(open.isBlocked)
        assertTrue(TodayTasks.select(listOf(record), emptyList(), LocalDate.parse("2026-12-07")).single().isBlocked)
    }

    @Test
    fun aServerWithoutDependenciesReadsAsUnblocked() {
        val record = parse("""{"id": 3, "title": "Old server", "status": "todo"}""").toEntity(personal).toRecord()

        assertEquals(emptyList<TaskLink>(), record.blockedBy)
        assertEquals(emptyList<TaskLink>(), record.blocks)
        assertFalse(record.isBlocked)
    }

    @Test
    fun aBrokenStoredListReadsAsEmpty() {
        val entity = parse("""{"id": 3, "title": "T", "status": "todo"}""").toEntity(personal).copy(blockedBy = "nope")

        assertEquals(emptyList<TaskLink>(), entity.toRecord().blockedBy)
    }
}
