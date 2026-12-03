package com.crowdersoup.vtodo.ui

import android.text.format.DateFormat
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuAnchorType
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimePicker
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.crowdersoup.vtodo.R
import com.crowdersoup.vtodo.today.AssigneeRecord
import com.crowdersoup.vtodo.today.Destination
import com.crowdersoup.vtodo.today.RECURRENCE_FROM_COMPLETION
import com.crowdersoup.vtodo.today.RECURRENCE_FROM_DUE_DATE
import com.crowdersoup.vtodo.today.WorkspaceRecord
import com.crowdersoup.vtodo.today.addTags
import com.crowdersoup.vtodo.today.normalizeTags
import com.crowdersoup.vtodo.today.placeLabel
import com.crowdersoup.vtodo.today.projectById
import com.crowdersoup.vtodo.today.tagSuggestions
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * New task and edit task, laid out like the task page: a big title, one card
 * of properties (project, due, repeat, status, tags) and the notes in their
 * own card, in the reading font. Save is always in reach at the top.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun TaskEditorScreen(state: AppUiState, viewModel: AppViewModel) {
    val creating = state.screen == Screen.NewTask
    val draft = state.draft
    val title = if (creating) state.newTask.title else draft?.title.orEmpty()
    val notes = if (creating) state.newTask.notes else draft?.notes.orEmpty()
    val dueDate = if (creating) state.newTask.dueDate else draft?.dueDate.orEmpty()
    val dueTime = if (creating) state.newTask.dueTime else draft?.dueTime
    val tags = if (creating) state.newTask.tags else draft?.tags.orEmpty()
    val recurrenceDays = if (creating) state.newTask.recurrenceDays else draft?.recurrenceDays.orEmpty()
    val recurrenceFrom = if (creating) {
        state.newTask.recurrenceFrom
    } else {
        draft?.recurrenceFrom ?: RECURRENCE_FROM_COMPLETION
    }
    var pendingTag by rememberSaveable { mutableStateOf("") }
    val knownTags = normalizeTags(state.today.flatMap { it.tags } + state.open.flatMap { it.tags })

    fun update(
        title: String? = null,
        notes: String? = null,
        dueDate: String? = null,
        dueTime: LocalTime? = null,
        clearDueTime: Boolean = false,
        tags: List<String>? = null,
        recurrenceDays: String? = null,
        recurrenceFrom: String? = null,
    ) {
        if (creating) {
            viewModel.updateNewTask(title, notes, dueDate, dueTime, clearDueTime, tags, recurrenceDays, recurrenceFrom)
        } else {
            viewModel.updateDraft(title, notes, dueDate, dueTime, clearDueTime, tags, recurrenceDays, recurrenceFrom)
        }
    }

    fun save() {
        // A tag still being typed counts.
        val next = addTags(tags, pendingTag)
        pendingTag = ""
        update(tags = next)
        if (creating) viewModel.saveNewTask() else viewModel.saveTask()
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .statusBarsPadding()
            .imePadding()
            .verticalScroll(rememberScrollState())
            .navigationBarsPadding()
            .padding(start = 16.dp, end = 16.dp, top = 12.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(18.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            RoundButton(icon = VIcons.Back, description = stringResource(R.string.back), onClick = viewModel::backFromEditor)
            Text(
                text = stringResource(if (creating) R.string.new_task else R.string.edit_task),
                style = MaterialTheme.typography.titleMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.weight(1f),
            )
            SaveButton(
                label = stringResource(if (creating) R.string.add_task else R.string.save),
                saving = state.saving,
                enabled = title.isNotBlank(),
                onClick = ::save,
            )
        }

        state.message?.let { note ->
            Text(text = note, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(horizontal = 4.dp))
        }

        TitleField(value = title, autofocus = creating, onChange = { update(title = it) }, onDone = ::save)

        RowCard {
            if (creating) {
                PropertyRow(VIcons.Folder, stringResource(R.string.project)) {
                    ProjectValue(
                        workspaces = state.workspaces,
                        destination = state.newTask.destination,
                        onPick = { viewModel.updateNewTask(destination = it) },
                    )
                }
                RowDivider()
            } else if (draft != null) {
                PropertyRow(VIcons.List, stringResource(R.string.status)) {
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        state.statuses.filter { it.workspaceId == draft.workspaceId }.forEach { status ->
                            StatusChip(
                                name = status.name.ifBlank { status.slug },
                                colorHex = status.color,
                                selected = status.slug == draft.statusSlug,
                                onClick = if (draft.id in state.busy) null else ({ viewModel.moveTask(status.slug) }),
                            )
                        }
                    }
                }
                RowDivider()
            }
            PropertyRow(VIcons.User, stringResource(R.string.assignee)) {
                AssigneePicker(
                    people = state.assigneesIn(if (creating) state.newTask.destination.workspaceId else draft?.workspaceId ?: 0L),
                    selected = if (creating) state.newTask.assigneeId else draft?.assigneeId,
                    selectedName = if (creating) "" else draft?.assigneeName.orEmpty(),
                    onPick = viewModel::setAssignee,
                )
            }
            RowDivider()
            PropertyRow(VIcons.Clock, stringResource(R.string.due_date)) {
                DueValue(value = dueDate, onChange = { update(dueDate = it) })
            }
            if (dueDate.isNotBlank()) {
                RowDivider()
                PropertyRow(VIcons.Clock, stringResource(R.string.due_time)) {
                    TimeValue(value = dueTime, onChange = { update(dueTime = it, clearDueTime = it == null) })
                }
            }
            RowDivider()
            PropertyRow(VIcons.Repeat, stringResource(R.string.repeat)) {
                RepeatValue(days = recurrenceDays, onDays = { update(recurrenceDays = it) })
            }
            if (recurrenceDays.toIntOrNull()?.let { it >= 1 } == true) {
                RowDivider()
                PropertyRow(VIcons.Refresh, stringResource(R.string.repeat_from)) {
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Choice(
                            text = stringResource(R.string.repeat_from_completion),
                            selected = recurrenceFrom != RECURRENCE_FROM_DUE_DATE,
                            onClick = { update(recurrenceFrom = RECURRENCE_FROM_COMPLETION) },
                        )
                        Choice(
                            text = stringResource(R.string.repeat_from_due),
                            selected = recurrenceFrom == RECURRENCE_FROM_DUE_DATE,
                            onClick = { update(recurrenceFrom = RECURRENCE_FROM_DUE_DATE) },
                        )
                    }
                }
            }
            RowDivider()
            PropertyRow(VIcons.Tag, stringResource(R.string.tags)) {
                TagsValue(
                    tags = tags,
                    pending = pendingTag,
                    known = knownTags,
                    onPending = { pendingTag = it },
                    onTags = { update(tags = it) },
                )
            }
        }

        FieldsCard(
            fields = if (creating) state.fieldsIn(state.newTask.destination.workspaceId) else state.fieldsIn(draft?.workspaceId ?: 0L),
            values = if (creating) state.newTask.customFields else draft?.customFields.orEmpty(),
            before = if (creating) emptyMap() else draft?.baseline?.customFields.orEmpty(),
            reasons = if (creating) state.newTask.fieldReasons else draft?.fieldReasons.orEmpty(),
            currentReasons = if (creating) emptyMap() else draft?.currentReasons.orEmpty(),
            onValue = viewModel::setField,
            onReason = viewModel::setFieldReason,
        )

        NotesCard(notes = notes, onChange = { update(notes = it) })

        if (!creating) {
            RemoveTaskControl(enabled = !state.saving, onRemove = viewModel::deleteTask)
        }
    }
}

