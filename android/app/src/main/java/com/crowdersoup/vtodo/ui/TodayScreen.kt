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
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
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
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.crowdersoup.vtodo.R
import com.crowdersoup.vtodo.today.FieldValue
import com.crowdersoup.vtodo.today.shortDate
import com.crowdersoup.vtodo.today.ChipFilter
import com.crowdersoup.vtodo.today.ListQuery
import com.crowdersoup.vtodo.today.ProjectScope
import com.crowdersoup.vtodo.today.projectById
import com.crowdersoup.vtodo.today.workspaceOf
import com.crowdersoup.vtodo.today.matching
import com.crowdersoup.vtodo.today.MyWorkGroup
import com.crowdersoup.vtodo.today.OpenTask
import com.crowdersoup.vtodo.today.myWorkGroups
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
    val projectId: Long?,
    val projectName: String,
    val projectColor: String,
    val isMine: Boolean,
    val assigneeName: String,
    val fields: List<FieldValue> = emptyList(),
    // Waiting on a task that isn't done.
    val isBlocked: Boolean = false,
)

private data class RowGroup(
    val key: String,
    val label: String,
    val dot: Color?,
    val tasks: List<RowTask>,
    // My work groups fold away when tapped; Later starts closed.
    val collapsible: Boolean = false,
)

