package com.crowdersoup.vtodo.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.InputChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import com.crowdersoup.vtodo.R
import com.crowdersoup.vtodo.today.ChipFilter
import com.crowdersoup.vtodo.today.ListQuery
import com.crowdersoup.vtodo.today.OpenTask
import com.crowdersoup.vtodo.today.TodayTask
import com.crowdersoup.vtodo.today.dueLabel
import com.crowdersoup.vtodo.today.matching
import com.crowdersoup.vtodo.today.openDateLabel
import com.crowdersoup.vtodo.today.recurrenceLabel
import com.crowdersoup.vtodo.today.taskNumber
import java.time.LocalDate
import java.util.Locale

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TaskListScreen(state: AppUiState, viewModel: AppViewModel) {
    val today = LocalDate.now()
    val query = state.query
    val todayShown = remember(state.today, query) { state.today.matching(query) }
    val openShown = remember(state.open, query) { state.open.matching(query) }
    // Back clears the search before it leaves the app.
    BackHandler(enabled = query.isActive, onBack = viewModel::clearQuery)
    Scaffold(
        topBar = {
            Column {
                TopAppBar(
                    title = { Text(stringResource(R.string.app_name)) },
                    actions = {
                        if (state.refreshing) {
                            CircularProgressIndicator(
                                modifier = Modifier
                                    .padding(end = 16.dp)
                                    .size(20.dp),
                                strokeWidth = 2.dp,
                            )
                        } else {
                            TextButton(onClick = viewModel::refresh) {
                                Text(stringResource(R.string.refresh))
                            }
                        }
                        TextButton(onClick = viewModel::signOut) {
                            Text(stringResource(R.string.sign_out))
                        }
                    },
                )
                SearchField(text = query.text, onChange = viewModel::search)
                Row(
                    modifier = Modifier.padding(start = 16.dp, end = 16.dp, bottom = 8.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    FilterChip(
                        selected = state.section == Section.Today,
                        onClick = { viewModel.showSection(Section.Today) },
                        label = { Text(sectionLabel(R.string.today, todayShown.size, query)) },
                    )
                    FilterChip(
                        selected = state.section == Section.Open,
                        onClick = { viewModel.showSection(Section.Open) },
                        label = { Text(sectionLabel(R.string.open_tasks, openShown.size, query)) },
                    )
                }
                if (query.filters.isNotEmpty()) {
                    ActiveFilters(query, viewModel)
                }
            }
        },
        floatingActionButton = {
            ExtendedFloatingActionButton(onClick = viewModel::startNewTask) {
                Text(stringResource(R.string.add_task))
            }
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
        ) {
            state.message?.let { note ->
                Text(
                    text = note,
                    color = MaterialTheme.colorScheme.error,
                    modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp),
                )
            }
            when (state.section) {
                Section.Today -> TodayList(state, todayShown, today, viewModel)
                Section.Open -> OpenList(state, openShown, today, viewModel)
            }
        }
    }
}

@Composable
private fun sectionLabel(name: Int, count: Int, query: ListQuery): String {
    val label = stringResource(name)
    // Counts only help while searching: they say whether the other tab has matches.
    return if (query.isActive) "$label · $count" else label
}

@Composable
private fun SearchField(text: String, onChange: (String) -> Unit) {
    val focus = LocalFocusManager.current
    OutlinedTextField(
        value = text,
        onValueChange = onChange,
        modifier = Modifier
            .fillMaxWidth()
            .padding(start = 16.dp, end = 16.dp, bottom = 8.dp),
        placeholder = { Text(stringResource(R.string.search_hint)) },
        singleLine = true,
        trailingIcon = if (text.isNotEmpty()) {
            {
                TextButton(onClick = { onChange("") }) {
                    Text(stringResource(R.string.clear))
                }
            }
        } else {
            null
        },
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
        keyboardActions = KeyboardActions(onSearch = { focus.clearFocus() }),
    )
}

@Composable
private fun ActiveFilters(query: ListQuery, viewModel: AppViewModel) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .horizontalScroll(rememberScrollState())
            .padding(start = 16.dp, end = 16.dp, bottom = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        query.filters.forEach { filter ->
            InputChip(
                selected = true,
                onClick = { viewModel.toggleFilter(filter) },
                label = { Text(filterLabel(filter)) },
                trailingIcon = { Text("✕", style = MaterialTheme.typography.labelLarge) },
            )
        }
        if (query.filters.size > 1) {
            TextButton(onClick = viewModel::clearQuery) {
                Text(stringResource(R.string.clear_all))
            }
        }
    }
}

@Composable
private fun filterLabel(filter: ChipFilter): String = when (filter) {
    is ChipFilter.Tag -> stringResource(R.string.filter_tag, filter.name)
    is ChipFilter.Status -> stringResource(R.string.filter_status, filter.name)
    is ChipFilter.Workspace -> stringResource(R.string.filter_workspace, filter.name)
}

