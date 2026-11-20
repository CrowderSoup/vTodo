package com.crowdersoup.vtodo.today

/** What the list rows share, so one search and filter works for both sections. */
interface ListedTask {
    val id: Long
    val title: String
    val notes: String
    val statusName: String
    val tags: List<String>
    val workspaceId: Long
    val workspaceName: String
    // Null: the workspace's Inbox.
    val projectId: Long?
    val projectName: String
    // Yours by My work's rule. "Mine" shows only these.
    val isMine: Boolean
    // Custom field values, in field order.
    val fields: List<FieldValue>
}

/** A filter added by tapping a chip on a task. */
sealed interface ChipFilter {
    val label: String

    /** Tags match without regard to case, the way the editor de-duplicates them. */
    data class Tag(val name: String) : ChipFilter {
        override val label get() = name
    }

    /**
     * Matched by name rather than slug, so "Doing" picks up the column of that
     * name in every workspace on the phone.
     */
    data class Status(val name: String, val color: String = "") : ChipFilter {
        override val label get() = name
    }

    /**
     * A custom field's value, like Priority Critical or Waiting on Avery.
     * By name, so it matches the same field in every workspace.
     */
    data class Field(val name: String, val value: String, val kind: String = FIELD_TEXT) : ChipFilter {
        override val label get() = fieldChipLabel(FieldValue(name, value, kind))
    }
}

data class ListQuery(
    val text: String = "",
    val filters: List<ChipFilter> = emptyList(),
    // Where you are rather than a filter: clearing the search keeps it.
    val scope: ProjectScope = ProjectScope.All,
    // "Everyone" rather than the default "Mine". Also kept by clearing.
    val everyone: Boolean = false,
) {
    val isActive get() = text.isNotBlank() || filters.isNotEmpty()

    /** The search and filters cleared, the project kept. */
    fun cleared(): ListQuery = ListQuery(scope = scope, everyone = everyone)

    /** Adds [filter], or takes it off again if it's already on (tapping a chip toggles it). */
    fun toggle(filter: ChipFilter): ListQuery {
        val existing = filters.firstOrNull { it.sameAs(filter) }
        return copy(filters = if (existing != null) filters - existing else filters + filter)
    }

    fun has(filter: ChipFilter): Boolean = filters.any { it.sameAs(filter) }
}

private fun ChipFilter.sameAs(other: ChipFilter): Boolean = when {
    this is ChipFilter.Tag && other is ChipFilter.Tag -> name.equals(other.name, ignoreCase = true)
    this is ChipFilter.Status && other is ChipFilter.Status -> name.equals(other.name, ignoreCase = true)
    this is ChipFilter.Field && other is ChipFilter.Field ->
        name.equals(other.name, ignoreCase = true) && value.equals(other.value, ignoreCase = true)
    else -> false
}

private val taskNumberToken = Regex("""^#(\d+)$""")

/**
 * Your tasks (everyone's with [ListQuery.everyone]) in the query's project
 * or Inbox, then every filter has to match, and
 * so does every word of the search. A word matches the title, notes, tags,
 * status, workspace or project; "#12" matches task 12 only, and a bare "12"
 * matches task 12 or the text "12".
 */
fun <T : ListedTask> List<T>.matching(query: ListQuery): List<T> {
    val scoped = inScope(query.scope).let { tasks ->
        if (query.everyone || tasks.all { it.isMine }) tasks else tasks.filter { it.isMine }
    }
    if (!query.isActive) return scoped
    return scoped.matchingSearch(query)
}

private fun <T : ListedTask> List<T>.matchingSearch(query: ListQuery): List<T> {
    val words = query.text.trim().lowercase().split(Regex("""\s+""")).filter { it.isNotEmpty() }
    return filter { task -> query.filters.all { task.passes(it) } && words.all { task.hasWord(it) } }
}

private fun ListedTask.passes(filter: ChipFilter): Boolean = when (filter) {
    is ChipFilter.Tag -> tags.any { it.equals(filter.name, ignoreCase = true) }
    is ChipFilter.Status -> statusName.equals(filter.name, ignoreCase = true)
    is ChipFilter.Field -> fields.any {
        it.name.equals(filter.name, ignoreCase = true) && it.value.equals(filter.value, ignoreCase = true)
    }
}

private fun ListedTask.hasWord(word: String): Boolean {
    taskNumberToken.matchEntire(word)?.let { return it.groupValues[1].toLongOrNull() == id }
    if (word.all(Char::isDigit) && word.toLongOrNull() == id) return true
    return title.lowercase().contains(word) ||
        notes.lowercase().contains(word) ||
        statusName.lowercase().contains(word) ||
        workspaceName.lowercase().contains(word) ||
        projectName.lowercase().contains(word) ||
        tags.any { it.lowercase().contains(word) } ||
        fields.any { it.value.lowercase().contains(word) }
}

fun taskNumber(id: Long): String = "#$id"
