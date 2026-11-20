package com.crowdersoup.vtodo.today

/** Kinds of custom field, as the server names them. */
const val FIELD_SELECT = "select"
const val FIELD_PERSON = "person"
const val FIELD_NUMBER = "number"
const val FIELD_TEXT = "text"
const val FIELD_DATE = "date"
const val FIELD_CHECKBOX = "checkbox"

data class FieldOption(val label: String, val color: String = "")

/** A workspace's custom field: Priority, Size, Waiting on. */
data class FieldRecord(
    val id: Long,
    val workspaceId: Long,
    val name: String,
    val kind: String,
    // A select's options; a person field's people.
    val options: List<FieldOption> = emptyList(),
    // Setting it needs a reason (Waiting on), posted as a comment.
    val askReason: Boolean = false,
    val sortOrder: Int = 0,
)

/** One value a task has, ready to show. */
data class FieldValue(
    val name: String,
    val value: String,
    val kind: String = FIELD_TEXT,
    // A select option's color key (the project palette), or blank.
    val color: String = "",
    val askReason: Boolean = false,
    // Why, for a field that asks.
    val reason: String = "",
)

/** A workspace's fields in order. */
fun fieldsFor(fields: List<FieldRecord>, workspaceId: Long): List<FieldRecord> =
    fields.filter { it.workspaceId == workspaceId }.sortedWith(compareBy({ it.sortOrder }, { it.id }))

/**
 * A task's values in its workspace's field order. Values for fields the
 * phone doesn't know (yet) follow, by name.
 */
fun fieldValues(
    values: Map<String, String>,
    reasons: Map<String, String>,
    fields: List<FieldRecord>,
): List<FieldValue> {
    val known = fields.sortedWith(compareBy({ it.sortOrder }, { it.id })).mapNotNull { field ->
        val value = values[field.name]?.takeIf { it.isNotBlank() } ?: return@mapNotNull null
        FieldValue(
            name = field.name,
            value = value,
            kind = field.kind,
            color = field.options.firstOrNull { it.label.equals(value, ignoreCase = true) }?.color.orEmpty(),
            askReason = field.askReason,
            reason = reasons[field.name].orEmpty(),
        )
    }
    val names = fields.mapTo(HashSet()) { it.name }
    val unknown = values.filterKeys { it !in names }.filterValues { it.isNotBlank() }.toSortedMap()
        .map { (name, value) -> FieldValue(name, value, reason = reasons[name].orEmpty()) }
    return known + unknown
}

/** What a task's chip says: "Critical", "Waiting on Avery", "Rating: 4". */
fun fieldChipLabel(value: FieldValue): String = when (value.kind) {
    FIELD_SELECT -> value.value
    FIELD_PERSON -> "${value.name} ${value.value}"
    FIELD_CHECKBOX -> value.name
    else -> "${value.name}: ${value.value}"
}

/**
 * The first field that asks why and was given a new value with no reason, or
 * null when saving can go ahead. The server checks too; this says it sooner.
 */
fun missingReason(
    fields: List<FieldRecord>,
    before: Map<String, String>,
    after: Map<String, String>,
    reasons: Map<String, String>,
): FieldRecord? = fields.firstOrNull { field ->
    val value = after[field.name].orEmpty().trim()
    field.askReason && value.isNotEmpty() &&
        !value.equals(before[field.name].orEmpty().trim(), ignoreCase = true) &&
        reasons[field.name].isNullOrBlank()
}

/** The reasons worth sending: for fields whose value changed, or a new reason for the same value. */
fun reasonsToSend(
    fields: List<FieldRecord>,
    before: Map<String, String>,
    after: Map<String, String>,
    reasons: Map<String, String>,
    current: Map<String, String> = emptyMap(),
): Map<String, String> = reasons.filter { (name, why) ->
    val field = fields.firstOrNull { it.name == name }
    why.isNotBlank() && field?.askReason == true &&
        (after[name].orEmpty().trim() != before[name].orEmpty().trim() || why.trim() != current[name].orEmpty().trim())
}