@Composable
private fun SaveButton(label: String, saving: Boolean, enabled: Boolean, onClick: () -> Unit) {
    val active = enabled && !saving
    Row(
        modifier = Modifier
            .heightIn(min = 44.dp)
            .clip(CircleShape)
            .background(if (active) MaterialTheme.colorScheme.primary else Vtodo.colors.lineSoft)
            .clickable(enabled = active, role = Role.Button, onClick = onClick)
            .padding(horizontal = 18.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        val fg = if (active) MaterialTheme.colorScheme.onPrimary else Vtodo.colors.inkSubtle
        if (saving) {
            CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp, color = fg)
        } else {
            Icon(VIcons.Check, contentDescription = null, tint = fg, modifier = Modifier.size(18.dp))
        }
        Text(label, style = MaterialTheme.typography.labelLarge, color = fg)
    }
}

/** The title, big and borderless, like the task page's heading. */
@Composable
private fun TitleField(value: String, autofocus: Boolean, onChange: (String) -> Unit, onDone: () -> Unit) {
    val focus = remember { FocusRequester() }
    if (autofocus) {
        LaunchedEffect(Unit) { runCatching { focus.requestFocus() } }
    }
    val style = MaterialTheme.typography.headlineMedium.copy(color = MaterialTheme.colorScheme.onSurface)
    BasicTextField(
        value = value,
        onValueChange = { onChange(it.replace("\n", " ")) },
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 4.dp)
            .focusRequester(focus),
        textStyle = style,
        cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
        keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences, imeAction = ImeAction.Done),
        keyboardActions = KeyboardActions(onDone = { onDone() }),
        decorationBox = { inner ->
            Box {
                if (value.isEmpty()) {
                    Text(stringResource(R.string.title_hint), style = style.copy(color = Vtodo.colors.inkSubtle))
                }
                inner()
            }
        },
    )
}

