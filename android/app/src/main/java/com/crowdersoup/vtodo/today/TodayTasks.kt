package com.crowdersoup.vtodo.today

import java.time.LocalDate
import java.time.LocalTime
import java.time.format.DateTimeFormatter
import java.util.Locale

const val RECURRENCE_FROM_COMPLETION = "completion"
const val RECURRENCE_FROM_DUE_DATE = "due_date"

data class TaskRecord(
    val id: Long,
    val title: String,
    val status: String,
    val dueDate: String?,
    val dueTime: String?,
    val isArchived: Boolean,
    val completedAt: String?,
    val sortOrder: Int,
    val notes: String = "",
    val tags: List<String> = emptyList(),
    val recurrenceDays: Int? = null,
    val recurrenceFrom: String = RECURRENCE_FROM_COMPLETION,
    val workspaceId: Long = 0,
    // Blank for the personal workspace; shared ones are labelled in the UI.
    val workspaceName: String = "",
    // Null: the workspace's Inbox. Name and color come from the projects table.
    val projectId: Long? = null,
    val projectName: String = "",
    val projectColor: String = "",
    // Yours by My work's rule; the others show only under "Everyone".
    val isMine: Boolean = true,
    val assigneeName: String = "",
    val assigneeId: Long? = null,
    // Custom field values by name, and why for the fields that ask.
    val customFields: Map<String, String> = emptyMap(),
    val fieldReasons: Map<String, String> = emptyMap(),
    // The same, in the workspace's field order, for showing.
    val fields: List<FieldValue> = emptyList(),
    // Dependencies, as the server last said.
    val blockedBy: List<TaskLink> = emptyList(),
    val blocks: List<TaskLink> = emptyList(),
    val isBlocked: Boolean = false,
)

/** A task on the other side of a dependency. Done includes archived. */
data class TaskLink(
    val id: Long,
    val title: String,
    val status: String = "",
    val isDone: Boolean = false,
)

data class StatusRecord(
    val slug: String,
    val name: String,
    val sortOrder: Int,
    val isDone: Boolean,
    val color: String = "",
    // Slugs are only unique within a workspace.
    val workspaceId: Long = 0,
)

data class OpenTask(
    override val id: Long,
    override val title: String,
    val statusSlug: String,
    override val statusName: String,
    val dueDate: LocalDate?,
    val dueTime: LocalTime?,
    override val notes: String,
    val sortOrder: Int,
    val statusColor: String = "",
    override val tags: List<String> = emptyList(),
    val recurrenceDays: Int? = null,
    val recurrenceFrom: String = RECURRENCE_FROM_COMPLETION,
    override val workspaceId: Long = 0,
    override val workspaceName: String = "",
    override val projectId: Long? = null,
    override val projectName: String = "",
    val projectColor: String = "",
    override val isMine: Boolean = true,
    val assigneeName: String = "",
    val assigneeId: Long? = null,
    override val fields: List<FieldValue> = emptyList(),
    val customFields: Map<String, String> = emptyMap(),
    val fieldReasons: Map<String, String> = emptyMap(),
    val blockedBy: List<TaskLink> = emptyList(),
    val blocks: List<TaskLink> = emptyList(),
    val isBlocked: Boolean = false,
) : ListedTask

data class TodayTask(
    override val id: Long,
    override val title: String,
    val dueDate: LocalDate,
    val dueTime: LocalTime?,
    val sortOrder: Int,
    override val statusName: String = "",
    val statusColor: String = "",
    override val tags: List<String> = emptyList(),
    val recurrenceDays: Int? = null,
    override val workspaceName: String = "",
    override val notes: String = "",
    override val workspaceId: Long = 0,
    override val projectId: Long? = null,
    override val projectName: String = "",
    val projectColor: String = "",
    override val isMine: Boolean = true,
    val assigneeName: String = "",
    override val fields: List<FieldValue> = emptyList(),
    val isBlocked: Boolean = false,
) : ListedTask

/** The task's status in its own workspace, if this phone has it. */
fun statusOf(task: TaskRecord, statuses: List<StatusRecord>): StatusRecord? =
    statuses.firstOrNull { it.workspaceId == task.workspaceId && it.slug == task.status }

