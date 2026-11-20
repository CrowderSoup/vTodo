package com.crowdersoup.vtodo

import com.crowdersoup.vtodo.data.TaskBody
import com.crowdersoup.vtodo.data.taskPayload
import com.crowdersoup.vtodo.data.validationMessage
import com.crowdersoup.vtodo.today.ChipFilter
import com.crowdersoup.vtodo.today.FIELD_CHECKBOX
import com.crowdersoup.vtodo.today.FIELD_NUMBER
import com.crowdersoup.vtodo.today.FIELD_PERSON
import com.crowdersoup.vtodo.today.FIELD_SELECT
import com.crowdersoup.vtodo.today.FieldOption
import com.crowdersoup.vtodo.today.FieldRecord
import com.crowdersoup.vtodo.today.FieldValue
import com.crowdersoup.vtodo.today.ListQuery
import com.crowdersoup.vtodo.today.OpenTask
import com.crowdersoup.vtodo.today.fieldChipLabel
import com.crowdersoup.vtodo.today.fieldValues
import com.crowdersoup.vtodo.today.fieldsFor
import com.crowdersoup.vtodo.today.matching
import com.crowdersoup.vtodo.today.missingReason
import com.crowdersoup.vtodo.today.reasonsToSend
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test

class FieldsTest {
    private val priority = FieldRecord(
        1, 5, "Priority", FIELD_SELECT,
        listOf(FieldOption("Critical", "rose"), FieldOption("Normal", "sky"), FieldOption("Low", "slate")),
        sortOrder = 0,
    )
    private val size = FieldRecord(2, 5, "Size", FIELD_SELECT, listOf(FieldOption("S"), FieldOption("M")), sortOrder = 1)
    private val waiting = FieldRecord(
        3, 5, "Waiting on", FIELD_PERSON, listOf(FieldOption("Avery"), FieldOption("Aaron")),
        askReason = true, sortOrder = 2,
    )
    private val fields = listOf(waiting, size, priority)

    @Test
    fun valuesFollowTheFieldOrderWithColorsAndReasons() {
        val values = fieldValues(
            mapOf("Waiting on" to "Avery", "Priority" to "critical", "Mood" to "Good"),
            mapOf("Waiting on" to "A or B?"),
            fields,
        )

        assertEquals(listOf("Priority", "Waiting on", "Mood"), values.map { it.name })
        assertEquals("rose", values[0].color)
        assertEquals("A or B?", values[1].reason)
        assertEquals(true, values[1].askReason)
    }

    @Test
    fun aWorkspacesFieldsInOrder() {
        val other = priority.copy(id = 9, workspaceId = 6)
        assertEquals(listOf(1L, 2L, 3L), fieldsFor(fields + other, 5).map { it.id })
    }

    @Test
    fun chipLabels() {
        assertEquals("Critical", fieldChipLabel(FieldValue("Priority", "Critical", FIELD_SELECT)))
        assertEquals("Waiting on Avery", fieldChipLabel(FieldValue("Waiting on", "Avery", FIELD_PERSON)))
        assertEquals("Firm deadline", fieldChipLabel(FieldValue("Firm deadline", "Yes", FIELD_CHECKBOX)))
        assertEquals("Rating: 4", fieldChipLabel(FieldValue("Rating", "4", FIELD_NUMBER)))
    }

    @Test
    fun askingWhyOnlyForANewPerson() {
        assertEquals(waiting, missingReason(fields, emptyMap(), mapOf("Waiting on" to "Avery"), emptyMap()))
        assertNull(missingReason(fields, emptyMap(), mapOf("Waiting on" to "Avery"), mapOf("Waiting on" to "A or B?")))
        // Same person as before, or cleared: no reason needed.
        assertNull(missingReason(fields, mapOf("Waiting on" to "Avery"), mapOf("Waiting on" to "avery"), emptyMap()))
        assertNull(missingReason(fields, mapOf("Waiting on" to "Avery"), mapOf("Waiting on" to ""), emptyMap()))
        assertNull(missingReason(fields, emptyMap(), mapOf("Priority" to "Low"), emptyMap()))
    }

