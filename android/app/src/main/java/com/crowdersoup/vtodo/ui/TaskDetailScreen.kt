package com.crowdersoup.vtodo.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.crowdersoup.vtodo.R
import com.crowdersoup.vtodo.today.fieldValues
import com.crowdersoup.vtodo.today.Destination
import com.crowdersoup.vtodo.today.WorkspaceRecord
import com.crowdersoup.vtodo.today.projectById
import com.crowdersoup.vtodo.today.ChipFilter
import com.crowdersoup.vtodo.today.TaskLink
import com.crowdersoup.vtodo.today.dueChipLabel
import com.crowdersoup.vtodo.today.fileSizeLabel
import com.crowdersoup.vtodo.today.recurrenceLabel
import com.crowdersoup.vtodo.today.taskNumber
import java.time.LocalDate
import java.util.Locale

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun TaskDetailScreen(state: AppUiState, viewModel: AppViewModel) {
    val draft = state.draft
    val uriHandler = LocalUriHandler.current
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .statusBarsPadding()
            .navigationBarsPadding()
            .padding(start = 16.dp, end = 16.dp, top = 12.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(20.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            RoundButton(icon = VIcons.Back, description = stringResource(R.string.back), onClick = viewModel::showList)
            Spacer(Modifier.weight(1f))
            if (draft != null) {
                RoundButton(icon = VIcons.Edit, description = stringResource(R.string.edit_task), onClick = viewModel::startEditing)
            }
        }
        if (draft == null) {
            Text(text = stringResource(R.string.nothing_open), color = MaterialTheme.colorScheme.onSurfaceVariant)
            return@Column
        }
        val today = LocalDate.now()
        val due = draft.dueDate.takeIf { it.isNotBlank() }?.let { runCatching { LocalDate.parse(it) }.getOrNull() }
        val repeatDays = draft.recurrenceDays.toIntOrNull()?.takeIf { it >= 1 }

        state.message?.let { note ->
            Text(text = note, color = MaterialTheme.colorScheme.error)
        }

        Column(modifier = Modifier.padding(horizontal = 4.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    text = taskNumber(draft.id),
                    style = MaterialTheme.typography.labelLarge,
                    color = Vtodo.colors.inkSubtle,
                )
                if (draft.isBlocked) {
                    Pill(text = stringResource(R.string.blocked), small = true, tone = ChipTone.Danger, icon = VIcons.Blocked)
                }
            }
            Text(text = draft.title, style = MaterialTheme.typography.headlineMedium)
        }

        RowCard {
            PropertyRow(VIcons.Folder, stringResource(R.string.project)) {
                ProjectPicker(
                    workspaces = state.workspaces,
                    current = Destination(draft.workspaceId, draft.projectId),
                    workspaceName = draft.workspaceName,
                    enabled = draft.id !in state.busy,
                    onPick = viewModel::moveToProject,
                )
            }
            RowDivider()
            PropertyRow(VIcons.User, stringResource(R.string.assignee)) {
                Text(
                    text = draft.assigneeName.takeIf { draft.assigneeId != null && it.isNotBlank() }
                        ?: stringResource(R.string.unassigned),
                    style = MaterialTheme.typography.bodyLarge,
                    color = if (draft.assigneeId == null) Vtodo.colors.inkSubtle else MaterialTheme.colorScheme.onSurface,
                )
            }
            RowDivider()
            PropertyRow(VIcons.Clock, stringResource(R.string.due_date)) {
                if (due != null) {
                    Pill(
                        text = dueChipLabel(due, draft.dueTime, today, Locale.getDefault()),
                        small = true,
                        tone = when {
                            due < today -> ChipTone.Danger
                            due == today -> ChipTone.Today
                            else -> ChipTone.Plain
                        },
                    )
                } else {
                    Text(stringResource(R.string.no_date), color = Vtodo.colors.inkSubtle)
                }
            }
            if (repeatDays != null) {
                RowDivider()
                PropertyRow(VIcons.Repeat, stringResource(R.string.repeat_every)) {
                    Text(recurrenceLabel(repeatDays))
                }
            }
            // Custom fields, in the workspace's order, with why for the ones that ask.
            val shownFields = fieldValues(
                draft.customFields,
                draft.currentReasons,
                state.fieldsIn(draft.workspaceId),
            )
            FieldRows(shownFields) { value ->
                viewModel.filterList(ChipFilter.Field(value.name, value.value, value.kind))
            }
            if (draft.blockedBy.isNotEmpty()) {
                RowDivider()
                PropertyRow(VIcons.Blocked, stringResource(R.string.blocked_by)) {
                    TaskLinks(draft.blockedBy, onOpen = viewModel::showTask)
                }
            }
            if (draft.blocks.isNotEmpty()) {
                RowDivider()
                PropertyRow(VIcons.Layers, stringResource(R.string.blocks)) {
                    TaskLinks(draft.blocks, onOpen = viewModel::showTask)
                }
            }
            if (draft.tags.isNotEmpty()) {
                RowDivider()
                PropertyRow(VIcons.Tag, stringResource(R.string.tags)) {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        draft.tags.forEach { tag ->
                            Pill(text = tag, small = true, onClick = { viewModel.filterList(ChipFilter.Tag(tag)) })
                        }
                    }
                }
            }
        }

        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            SectionLabel(stringResource(R.string.status))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                state.statuses.filter { it.workspaceId == draft.workspaceId }.forEach { item ->
                    StatusChip(
                        name = item.name.ifBlank { item.slug },
                        colorHex = item.color,
                        selected = item.slug == draft.statusSlug,
                        onClick = if (draft.id in state.busy) null else ({ viewModel.moveTask(item.slug) }),
                    )
                }
            }
        }

        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            SectionLabel(stringResource(R.string.notes))
            if (draft.notes.isBlank()) {
                Text(
                    text = stringResource(R.string.notes_empty),
                    style = MaterialTheme.typography.bodyLarge,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(horizontal = 6.dp),
                )
            } else {
                // Notes read in Literata, like a vJournal note.
                MaterialTheme(typography = MaterialTheme.typography.copy(bodyLarge = NoteText)) {
                    NotesView(draft.notes, modifier = Modifier.padding(horizontal = 6.dp))
                }
            }
        }

        FilesSection(state.files, onOpen = { id -> viewModel.openFile(id) { uriHandler.openUri(it) } })

        RemoveTaskControl(
            enabled = draft.id !in state.busy && !state.saving,
            onRemove = viewModel::deleteTask,
        )
    }
}

