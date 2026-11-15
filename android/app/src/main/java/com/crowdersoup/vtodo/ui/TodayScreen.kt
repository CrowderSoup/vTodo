package com.crowdersoup.vtodo.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.crowdersoup.vtodo.R
import com.crowdersoup.vtodo.today.ChipFilter
import com.crowdersoup.vtodo.today.ListQuery
import com.crowdersoup.vtodo.today.matching
import com.crowdersoup.vtodo.today.recurrenceLabel
import com.crowdersoup.vtodo.today.statusColorArgb
import com.crowdersoup.vtodo.today.taskNumber
import java.time.LocalDate
import java.time.LocalTime
import java.time.format.DateTimeFormatter
import java.util.Locale

/** One row of the list, whichever section it came from. */
private data class RowTask(
    val id: Long,
    val title: String,
    val dueDate: LocalDate?,
    val dueTime: LocalTime?,
    val statusName: String,
    val statusColor: String,
    val tags: List<String>,
    val recurrenceDays: Int?,
    val workspaceId: Long,
    val workspaceName: String,
)

private data class RowGroup(val key: String, val label: String, val dot: Color?, val tasks: List<RowTask>)

@Composable
fun TaskListScreen(state: AppUiState, viewModel: AppViewModel) {
    val today = LocalDate.now()
    val query = state.query
    val todayShown = remember(state.today, query) { state.today.matching(query) }
    val openShown = remember(state.open, query) { state.open.matching(query) }
    // Back clears the search before it leaves the app.
    BackHandler(enabled = query.isActive, onBack = viewModel::clearQuery)

    val overdueLabel = stringResource(R.string.overdue)
    val todayLabel = stringResource(R.string.today)
    val groups = remember(state.section, todayShown, openShown, today, overdueLabel, todayLabel) {
        when (state.section) {
            Section.Today -> {
                val rows = todayShown.map {
                    RowTask(
                        it.id, it.title, it.dueDate, it.dueTime, it.statusName, it.statusColor,
                        it.tags, it.recurrenceDays, it.workspaceId, it.workspaceName,
                    )
                }
                listOfNotNull(
                    rows.filter { it.dueDate != null && it.dueDate < today }
                        .takeIf { it.isNotEmpty() }?.let { RowGroup("overdue", overdueLabel, null, it) },
                    rows.filter { it.dueDate == null || it.dueDate >= today }
                        .takeIf { it.isNotEmpty() }?.let { RowGroup("today", todayLabel, null, it) },
                )
            }
            Section.Open -> openShown
                .map {
                    RowTask(
                        it.id, it.title, it.dueDate, it.dueTime, it.statusName, it.statusColor,
                        it.tags, it.recurrenceDays, it.workspaceId, it.workspaceName,
                    )
                }
                .groupBy { it.statusName }
                .map { (name, tasks) ->
                    RowGroup(
                        key = "status:$name",
                        label = name,
                        dot = statusColorArgb(tasks.first().statusColor)?.let(::Color),
                        tasks = tasks,
                    )
                }
        }
    }

    Box(modifier = Modifier.fillMaxSize()) {
        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 120.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            item(key = "head") { ListHeader(state, viewModel, today) }
            item(key = "search") { SearchField(text = query.text, onChange = viewModel::search) }
            if (query.filters.isNotEmpty()) {
                item(key = "filters") { ActiveFilters(query, viewModel) }
            }
            state.notice?.let { note ->
                item(key = "notice") {
                    Pill(text = note, tone = ChipTone.Teal, icon = VIcons.Check, onClick = viewModel::dismissNotice)
                }
            }
            state.message?.let { note ->
                item(key = "message") {
                    Text(text = note, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(horizontal = 6.dp))
                }
            }
            if (groups.isEmpty()) {
                item(key = "empty") {
                    EmptyState(
                        stringResource(if (state.section == Section.Today) R.string.nothing_due else R.string.nothing_open),
                        query,
                        viewModel,
                    )
                }
            }
            groups.forEach { group ->
                item(key = group.key) {
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        SectionLabel(group.label, dot = group.dot, count = group.tasks.size)
                        RowCard {
                            group.tasks.forEachIndexed { index, task ->
                                if (index > 0) RowDivider()
                                CheckRow(
                                    task = task,
                                    today = today,
                                    query = query,
                                    enabled = task.id !in state.busy,
                                    onComplete = { viewModel.complete(task.id) },
                                    onOpen = { viewModel.showTask(task.id) },
                                    onFilter = viewModel::toggleFilter,
                                )
                            }
                        }
                    }
                }
            }
        }

        PillBar(
            left = listOf(
                PillItem(sectionLabel(R.string.today, todayShown.size, query), VIcons.Sun, state.section == Section.Today) {
                    viewModel.showSection(Section.Today)
                },
            ),
            right = listOf(
                PillItem(sectionLabel(R.string.open_tasks, openShown.size, query), VIcons.List, state.section == Section.Open) {
                    viewModel.showSection(Section.Open)
                },
            ),
            newLabel = stringResource(R.string.add_task),
            onNew = viewModel::startNewTask,
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .navigationBarsPadding()
                .padding(bottom = 16.dp),
        )
    }
}