/** A choice among a few: selected is teal, the rest plain. */
@Composable
private fun Choice(text: String, selected: Boolean, onClick: () -> Unit, icon: androidx.compose.ui.graphics.vector.ImageVector? = null) {
    Pill(text = text, tone = if (selected) ChipTone.Teal else ChipTone.Plain, icon = icon, onClick = onClick)
}

/** Where a new task goes: a workspace's Inbox or one of its projects. */
@Composable
private fun ProjectValue(
    workspaces: List<WorkspaceRecord>,
    destination: Destination,
    onPick: (Destination) -> Unit,
) {
    var open by rememberSaveable { mutableStateOf(false) }
    Box {
        val project = destination.projectId?.let { workspaces.projectById(it) }
        ProjectPill(
            label = workspaces.placeLabel(destination.workspaceId, destination.projectId, stringResource(R.string.inbox)),
            color = project?.color,
            onClick = { open = true },
        )
        DestinationMenu(
            expanded = open,
            workspaces = workspaces,
            current = destination,
            onDismiss = { open = false },
            onPick = {
                open = false
                onPick(it)
            },
        )
    }
}

/** No date, Today, Tomorrow, or any day from the calendar. */
@OptIn(ExperimentalLayoutApi::class, ExperimentalMaterial3Api::class)
@Composable
private fun DueValue(value: String, onChange: (String) -> Unit) {
    var picking by rememberSaveable { mutableStateOf(false) }
    val today = LocalDate.now()
    val parsed = value.takeIf { it.isNotBlank() }?.let { runCatching { LocalDate.parse(it) }.getOrNull() }
    val other = parsed != null && parsed != today && parsed != today.plusDays(1)
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Choice(stringResource(R.string.no_date), selected = parsed == null, onClick = { onChange("") })
        Choice(stringResource(R.string.today), selected = parsed == today, onClick = { onChange(today.toString()) })
        Choice(
            stringResource(R.string.tomorrow),
            selected = parsed == today.plusDays(1),
            onClick = { onChange(today.plusDays(1).toString()) },
        )
        Choice(
            text = if (other) parsed!!.format(DateTimeFormatter.ofPattern("EEE, MMM d", Locale.getDefault())) else stringResource(R.string.pick_date),
            selected = other,
            icon = VIcons.Calendar,
            onClick = { picking = true },
        )
    }
    if (picking) {
        val pickerState = rememberDatePickerState(
            initialSelectedDateMillis = (parsed ?: today).atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli(),
        )
        DatePickerDialog(
            onDismissRequest = { picking = false },
            confirmButton = {
                TextButton(
                    onClick = {
                        pickerState.selectedDateMillis?.let { millis ->
                            onChange(Instant.ofEpochMilli(millis).atZone(ZoneOffset.UTC).toLocalDate().toString())
                        }
                        picking = false
                    },
                ) { Text(stringResource(R.string.done)) }
            },
            dismissButton = {
                TextButton(onClick = { picking = false }) { Text(stringResource(R.string.cancel)) }
            },
        ) {
            DatePicker(state = pickerState)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun TimeValue(value: LocalTime?, onChange: (LocalTime?) -> Unit) {
    var picking by rememberSaveable { mutableStateOf(false) }
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
        if (value == null) {
            Choice(stringResource(R.string.add_time), selected = false, icon = VIcons.Plus, onClick = { picking = true })
        } else {
            Choice(
                text = value.format(DateTimeFormatter.ofPattern("h:mm a", Locale.getDefault())),
                selected = true,
                onClick = { picking = true },
            )
            ClearButton(description = stringResource(R.string.clear_time), onClick = { onChange(null) })
        }
    }
    if (picking) {
        val pickerState = rememberTimePickerState(
            initialHour = value?.hour ?: 9,
            initialMinute = value?.minute ?: 0,
            is24Hour = DateFormat.is24HourFormat(LocalContext.current),
        )
        AlertDialog(
            onDismissRequest = { picking = false },
            confirmButton = {
                TextButton(
                    onClick = {
                        onChange(LocalTime.of(pickerState.hour, pickerState.minute))
                        picking = false
                    },
                ) { Text(stringResource(R.string.done)) }
            },
            dismissButton = {
                TextButton(onClick = { picking = false }) { Text(stringResource(R.string.cancel)) }
            },
            text = { TimePicker(state = pickerState) },
        )
    }
}

private val RepeatPresets = listOf(1, 7, 14, 30)

/** Never, a few common schedules, or every N days. */
@Composable
private fun RepeatValue(days: String, onDays: (String) -> Unit) {
    var open by rememberSaveable { mutableStateOf(false) }
    val current = days.toIntOrNull()?.takeIf { it >= 1 }
    var custom by rememberSaveable { mutableStateOf(current != null && current !in RepeatPresets) }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Box {
            Choice(
                text = when {
                    custom -> stringResource(R.string.repeat_custom)
                    current == null -> stringResource(R.string.repeat_never)
                    else -> repeatLabel(current)
                },
                selected = current != null || custom,
                icon = VIcons.ChevronDown,
                onClick = { open = true },
            )
            DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
                DropdownMenuItem(
                    text = { Text(stringResource(R.string.repeat_never)) },
                    onClick = {
                        open = false
                        custom = false
                        onDays("")
                    },
                )
                RepeatPresets.forEach { preset ->
                    DropdownMenuItem(
                        text = { Text(repeatLabel(preset)) },
                        onClick = {
                            open = false
                            custom = false
                            onDays(preset.toString())
                        },
                    )
                }
                DropdownMenuItem(
                    text = { Text(stringResource(R.string.repeat_custom)) },
                    onClick = {
                        open = false
                        custom = true
                    },
                )
            }
        }
        if (custom) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.every), style = MaterialTheme.typography.bodyMedium)
                InlineField(
                    value = days,
                    onChange = { raw -> onDays(raw.filter { it.isDigit() }.take(4)) },
                    placeholder = "7",
                    keyboardType = KeyboardType.Number,
                    modifier = Modifier.width(64.dp),
                )
                Text(stringResource(R.string.days), style = MaterialTheme.typography.bodyMedium)
            }
        }
    }
}