/**
 * The tasks on one side of a dependency, one per line: "#12 Design the API".
 * A done one is struck through. Tapping one opens it, when it's on this
 * phone (open tasks are).
 */
@Composable
private fun TaskLinks(links: List<TaskLink>, onOpen: (Long) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        links.forEach { link ->
            val label = "${taskNumber(link.id)} ${link.title}"
            Text(
                text = if (link.isDone) stringResource(R.string.link_done, label) else label,
                style = MaterialTheme.typography.bodyLarge.copy(
                    textDecoration = if (link.isDone) TextDecoration.LineThrough else null,
                ),
                color = if (link.isDone) Vtodo.colors.inkSubtle else MaterialTheme.colorScheme.onSurface,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier
                    .clip(RoundedCornerShape(6.dp))
                    .then(if (link.isDone) Modifier else Modifier.clickable { onOpen(link.id) }),
            )
        }
    }
}

/** The task's project (or Inbox); tap to file it somewhere else, here or in another workspace. */
@Composable
private fun ProjectPicker(
    workspaces: List<WorkspaceRecord>,
    current: Destination,
    workspaceName: String,
    enabled: Boolean,
    onPick: (Destination) -> Unit,
) {
    var open by rememberSaveable { mutableStateOf(false) }
    val project = current.projectId?.let { workspaces.projectById(it) }
    val name = project?.name ?: stringResource(R.string.inbox)
    Box {
        ProjectPill(
            label = if (workspaceName.isBlank()) name else "$workspaceName · $name",
            color = project?.color,
            onClick = if (enabled) ({ open = true }) else null,
        )
        DestinationMenu(
            expanded = open,
            workspaces = workspaces,
            current = current,
            onDismiss = { open = false },
            onPick = {
                open = false
                onPick(it)
            },
        )
    }
}