@Composable
private fun ListHeader(state: AppUiState, viewModel: AppViewModel, today: LocalDate) {
    var menu by rememberSaveable { mutableStateOf(false) }
    Column(
        modifier = Modifier
            .statusBarsPadding()
            .padding(top = 12.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box {
                RoundButton(icon = VIcons.More, description = stringResource(R.string.menu), onClick = { menu = true })
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                    DropdownMenuItem(
                        text = { Text(stringResource(R.string.refresh)) },
                        leadingIcon = { Icon(VIcons.Refresh, contentDescription = null, modifier = Modifier.size(20.dp)) },
                        onClick = {
                            menu = false
                            viewModel.refresh()
                        },
                    )
                    DropdownMenuItem(
                        text = { Text(stringResource(R.string.sign_out)) },
                        leadingIcon = { Icon(VIcons.Logout, contentDescription = null, modifier = Modifier.size(20.dp)) },
                        onClick = {
                            menu = false
                            viewModel.signOut()
                        },
                    )
                }
            }
            Spacer(Modifier.weight(1f))
            if (state.refreshing) {
                Box(Modifier.size(44.dp), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator(modifier = Modifier.size(20.dp), strokeWidth = 2.dp)
                }
            } else {
                RoundButton(icon = VIcons.Refresh, description = stringResource(R.string.refresh), onClick = viewModel::refresh)
            }
        }
        Column(modifier = Modifier.padding(horizontal = 4.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(
                text = stringResource(if (state.section == Section.Today) R.string.today else R.string.open_title),
                style = MaterialTheme.typography.headlineLarge,
            )
            Text(
                text = today.format(DateTimeFormatter.ofPattern("EEEE, MMM d", Locale.getDefault())),
                style = MaterialTheme.typography.titleSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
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
    val colors = Vtodo.colors
    OutlinedTextField(
        value = text,
        onValueChange = onChange,
        modifier = Modifier.fillMaxWidth(),
        placeholder = { Text(stringResource(R.string.search_hint)) },
        leadingIcon = { Icon(VIcons.Search, contentDescription = null, modifier = Modifier.size(20.dp)) },
        singleLine = true,
        shape = RoundedCornerShape(16.dp),
        colors = OutlinedTextFieldDefaults.colors(
            unfocusedContainerColor = colors.card,
            focusedContainerColor = colors.card,
            unfocusedBorderColor = colors.line,
        ),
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
            .horizontalScroll(rememberScrollState()),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        query.filters.forEach { filter ->
            Pill(
                text = filterLabel(filter),
                tone = ChipTone.Teal,
                icon = VIcons.Close,
                onClick = { viewModel.toggleFilter(filter) },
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
private fun EmptyState(emptyText: String, query: ListQuery, viewModel: AppViewModel) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .padding(top = 8.dp),
    ) {
        androidx.compose.material3.Surface(
            shape = RoundedCornerShape(18.dp),
            color = Color.Transparent,
            border = BorderStroke(1.dp, Vtodo.colors.line),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(
                modifier = Modifier.padding(vertical = 22.dp, horizontal = 18.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Text(
                    text = if (query.isActive) stringResource(R.string.no_matches) else emptyText,
                    style = MaterialTheme.typography.bodyLarge,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                if (query.isActive) {
                    TextButton(onClick = viewModel::clearQuery) {
                        Text(stringResource(R.string.clear_search))
                    }
                }
            }
        }
    }
}

/** "Nov 14", "Today", "Today · 3:00 PM": the group already says whether it's late. */
private fun shortDue(due: LocalDate, time: LocalTime?, today: LocalDate, locale: Locale): String {
    val day = if (due == today) "Today" else due.format(DateTimeFormatter.ofPattern("MMM d", locale))
    val clock = time?.format(DateTimeFormatter.ofPattern("h:mm a", locale))
    return if (clock == null) day else "$day · $clock"
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun CheckRow(
    task: RowTask,
    today: LocalDate,
    query: ListQuery,
    enabled: Boolean,
    onComplete: () -> Unit,
    onOpen: () -> Unit,
    onFilter: (ChipFilter) -> Unit,
) {
    val colors = Vtodo.colors
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onOpen)
            .padding(start = 4.dp, end = 14.dp, top = 6.dp, bottom = 10.dp),
        verticalAlignment = Alignment.Top,
    ) {
        CheckRing(
            onClick = onComplete,
            enabled = enabled,
            description = stringResource(R.string.complete_task, task.title),
        )
        Column(
            modifier = Modifier
                .weight(1f)
                .padding(top = 10.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Text(
                text = task.title,
                style = MaterialTheme.typography.titleMedium,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
            )
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
                itemVerticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = taskNumber(task.id),
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.inkSubtle,
                )
                // Tapping a chip narrows the list to tasks that share it.
                if (task.workspaceName.isNotBlank()) {
                    val filter = ChipFilter.Workspace(task.workspaceId, task.workspaceName)
                    Pill(
                        text = task.workspaceName,
                        small = true,
                        icon = VIcons.Folder,
                        tone = if (query.has(filter)) ChipTone.Teal else ChipTone.Plain,
                        onClick = { onFilter(filter) },
                    )
                }
                if (task.statusName.isNotBlank()) {
                    val filter = ChipFilter.Status(task.statusName, task.statusColor)
                    Pill(
                        text = task.statusName,
                        small = true,
                        tone = if (query.has(filter)) ChipTone.Teal else ChipTone.Plain,
                        onClick = { onFilter(filter) },
                    )
                }
                task.tags.forEach { tag ->
                    val filter = ChipFilter.Tag(tag)
                    Pill(
                        text = tag,
                        small = true,
                        tone = if (query.has(filter)) ChipTone.Teal else ChipTone.Plain,
                        onClick = { onFilter(filter) },
                    )
                }
                task.recurrenceDays?.takeIf { it >= 1 }?.let { days ->
                    Pill(text = recurrenceLabel(days), small = true, icon = VIcons.Repeat)
                }
            }
        }
        task.dueDate?.let { due ->
            Pill(
                text = shortDue(due, task.dueTime, today, Locale.getDefault()),
                small = true,
                tone = when {
                    due < today -> ChipTone.Danger
                    due == today -> ChipTone.Today
                    else -> ChipTone.Plain
                },
                modifier = Modifier.padding(start = 8.dp, top = 11.dp),
            )
        }
    }
}