@Composable
fun TaskListScreen(state: AppUiState, viewModel: AppViewModel) {
    val today = LocalDate.now()
    val query = state.query
    val openShown = remember(state.open, query) { state.open.matching(query) }
    // A project archived or deleted on the website, or a workspace you left:
    // go back to everything instead of an empty list under a stale name.
    LaunchedEffect(query.scope, state.workspaces) {
        if (state.workspaces.isNotEmpty() && query.scope != ProjectScope.All &&
            state.workspaces.workspaceOf(query.scope) == null
        ) {
            viewModel.showScope(ProjectScope.All)
        }
    }
    // Back clears the search, then goes back to all tasks, then to just
    // yours, before it leaves the app.
    BackHandler(enabled = query.isActive || query.scope != ProjectScope.All || query.everyone) {
        when {
            query.isActive -> viewModel.clearQuery()
            query.scope != ProjectScope.All -> viewModel.showScope(ProjectScope.All)
            else -> viewModel.showEveryone(false)
        }
    }

    val labels = mapOf(
        MyWorkGroup.Overdue to stringResource(R.string.overdue),
        MyWorkGroup.Today to stringResource(R.string.today),
        MyWorkGroup.Doing to stringResource(R.string.in_progress),
        MyWorkGroup.Upcoming to stringResource(R.string.next_7_days),
        MyWorkGroup.Later to stringResource(R.string.later),
    )
    val colors = Vtodo.colors
    val dots = mapOf(
        MyWorkGroup.Overdue to MaterialTheme.colorScheme.error,
        MyWorkGroup.Today to colors.marigold,
        MyWorkGroup.Doing to colors.copper,
        MyWorkGroup.Upcoming to MaterialTheme.colorScheme.primary,
        MyWorkGroup.Later to colors.inkSubtle,
    )
    fun OpenTask.toRow() = RowTask(
        id, title, dueDate, dueTime, statusName, statusColor,
        tags, recurrenceDays, workspaceId, workspaceName,
        projectId, projectName, projectColor, isMine, assigneeName, fields, isBlocked,
    )
    val groups = remember(state.section, openShown, today, labels, dots) {
        when (state.section) {
            // My work: the website's groups, from the open tasks you're looking at.
            Section.MyWork -> myWorkGroups(openShown, today).map { (group, tasks) ->
                RowGroup(
                    key = group.name.lowercase(),
                    label = labels.getValue(group),
                    dot = dots.getValue(group),
                    tasks = tasks.map { it.toRow() },
                    collapsible = true,
                )
            }
            Section.Open -> openShown
                .map { it.toRow() }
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
    // Every My work group folds away: Later starts closed, as on the website.
    var collapsed by rememberSaveable(
        stateSaver = listSaver<Set<String>, String>(save = { it.toList() }, restore = { it.toSet() }),
    ) {
        mutableStateOf(setOf(MyWorkGroup.Later.name.lowercase()))
    }
    var picking by rememberSaveable { mutableStateOf(false) }
    // Browse opens the same sheet as the title, but what you pick from it is
    // that list (all its open tasks), as on the website. Only a pick switches.
    var browsing by rememberSaveable { mutableStateOf(false) }
    val searchFocus = remember { FocusRequester() }
    var focusSearch by remember { mutableStateOf(false) }
    val listState = rememberLazyListState()
    LaunchedEffect(focusSearch) {
        if (focusSearch) {
            // The box is near the top of the list: bring it back into view first.
            listState.animateScrollToItem(0)
            runCatching { searchFocus.requestFocus() }
            focusSearch = false
        }
    }

    Box(modifier = Modifier.fillMaxSize()) {
        LazyColumn(
            state = listState,
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 120.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            item(key = "head") {
                ListHeader(
                    state,
                    viewModel,
                    today,
                    picking = picking,
                    onPicking = {
                        picking = it
                        if (!it) browsing = false
                    },
                    onPicked = { if (browsing) viewModel.showSection(Section.Open) },
                    onSearch = { focusSearch = true },
                )
            }
            item(key = "search") {
                SearchField(text = query.text, onChange = viewModel::search, modifier = Modifier.focusRequester(searchFocus))
            }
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
                        stringResource(if (state.section == Section.MyWork) R.string.nothing_on_your_plate else R.string.nothing_open),
                        query,
                        viewModel,
                    )
                }
            }
            groups.forEach { group ->
                item(key = group.key) {
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        val open = !group.collapsible || group.key !in collapsed
                        SectionLabel(
                            group.label,
                            dot = group.dot,
                            count = group.tasks.size,
                            expanded = if (group.collapsible) open else null,
                            modifier = if (group.collapsible) {
                                Modifier.clip(RoundedCornerShape(10.dp)).clickable {
                                    collapsed = if (open) collapsed + group.key else collapsed - group.key
                                }
                            } else {
                                Modifier
                            },
                        )
                        if (open) RowCard {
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
                                    onScope = viewModel::showScope,
                                )
                            }
                        }
                    }
                }
            }
        }

        // The vSuite phone bar, balanced: My work · + · Browse. Search is a
        // round button at the top, beside refresh, next to the box it focuses.
        PillBar(
            left = listOf(
                PillItem(stringResource(R.string.my_work), VIcons.Sun, state.section == Section.MyWork) {
                    viewModel.showSection(Section.MyWork)
                },
            ),
            right = listOf(
                PillItem(stringResource(R.string.browse), VIcons.Grid, state.section == Section.Open) {
                    browsing = true
                    picking = true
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
private fun ListHeader(
    state: AppUiState,
    viewModel: AppViewModel,
    today: LocalDate,
    picking: Boolean,
    onPicking: (Boolean) -> Unit,
    onPicked: () -> Unit,
    onSearch: () -> Unit,
) {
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
            RoundButton(icon = VIcons.Search, description = stringResource(R.string.search), onClick = onSearch)
            Spacer(Modifier.width(10.dp))
            if (state.refreshing) {
                Box(Modifier.size(44.dp), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator(modifier = Modifier.size(20.dp), strokeWidth = 2.dp)
                }
            } else {
                RoundButton(icon = VIcons.Refresh, description = stringResource(R.string.refresh), onClick = viewModel::refresh)
            }
        }
        ScopeTitle(state, viewModel, today, picking, onPicking, onPicked)
    }
}

/**
 * The part of the list you're looking at, as the page title: "All tasks",
 * "Inbox" or a project. Tapping it picks another.
 */
@Composable
private fun ScopeTitle(
    state: AppUiState,
    viewModel: AppViewModel,
    today: LocalDate,
    picking: Boolean,
    onPicking: (Boolean) -> Unit,
    onPicked: () -> Unit,
) {
    val scope = state.query.scope
    val workspace = state.workspaces.workspaceOf(scope)
    val project = (scope as? ProjectScope.Project)?.let { state.workspaces.projectById(it.id) }
    val section = stringResource(if (state.section == Section.MyWork) R.string.my_work else R.string.open_title)
    val date = today.format(DateTimeFormatter.ofPattern("EEEE, MMM d", Locale.getDefault()))
    Column(modifier = Modifier.padding(horizontal = 4.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(
            modifier = Modifier
                .clip(RoundedCornerShape(12.dp))
                .clickable(onClickLabel = stringResource(R.string.choose_project)) { onPicking(true) },
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (project != null) ProjectDot(project.color, size = 14.dp)
            Text(
                text = scopeTitle(scope, state.workspaces),
                style = MaterialTheme.typography.headlineLarge,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f, fill = false),
            )
            Icon(
                VIcons.ChevronDown,
                contentDescription = null,
                modifier = Modifier.size(22.dp),
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Text(
            text = listOfNotNull(workspace?.name, section, date).joinToString(" · "),
            style = MaterialTheme.typography.titleSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        WhoseToggle(everyone = state.query.everyone, onChange = viewModel::showEveryone)
    }
    if (picking) {
        ProjectScopeSheet(
            current = scope,
            workspaces = state.workspaces,
            tasks = if (state.query.everyone) state.open else state.open.filter { it.isMine },
            onPick = {
                onPicked()
                onPicking(false)
                viewModel.showScope(it)
            },
            onDismiss = { onPicking(false) },
        )
    }
}

/** "Mine" (yours, the default) or "Everyone" (every open task you can see). */
@Composable
private fun WhoseToggle(everyone: Boolean, onChange: (Boolean) -> Unit) {
    Row(
        modifier = Modifier.padding(top = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Pill(
            text = stringResource(R.string.mine),
            icon = VIcons.User,
            tone = if (everyone) ChipTone.Plain else ChipTone.Teal,
            onClick = { onChange(false) },
        )
        Pill(
            text = stringResource(R.string.everyone),
            icon = VIcons.Layers,
            tone = if (everyone) ChipTone.Teal else ChipTone.Plain,
            onClick = { onChange(true) },
        )
    }
}

@Composable
private fun SearchField(text: String, onChange: (String) -> Unit, modifier: Modifier = Modifier) {
    val focus = LocalFocusManager.current
    val colors = Vtodo.colors
    OutlinedTextField(
        value = text,
        onValueChange = onChange,
        modifier = modifier.fillMaxWidth(),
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
    is ChipFilter.Field -> filter.label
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
    val day = if (due == today) "Today" else shortDate(due, today, locale)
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
    onScope: (ProjectScope) -> Unit,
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
                if (task.isBlocked) {
                    Pill(text = stringResource(R.string.blocked), small = true, tone = ChipTone.Danger, icon = VIcons.Blocked)
                }
                // Where it is: its project, or a shared workspace's Inbox
                // (your own Inbox goes without saying). Tapping it shows that
                // part of the list; there's no chip for the part you're in.
                val place = task.projectId?.let { ProjectScope.Project(it) }
                    ?: ProjectScope.Inbox(task.workspaceId).takeIf { task.workspaceName.isNotBlank() }
                if (place != null && place != query.scope) {
                    val name = task.projectName.ifBlank { stringResource(R.string.inbox) }
                    ProjectPill(
                        label = if (task.workspaceName.isBlank()) name else "${task.workspaceName} · $name",
                        color = task.projectColor.takeIf { task.projectId != null },
                        onClick = { onScope(place) },
                    )
                }
                // Someone else's, seen under "Everyone": say whose.
                if (!task.isMine) {
                    Pill(
                        text = task.assigneeName.ifBlank { stringResource(R.string.unassigned) },
                        small = true,
                        icon = VIcons.User,
                    )
                }
                // Tapping a chip narrows the list to tasks that share it.
                if (task.statusName.isNotBlank()) {
                    val filter = ChipFilter.Status(task.statusName, task.statusColor)
                    Pill(
                        text = task.statusName,
                        small = true,
                        tone = if (query.has(filter)) ChipTone.Teal else ChipTone.Plain,
                        onClick = { onFilter(filter) },
                    )
                }
                // Custom fields (Priority, Waiting on): tap one to see the tasks that share it.
                task.fields.forEach { value ->
                    val filter = ChipFilter.Field(value.name, value.value, value.kind)
                    FieldChip(value = value, active = query.has(filter), onClick = { onFilter(filter) })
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