private fun isClosed(task: TaskRecord, statuses: List<StatusRecord>): Boolean =
    task.isArchived || !task.completedAt.isNullOrBlank() || statusOf(task, statuses)?.isDone == true

object TodayTasks {
    fun select(tasks: List<TaskRecord>, statuses: List<StatusRecord>, today: LocalDate): List<TodayTask> {
        return tasks.mapNotNull { task -> toTodayTask(task, statuses, today) }
            .sortedWith(
                compareBy<TodayTask> { it.dueDate }
                    .thenBy { it.dueTime != null }
                    .thenBy { it.dueTime ?: LocalTime.MIN }
                    .thenBy { it.sortOrder }
                    .thenBy { it.id },
            )
    }

    private fun toTodayTask(
        task: TaskRecord,
        statuses: List<StatusRecord>,
        today: LocalDate,
    ): TodayTask? {
        if (isClosed(task, statuses)) return null
        val due = task.dueDate?.let { runCatching { LocalDate.parse(it) }.getOrNull() } ?: return null
        if (due > today) return null
        val time = task.dueTime?.takeIf { it.isNotBlank() }?.let {
            runCatching { LocalTime.parse(it) }.getOrNull()
        }
        val status = statusOf(task, statuses)
        return TodayTask(
            id = task.id,
            title = task.title,
            dueDate = due,
            dueTime = time,
            sortOrder = task.sortOrder,
            statusName = status?.name?.takeIf { it.isNotBlank() } ?: task.status,
            statusColor = status?.color.orEmpty(),
            tags = task.tags,
            recurrenceDays = task.recurrenceDays?.takeIf { it >= 1 },
            workspaceName = task.workspaceName,
            notes = task.notes,
            workspaceId = task.workspaceId,
            projectId = task.projectId,
            projectName = task.projectName,
            projectColor = task.projectColor,
            isMine = task.isMine,
            assigneeName = task.assigneeName,
            fields = task.fields,
            isBlocked = task.isBlocked,
        )
    }
}

object OpenTasks {
    fun select(tasks: List<TaskRecord>, statuses: List<StatusRecord>): List<OpenTask> {
        return tasks.mapNotNull { task ->
            if (isClosed(task, statuses)) null else from(task, statuses)
        }.sortedWith(openOrder)
    }

    fun from(task: TaskRecord, statuses: List<StatusRecord>): OpenTask {
        val status = statusOf(task, statuses)
        return OpenTask(
            id = task.id,
            title = task.title,
            statusSlug = task.status,
            statusName = status?.name?.takeIf { it.isNotBlank() } ?: task.status,
            dueDate = task.dueDate?.takeIf { it.isNotBlank() }?.let { runCatching { LocalDate.parse(it) }.getOrNull() },
            dueTime = task.dueTime?.takeIf { it.isNotBlank() }?.let { runCatching { LocalTime.parse(it) }.getOrNull() },
            notes = task.notes,
            sortOrder = task.sortOrder,
            statusColor = status?.color.orEmpty(),
            tags = task.tags,
            recurrenceDays = task.recurrenceDays?.takeIf { it >= 1 },
            recurrenceFrom = normalizeRecurrenceFrom(task.recurrenceFrom),
            workspaceId = task.workspaceId,
            workspaceName = task.workspaceName,
            projectId = task.projectId,
            projectName = task.projectName,
            projectColor = task.projectColor,
            isMine = task.isMine,
            assigneeName = task.assigneeName,
            assigneeId = task.assigneeId,
            fields = task.fields,
            customFields = task.customFields,
            fieldReasons = task.fieldReasons,
            blockedBy = task.blockedBy,
            blocks = task.blocks,
            isBlocked = task.isBlocked,
        )
    }

    private val openOrder = compareBy<OpenTask> { it.dueDate == null }
        .thenBy { it.dueDate ?: LocalDate.MAX }
        .thenBy { it.dueTime != null }
        .thenBy { it.dueTime ?: LocalTime.MIN }
        .thenBy { it.sortOrder }
        .thenBy { it.id }
}