@Composable
private fun TodayList(state: AppUiState, tasks: List<TodayTask>, today: LocalDate, viewModel: AppViewModel) {
    if (tasks.isEmpty()) {
        EmptyState(stringResource(R.string.nothing_due), state.query, viewModel)
        return
    }
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(bottom = 96.dp),
    ) {
        items(tasks, key = { it.id }) { task ->
            CheckRow(
                id = task.id,
                title = task.title,
                subtitle = dueLabel(task, today, Locale.getDefault()),
                overdue = task.dueDate < today,
                statusName = task.statusName,
                statusColor = task.statusColor,
                tags = task.tags,
                recurrenceDays = task.recurrenceDays,
                workspaceId = task.workspaceId,
                workspaceName = task.workspaceName,
                query = state.query,
                enabled = task.id !in state.busy,
                onComplete = { viewModel.complete(task.id) },
                onOpen = { viewModel.showTask(task.id) },
                onFilter = viewModel::toggleFilter,
            )
        }
    }
}

@Composable
private fun OpenList(state: AppUiState, tasks: List<OpenTask>, today: LocalDate, viewModel: AppViewModel) {
    if (tasks.isEmpty()) {
        EmptyState(stringResource(R.string.nothing_open), state.query, viewModel)
        return
    }
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(bottom = 96.dp),
    ) {
        items(tasks, key = { it.id }) { task ->
            CheckRow(
                id = task.id,
                title = task.title,
                subtitle = openDateLabel(task, today, Locale.getDefault()),
                overdue = task.dueDate != null && task.dueDate < today,
                statusName = task.statusName,
                statusColor = task.statusColor,
                tags = task.tags,
                recurrenceDays = task.recurrenceDays,
                workspaceId = task.workspaceId,
                workspaceName = task.workspaceName,
                query = state.query,
                enabled = task.id !in state.busy,
                onComplete = { viewModel.complete(task.id) },
                onOpen = { viewModel.showTask(task.id) },
                onFilter = viewModel::toggleFilter,
            )
        }
    }
}

@Composable
private fun EmptyState(emptyText: String, query: ListQuery, viewModel: AppViewModel) {
    if (!query.isActive) {
        EmptyText(emptyText)
        return
    }
    Column {
        EmptyText(stringResource(R.string.no_matches))
        TextButton(
            onClick = viewModel::clearQuery,
            modifier = Modifier.padding(horizontal = 8.dp),
        ) {
            Text(stringResource(R.string.clear_search))
        }
    }
}

@Composable
private fun EmptyText(text: String) {
    Text(
        text = text,
        style = MaterialTheme.typography.bodyLarge,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.padding(horizontal = 16.dp, vertical = 24.dp),
    )
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun CheckRow(
    id: Long,
    title: String,
    subtitle: String?,
    overdue: Boolean,
    statusName: String,
    statusColor: String,
    tags: List<String>,
    recurrenceDays: Int?,
    workspaceId: Long,
    workspaceName: String,
    query: ListQuery,
    enabled: Boolean,
    onComplete: () -> Unit,
    onOpen: () -> Unit,
    onFilter: (ChipFilter) -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 8.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Checkbox(
            checked = false,
            onCheckedChange = { onComplete() },
            enabled = enabled,
        )
        Column(
            modifier = Modifier
                .weight(1f)
                .clickable(onClick = onOpen)
                .padding(vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    text = taskNumber(id),
                    style = MaterialTheme.typography.bodyLarge,
                    fontFamily = FontFamily.Monospace,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Text(text = title, style = MaterialTheme.typography.bodyLarge)
            }
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                // Tapping a chip narrows the list to tasks that share it.
                if (workspaceName.isNotBlank()) {
                    val filter = ChipFilter.Workspace(workspaceId, workspaceName)
                    MetaChip(text = workspaceName, onClick = { onFilter(filter) }, active = query.has(filter))
                }
                if (statusName.isNotBlank()) {
                    val filter = ChipFilter.Status(statusName, statusColor)
                    StatusChip(
                        name = statusName,
                        colorHex = statusColor,
                        selected = true,
                        onClick = { onFilter(filter) },
                        active = query.has(filter),
                    )
                }
                tags.forEach { tag ->
                    val filter = ChipFilter.Tag(tag)
                    TagChip(tag, onClick = { onFilter(filter) }, active = query.has(filter))
                }
                recurrenceDays?.takeIf { it >= 1 }?.let { days -> MetaChip(recurrenceLabel(days)) }
            }
            if (!subtitle.isNullOrBlank()) {
                Text(
                    text = subtitle,
                    style = MaterialTheme.typography.bodySmall,
                    color = if (overdue) {
                        MaterialTheme.colorScheme.error
                    } else {
                        MaterialTheme.colorScheme.onSurfaceVariant
                    },
                )
            }
        }
    }
}
