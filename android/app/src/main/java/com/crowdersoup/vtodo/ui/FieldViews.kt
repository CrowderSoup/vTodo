package com.crowdersoup.vtodo.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.crowdersoup.vtodo.R
import com.crowdersoup.vtodo.today.FIELD_CHECKBOX
import com.crowdersoup.vtodo.today.FIELD_DATE
import com.crowdersoup.vtodo.today.FIELD_NUMBER
import com.crowdersoup.vtodo.today.FIELD_PERSON
import com.crowdersoup.vtodo.today.FIELD_SELECT
import com.crowdersoup.vtodo.today.FieldRecord
import com.crowdersoup.vtodo.today.FieldValue
import com.crowdersoup.vtodo.today.fieldChipLabel

/**
 * A task's custom field value as a chip: a choice with its color dot, a
 * person (Waiting on Avery, warm when it asks why), or "Name: value".
 */
@Composable
fun FieldChip(
    value: FieldValue,
    active: Boolean = false,
    onClick: (() -> Unit)? = null,
    // False where the field's name is already beside it (the task page).
    showName: Boolean = true,
) {
    val label = when {
        showName -> fieldChipLabel(value)
        value.kind == FIELD_CHECKBOX -> stringResource(R.string.field_yes)
        else -> value.value
    }
    when {
        value.kind == FIELD_SELECT && value.color.isNotBlank() ->
            ProjectPill(label = label, color = value.color, onClick = onClick, selected = active)
        value.kind == FIELD_PERSON -> Pill(
            text = label,
            small = true,
            icon = VIcons.User,
            tone = when {
                active -> ChipTone.Teal
                value.askReason -> ChipTone.Today
                else -> ChipTone.Plain
            },
            onClick = onClick,
        )
        else -> Pill(text = label, small = true, tone = if (active) ChipTone.Teal else ChipTone.Plain, onClick = onClick)
    }
}

/** The fields as rows on the task page, each with why when it asks. Tap a value to filter the list by it. */
@Composable
fun FieldRows(values: List<FieldValue>, onFilter: (FieldValue) -> Unit) {
    values.forEach { value ->
        RowDivider()
        PropertyRow(if (value.kind == FIELD_PERSON) VIcons.User else VIcons.Tag, value.name) {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                FieldChip(value = value, onClick = { onFilter(value) }, showName = false)
                if (value.reason.isNotBlank()) {
                    Text(
                        text = value.reason,
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
    }
}

/**
 * The editor's card of custom fields for the task's workspace. [before] is
 * what the task had when editing started, so a field that asks why can ask
 * for a reason once it's given someone new, or for an answer when it's cleared.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun FieldsCard(
    fields: List<FieldRecord>,
    values: Map<String, String>,
    before: Map<String, String>,
    reasons: Map<String, String>,
    currentReasons: Map<String, String>,
    onValue: (String, String) -> Unit,
    onReason: (String, String) -> Unit,
) {
    if (fields.isEmpty()) return
    RowCard {
        fields.forEachIndexed { index, field ->
            if (index > 0) RowDivider()
            val value = values[field.name].orEmpty()
            PropertyRow(if (field.kind == FIELD_PERSON) VIcons.User else VIcons.Tag, field.name) {
                FieldInput(field, value) { onValue(field.name, it) }
            }
            if (field.askReason) {
                val was = before[field.name].orEmpty()
                val now = currentReasons[field.name].orEmpty()
                val hint = when {
                    value.isNotBlank() && !value.equals(was, ignoreCase = true) ->
                        stringResource(R.string.field_reason_needed, value)
                    value.isBlank() && was.isNotBlank() -> stringResource(R.string.field_answer_hint)
                    value.isNotBlank() -> stringResource(R.string.field_reason_update)
                    else -> null
                }
                if (hint != null) {
                    Column(
                        modifier = Modifier.padding(start = 14.dp, end = 14.dp, bottom = 10.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        if (now.isNotBlank() && value.equals(was, ignoreCase = true)) {
                            Text(
                                text = now,
                                style = MaterialTheme.typography.bodyMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        InlineField(
                            value = reasons[field.name].orEmpty(),
                            onChange = { onReason(field.name, it) },
                            placeholder = hint,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun FieldInput(field: FieldRecord, value: String, onChange: (String) -> Unit) {
    when (field.kind) {
        FIELD_SELECT -> FlowRow(
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            field.options.forEach { option ->
                val selected = option.label.equals(value, ignoreCase = true)
                // Tapping the chosen one again clears it.
                ProjectPill(
                    label = option.label,
                    color = option.color.ifBlank { null },
                    selected = selected,
                    onClick = { onChange(if (selected) "" else option.label) },
                )
            }
        }
        FIELD_PERSON -> PersonInput(field, value, onChange)
        FIELD_CHECKBOX -> {
            val on = value.isNotBlank()
            Pill(
                text = stringResource(R.string.field_yes),
                tone = if (on) ChipTone.Teal else ChipTone.Plain,
                icon = if (on) VIcons.Check else null,
                onClick = { onChange(if (on) "" else "yes") },
            )
        }
        FIELD_NUMBER -> InlineField(
            value = value,
            onChange = { raw -> onChange(raw.filter { it.isDigit() || it == '.' || it == '-' }.take(16)) },
            placeholder = "0",
            keyboardType = KeyboardType.Decimal,
            modifier = Modifier.widthIn(min = 80.dp, max = 140.dp),
        )
        FIELD_DATE -> InlineField(
            value = value,
            onChange = { raw -> onChange(raw.filter { it.isDigit() || it == '-' }.take(10)) },
            placeholder = "2026-12-01",
            keyboardType = KeyboardType.Number,
            modifier = Modifier.widthIn(min = 110.dp, max = 160.dp),
        )
        else -> InlineField(value = value, onChange = onChange, placeholder = field.name, modifier = Modifier.fillMaxWidth())
    }
}

/** Nobody, or one of the people the server says this field can name. */
@Composable
private fun PersonInput(field: FieldRecord, value: String, onChange: (String) -> Unit) {
    var open by rememberSaveable { mutableStateOf(false) }
    Box {
        Pill(
            text = value.ifBlank { stringResource(R.string.field_nobody) },
            tone = if (value.isBlank()) ChipTone.Plain else ChipTone.Teal,
            icon = VIcons.ChevronDown,
            onClick = { open = true },
        )
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            DropdownMenuItem(
                text = { Text(stringResource(R.string.field_nobody)) },
                onClick = {
                    open = false
                    onChange("")
                },
            )
            field.options.forEach { person ->
                DropdownMenuItem(
                    text = { Text(person.label) },
                    onClick = {
                        open = false
                        onChange(person.label)
                    },
                )
            }
        }
    }
}