@Composable
internal fun PropertyRow(icon: ImageVector, label: String, value: @Composable () -> Unit) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 52.dp)
            .padding(horizontal = 14.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Row(
            modifier = Modifier.width(118.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(9.dp),
        ) {
            Icon(icon, contentDescription = null, tint = Vtodo.colors.inkSubtle, modifier = Modifier.size(18.dp))
            Text(label, style = MaterialTheme.typography.bodyMedium, color = Vtodo.colors.inkSubtle)
        }
        Box(Modifier.weight(1f)) { value() }
    }
}

@Composable
internal fun RemoveTaskControl(enabled: Boolean, onRemove: () -> Unit) {
    var confirm by rememberSaveable { mutableStateOf(false) }
    TextButton(onClick = { confirm = true }, enabled = enabled) {
        Icon(VIcons.Trash, contentDescription = null, tint = MaterialTheme.colorScheme.error, modifier = Modifier.size(18.dp))
        Spacer(Modifier.width(8.dp))
        Text(
            text = stringResource(R.string.remove_task),
            color = MaterialTheme.colorScheme.error,
        )
    }
    if (confirm) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            title = { Text(stringResource(R.string.remove_task_title)) },
            text = { Text(stringResource(R.string.remove_task_body)) },
            confirmButton = {
                TextButton(
                    onClick = {
                        confirm = false
                        onRemove()
                    },
                    enabled = enabled,
                ) {
                    Text(
                        text = stringResource(R.string.remove),
                        color = MaterialTheme.colorScheme.error,
                    )
                }
            },
            dismissButton = {
                TextButton(onClick = { confirm = false }) {
                    Text(stringResource(R.string.cancel))
                }
            },
        )
    }
}

/** Read-only: files are added on the website or through the API. */
@Composable
private fun FilesSection(files: FilesUi, onOpen: (Long) -> Unit) {
    if (!files.loading && files.error == null && files.items.isEmpty()) return
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        SectionLabel(stringResource(R.string.files), count = files.items.size.takeIf { it > 0 })
        when {
            files.loading -> Text(
                text = stringResource(R.string.files_loading),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(horizontal = 6.dp),
            )
            files.error != null -> Text(
                text = files.error,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.error,
                modifier = Modifier.padding(horizontal = 6.dp),
            )
            else -> RowCard {
                val inComment = stringResource(R.string.file_in_comment)
                files.items.forEachIndexed { index, file ->
                    if (index > 0) RowDivider()
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { onOpen(file.id) }
                            .padding(horizontal = 14.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        Box(
                            modifier = Modifier
                                .size(38.dp)
                                .clip(RoundedCornerShape(11.dp))
                                .background(Vtodo.colors.lineSoft),
                            contentAlignment = Alignment.Center,
                        ) {
                            Icon(
                                imageVector = if (file.isImage) VIcons.Image else VIcons.File,
                                contentDescription = null,
                                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.size(18.dp),
                            )
                        }
                        Column(Modifier.weight(1f)) {
                            Text(
                                text = file.filename,
                                style = MaterialTheme.typography.titleSmall,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            Text(
                                text = buildString {
                                    append(fileSizeLabel(file.size))
                                    if (file.comment != null) append(" · ").append(inComment)
                                },
                                style = MaterialTheme.typography.bodySmall,
                                color = Vtodo.colors.inkSubtle,
                            )
                        }
                    }
                }
            }
        }
    }
}