@Composable
private fun repeatLabel(days: Int): String = when (days) {
    1 -> stringResource(R.string.repeat_daily)
    7 -> stringResource(R.string.repeat_weekly)
    14 -> stringResource(R.string.repeat_two_weeks)
    else -> stringResource(R.string.repeat_every_n, days)
}

/** A small, quiet text field that sits inside a property row. */
@Composable
internal fun InlineField(
    value: String,
    onChange: (String) -> Unit,
    placeholder: String,
    modifier: Modifier = Modifier,
    keyboardType: KeyboardType = KeyboardType.Text,
    imeAction: ImeAction = ImeAction.Done,
    onDone: () -> Unit = {},
) {
    val style = MaterialTheme.typography.bodyMedium.copy(color = MaterialTheme.colorScheme.onSurface)
    BasicTextField(
        value = value,
        onValueChange = onChange,
        modifier = modifier
            .clip(RoundedCornerShape(10.dp))
            .background(Vtodo.colors.lineSoft)
            .padding(horizontal = 10.dp, vertical = 7.dp),
        textStyle = style,
        singleLine = true,
        cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
        keyboardOptions = KeyboardOptions(keyboardType = keyboardType, imeAction = imeAction),
        keyboardActions = KeyboardActions(onDone = { onDone() }),
        decorationBox = { inner ->
            Box {
                if (value.isEmpty()) Text(placeholder, style = style.copy(color = Vtodo.colors.inkSubtle))
                inner()
            }
        },
    )
}