    @Test
    fun reasonsSentWithAChangeOrWhenNew() {
        val before = mapOf("Waiting on" to "Avery")
        // A new person, an answer while clearing, or a new reason for the same person.
        assertEquals(
            mapOf("Waiting on" to "Hotel?"),
            reasonsToSend(fields, before, mapOf("Waiting on" to "Aaron"), mapOf("Waiting on" to "Hotel?")),
        )
        assertEquals(
            mapOf("Waiting on" to "B"),
            reasonsToSend(fields, before, mapOf("Waiting on" to ""), mapOf("Waiting on" to "B")),
        )
        assertEquals(
            mapOf("Waiting on" to "And flights?"),
            reasonsToSend(fields, before, before, mapOf("Waiting on" to "And flights?"), mapOf("Waiting on" to "Hotel?")),
        )
        // The reason it already has isn't sent again.
        assertEquals(
            emptyMap<String, String>(),
            reasonsToSend(fields, before, before, mapOf("Waiting on" to "Hotel?"), mapOf("Waiting on" to "Hotel?")),
        )
    }

    private val body = TaskBody("Book flights", "", null, null, emptyList(), null, "completion")

    @Test
    fun aNewTaskSendsItsFieldsAndReasons() {
        val json = taskPayload(
            body.copy(
                customFields = mapOf("Priority" to "Critical", "Size" to ""),
                fieldReasons = mapOf("Waiting on" to "Drive or fly?"),
            ),
            null,
        )
        assertEquals(JsonObject(mapOf("Priority" to JsonPrimitive("Critical"))), json["custom_fields"])
        assertEquals(JsonObject(mapOf("Waiting on" to JsonPrimitive("Drive or fly?"))), json["field_reasons"])
    }

    @Test
    fun anEditSendsOnlyTheFieldsThatChanged() {
        val before = body.copy(customFields = mapOf("Priority" to "Low", "Size" to "M", "Waiting on" to "Avery"))
        val after = before.copy(customFields = mapOf("Priority" to "Critical", "Size" to "M", "Waiting on" to ""))

        val json = taskPayload(after, before)

        assertEquals(setOf("custom_fields"), json.keys)
        assertEquals(
            JsonObject(mapOf("Priority" to JsonPrimitive("Critical"), "Waiting on" to JsonNull)),
            json["custom_fields"],
        )
        assertFalse("custom_fields" in taskPayload(before, before))
    }

    @Test
    fun theServersFieldMessageIsShown() {
        assertEquals(
            "Say why when you set Waiting on: what's needed from Avery?",
            validationMessage("""{"custom_fields": ["Say why when you set Waiting on: what's needed from Avery?"]}"""),
        )
        assertNull(validationMessage("not json"))
    }

    @Test
    fun filteringByAFieldValue() {
        fun task(id: Long, vararg values: FieldValue) = OpenTask(
            id = id, title = "Task $id", statusSlug = "todo", statusName = "To do",
            dueDate = null, dueTime = null, notes = "", sortOrder = 0, fields = values.toList(),
        )
        val urgent = task(1, FieldValue("Priority", "Critical", FIELD_SELECT))
        val waitingOnAvery = task(2, FieldValue("Waiting on", "Avery", FIELD_PERSON, askReason = true))
        val plain = task(3)
        val all = listOf(urgent, waitingOnAvery, plain)

        val query = ListQuery().toggle(ChipFilter.Field("Waiting on", "avery", FIELD_PERSON))
        assertEquals(listOf(waitingOnAvery), all.matching(query))
        assertEquals(listOf(urgent), all.matching(ListQuery(text = "critical")))
        assertEquals("Waiting on avery", ChipFilter.Field("Waiting on", "avery", FIELD_PERSON).label)
    }
}
