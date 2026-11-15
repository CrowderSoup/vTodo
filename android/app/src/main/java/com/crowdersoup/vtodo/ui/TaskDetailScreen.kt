package com.crowdersoup.vtodo.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.crowdersoup.vtodo.R
import com.crowdersoup.vtodo.today.ChipFilter
import com.crowdersoup.vtodo.today.dueChipLabel
import com.crowdersoup.vtodo.today.fileSizeLabel
import com.crowdersoup.vtodo.today.recurrenceLabel
import java.time.LocalDate
import java.util.Locale

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun TaskDetailScreen(state: AppUiState, viewModel: AppViewModel) {
    val draft = state.draft
    val uriHandler = LocalUriHandler.current
    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Text(draft?.let { stringResource(R.string.task_number, it.id) } ?: stringResource(R.string.task))
                },
                navigationIcon = {
                    TextButton(onClick = viewModel::showList) {
                        Text(stringResource(R.string.back))
                    }
                },
                actions = {
                    if (draft != null) {
                        TextButton(onClick = viewModel::startEditing) {
                            Text(stringResource(R.string.edit))
                        }
                    }
                },
            )
        },
    ) { padding ->
        if (draft == null) {
            Text(
                text = stringResource(R.string.nothing_open),
                modifier = Modifier.padding(padding).padding(16.dp),
            )
            return@Scaffold
        }
        val today = LocalDate.now()
        val due = draft.dueDate.takeIf { it.isNotBlank() }?.let { runCatching { LocalDate.parse(it) }.getOrNull() }
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            state.message?.let { note ->
                Text(text = note, color = MaterialTheme.colorScheme.error)
            }
            Text(text = draft.title, style = MaterialTheme.typography.headlineSmall)
            val repeatDays = draft.recurrenceDays.toIntOrNull()?.takeIf { it >= 1 }
            if (draft.workspaceName.isNotBlank() || due != null || repeatDays != null) {
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    if (draft.workspaceName.isNotBlank()) {
                        MetaChip(
                            text = draft.workspaceName,
                            onClick = { viewModel.filterList(ChipFilter.Workspace(draft.workspaceId, draft.workspaceName)) },
                        )
                    }
                    if (due != null) {
                        MetaChip(
                            text = dueChipLabel(due, draft.dueTime, today, Locale.getDefault()),
                            danger = due < today,
                        )
                    }
                    if (repeatDays != null) {
                        MetaChip(text = recurrenceLabel(repeatDays))
                    }
                }
            }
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
            if (draft.tags.isNotEmpty()) {
                SectionLabel(stringResource(R.string.tags))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    draft.tags.forEach { tag ->
                        TagChip(tag, onClick = { viewModel.filterList(ChipFilter.Tag(tag)) })
                    }
                }
            }
            SectionLabel(stringResource(R.string.notes))
            if (draft.notes.isBlank()) {
                Text(
                    text = stringResource(R.string.notes_empty),
                    style = MaterialTheme.typography.bodyLarge,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            } else {
                NotesView(draft.notes)
            }
            FilesSection(state.files, onOpen = { id -> viewModel.openFile(id) { uriHandler.openUri(it) } })
            RemoveTaskControl(
                enabled = draft.id !in state.busy && !state.saving,
                onRemove = viewModel::deleteTask,
            )
        }
    }
}

@Composable
internal fun RemoveTaskControl(enabled: Boolean, onRemove: () -> Unit) {
    var confirm by rememberSaveable { mutableStateOf(false) }
    TextButton(onClick = { confirm = true }, enabled = enabled) {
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
    SectionLabel(stringResource(R.string.files))
    when {
        files.loading -> Text(
            text = stringResource(R.string.files_loading),
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        files.error != null -> Text(
            text = files.error,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.error,
        )
        else -> Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            val inComment = stringResource(R.string.file_in_comment)
            files.items.forEach { file ->
                TextButton(onClick = { onOpen(file.id) }) {
                    Text(
                        text = buildString {
                            append(if (file.isImage) "🖼 " else "📄 ")
                            append(file.filename)
                            append(" · ")
                            append(fileSizeLabel(file.size))
                            if (file.comment != null) append(" · ").append(inComment)
                        },
                        style = MaterialTheme.typography.bodyLarge,
                    )
                }
            }
        }
    }
}

@Composable
internal fun SectionLabel(text: String) {
    Text(
        text = text.uppercase(),
        style = MaterialTheme.typography.labelSmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}