fun parseDueInput(text: String): Result<LocalDate?> {
    val trimmed = text.trim()
    if (trimmed.isEmpty()) return Result.success(null)
    val date = runCatching { LocalDate.parse(trimmed) }.getOrElse {
        return Result.failure(IllegalArgumentException("Use a date like 2026-10-24."))
    }
    return Result.success(date)
}

/**
 * A date, said the vSuite way: "Nov 17", with the year only when it isn't
 * this one ("Nov 17, 2025"). The website's |short_date says it the same.
 */
fun shortDate(date: LocalDate, today: LocalDate, locale: Locale): String =
    date.format(DateTimeFormatter.ofPattern(if (date.year == today.year) "MMM d" else "MMM d, yyyy", locale))

fun dueLabel(task: TodayTask, today: LocalDate, locale: Locale): String {
    val day = if (task.dueDate < today) {
        "Overdue · " + shortDate(task.dueDate, today, locale)
    } else {
        "Today"
    }
    val clock = task.dueTime?.format(DateTimeFormatter.ofPattern("h:mm a", locale))
    return if (clock == null) day else "$day · $clock"
}

fun openDateLabel(task: OpenTask, today: LocalDate, locale: Locale): String? {
    val due = task.dueDate ?: return null
    return dueChipLabel(due, task.dueTime, today, locale)
}

fun dueChipLabel(due: LocalDate, time: LocalTime?, today: LocalDate, locale: Locale): String {
    val day = when {
        due < today -> "Overdue · " + shortDate(due, today, locale)
        due == today -> "Today"
        else -> shortDate(due, today, locale)
    }
    val clock = time?.format(DateTimeFormatter.ofPattern("h:mm a", locale))
    return if (clock == null) day else "$day · $clock"
}

private val statusColorPattern = Regex("""^#([0-9A-Fa-f]{6})$""")

fun statusColorArgb(hex: String): Long? {
    val match = statusColorPattern.matchEntire(hex.trim()) ?: return null
    return match.groupValues[1].toLong(16) or 0xFF000000L
}

fun normalizeRecurrenceFrom(value: String): String {
    return if (value == RECURRENCE_FROM_DUE_DATE) RECURRENCE_FROM_DUE_DATE else RECURRENCE_FROM_COMPLETION
}

fun parseRecurrenceDays(text: String): Result<Int?> {
    val trimmed = text.trim()
    if (trimmed.isEmpty()) return Result.success(null)
    val days = trimmed.toIntOrNull()
    if (days == null || days !in 1..32_767) {
        return Result.failure(IllegalArgumentException("Use a number of days, like 7."))
    }
    return Result.success(days)
}

fun formatDueTime(time: LocalTime): String {
    val hour = time.hour.toString().padStart(2, '0')
    val minute = time.minute.toString().padStart(2, '0')
    return "$hour:$minute"
}

fun recurrenceLabel(days: Int): String {
    val unit = if (days == 1) "day" else "days"
    return "Repeats every $days $unit"
}

fun normalizeTags(tags: List<String>): List<String> {
    val seen = LinkedHashSet<String>()
    tags.forEach { tag ->
        tag.split(',').forEach { part ->
            val trimmed = part.trim()
            if (trimmed.isNotEmpty()) seen.add(trimmed)
        }
    }
    return seen.toList()
}

fun addTags(current: List<String>, raw: String): List<String> {
    val additions = normalizeTags(listOf(raw))
    if (additions.isEmpty()) return current
    val taken = current.mapTo(HashSet()) { it.lowercase() }
    val next = current.toMutableList()
    additions.forEach { tag ->
        if (taken.add(tag.lowercase())) next.add(tag)
    }
    return next
}

fun tagSuggestions(
    known: List<String>,
    selected: List<String>,
    query: String,
    limit: Int = 8,
): List<String> {
    val taken = selected.mapTo(HashSet()) { it.trim().lowercase() }
    val needle = query.trim().lowercase()
    val seen = HashSet<String>()
    val matches = ArrayList<String>(limit)
    for (tag in known) {
        val lower = tag.lowercase()
        if (lower in taken || !seen.add(lower)) continue
        if (needle.isNotEmpty() && needle !in lower) continue
        matches.add(tag)
        if (matches.size == limit) break
    }
    return matches
}