/** Tags as chips (tap one to remove it), then a field to add more, with suggestions. */
@OptIn(ExperimentalLayoutApi::class, ExperimentalMaterial3Api::class)
@Composable
private fun TagsValue(
    tags: List<String>,
    pending: String,
    known: List<String>,
    onPending: (String) -> Unit,
    onTags: (List<String>) -> Unit,
) {
    fun commit(raw: String) {
        val next = addTags(tags, raw)
        if (next != tags) onTags(next)
        onPending("")
    }
    var expanded by rememberSaveable { mutableStateOf(false) }
    val suggestions = tagSuggestions(known, tags, pending)
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
        itemVerticalAlignment = Alignment.CenterVertically,
    ) {
        tags.forEach { tag ->
            Pill(text = tag, icon = VIcons.Close, onClick = { onTags(tags.filterNot { it == tag }) })
        }
        ExposedDropdownMenuBox(
            expanded = expanded && suggestions.isNotEmpty(),
            onExpandedChange = { expanded = it },
        ) {
            InlineField(
                value = pending,
                onChange = { value ->
                    expanded = true
                    if (value.endsWith(",") || value.endsWith("\n")) commit(value.dropLast(1)) else onPending(value)
                },
                placeholder = stringResource(R.string.add_tag),
                modifier = Modifier
                    .widthIn(min = 110.dp, max = 180.dp)
                    .menuAnchor(ExposedDropdownMenuAnchorType.PrimaryEditable)
                    .onFocusChanged { expanded = it.isFocused },
                onDone = {
                    commit(pending)
                    expanded = false
                },
            )
            ExposedDropdownMenu(
                expanded = expanded && suggestions.isNotEmpty(),
                onDismissRequest = { expanded = false },
            ) {
                suggestions.forEach { tag ->
                    DropdownMenuItem(
                        text = { Text(tag) },
                        onClick = { commit(tag) },
                        contentPadding = ExposedDropdownMenuDefaults.ItemContentPadding,
                    )
                }
            }
        }
    }
}

/** Notes in their own card, in the reading font, with a quiet Write / Preview switch. */
@Composable
private fun NotesCard(notes: String, onChange: (String) -> Unit) {
    var preview by rememberSaveable { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            SectionLabel(stringResource(R.string.notes), modifier = Modifier.weight(1f))
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                Pill(
                    text = stringResource(R.string.write),
                    small = true,
                    tone = if (preview) ChipTone.Plain else ChipTone.Teal,
                    onClick = { preview = false },
                )
                Pill(
                    text = stringResource(R.string.preview),
                    small = true,
                    tone = if (preview) ChipTone.Teal else ChipTone.Plain,
                    onClick = { preview = true },
                )
            }
        }
        RowCard {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 180.dp)
                    .padding(horizontal = 16.dp, vertical = 14.dp),
            ) {
                if (preview) {
                    if (notes.isBlank()) {
                        Text(
                            text = stringResource(R.string.notes_empty),
                            style = NoteText.copy(color = Vtodo.colors.inkSubtle),
                        )
                    } else {
                        NotesView(notes)
                    }
                } else {
                    BasicTextField(
                        value = notes,
                        onValueChange = onChange,
                        modifier = Modifier.fillMaxWidth().heightIn(min = 152.dp),
                        textStyle = NoteText.copy(color = MaterialTheme.colorScheme.onSurface),
                        cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
                        keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                        decorationBox = { inner ->
                            Box {
                                if (notes.isEmpty()) {
                                    Text(stringResource(R.string.notes_hint), style = NoteText.copy(color = Vtodo.colors.inkSubtle))
                                }
                                inner()
                            }
                        },
                    )
                }
            }
        }
    }
}

@Composable
private fun ClearButton(description: String, onClick: () -> Unit) {
    Box(
        modifier = Modifier
            .size(28.dp)
            .clip(CircleShape)
            .clickable(role = Role.Button, onClickLabel = description, onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Icon(VIcons.Close, contentDescription = description, tint = Vtodo.colors.inkSubtle, modifier = Modifier.size(16.dp))
    }
}

/** Unassigned, or one of the people (and agents) who can be given the workspace's tasks. */
@Composable
private fun AssigneePicker(
    people: List<AssigneeRecord>,
    selected: Long?,
    selectedName: String,
    onPick: (Long?) -> Unit,
) {
    var open by rememberSaveable { mutableStateOf(false) }
    val label = when {
        selected == null -> stringResource(R.string.unassigned)
        else -> people.firstOrNull { it.id == selected }?.name ?: selectedName.ifBlank { stringResource(R.string.unassigned) }
    }
    Box {
        Pill(
            text = label,
            tone = if (selected == null) ChipTone.Plain else ChipTone.Teal,
            icon = VIcons.ChevronDown,
            onClick = { open = true },
        )
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            DropdownMenuItem(
                text = { Text(stringResource(R.string.unassigned)) },
                onClick = {
                    open = false
                    onPick(null)
                },
            )
            people.forEach { person ->
                DropdownMenuItem(
                    text = { Text(if (person.isAgent) stringResource(R.string.assignee_agent, person.name) else person.name) },
                    onClick = {
                        open = false
                        onPick(person.id)
                    },
                )
            }
        }
    }
}
