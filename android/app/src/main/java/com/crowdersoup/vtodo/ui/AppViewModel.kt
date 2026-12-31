package com.crowdersoup.vtodo.ui

import android.app.Application
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.crowdersoup.vtodo.MainActivity
import com.crowdersoup.vtodo.VtodoApp
import com.crowdersoup.vtodo.data.ANTIGEN_RETURN
import com.crowdersoup.vtodo.data.AppLink
import com.crowdersoup.vtodo.data.AttachmentDto
import com.crowdersoup.vtodo.data.parseAppLink
import com.crowdersoup.vtodo.data.TaskWrite
import com.crowdersoup.vtodo.today.FieldRecord
import com.crowdersoup.vtodo.today.fieldsFor
import com.crowdersoup.vtodo.today.missingReason
import com.crowdersoup.vtodo.today.reasonsToSend
import com.crowdersoup.vtodo.today.AssigneeRecord
import com.crowdersoup.vtodo.today.ChipFilter
import com.crowdersoup.vtodo.today.Destination
import com.crowdersoup.vtodo.today.ListQuery
import com.crowdersoup.vtodo.today.OpenTask
import com.crowdersoup.vtodo.today.ProjectScope
import com.crowdersoup.vtodo.today.RECURRENCE_FROM_COMPLETION
import com.crowdersoup.vtodo.today.TaskLink
import com.crowdersoup.vtodo.today.StatusRecord
import com.crowdersoup.vtodo.today.TodayTask
import com.crowdersoup.vtodo.today.WorkspaceRecord
import com.crowdersoup.vtodo.today.destinationFor
import com.crowdersoup.vtodo.today.placeLabel
import com.crowdersoup.vtodo.today.normalizeRecurrenceFrom
import com.crowdersoup.vtodo.today.normalizeTags
import com.crowdersoup.vtodo.today.parseDueInput
import com.crowdersoup.vtodo.today.parseRecurrenceDays
import com.crowdersoup.vtodo.refreshOnPhone
import com.crowdersoup.vtodo.work.SyncScheduler
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.LocalDate
import java.time.LocalTime

/** My work (yours, by when, as on the website) or every open task, by status. */
enum class Section { MyWork, Open }

sealed interface Screen {
    data object List : Screen
    data object Task : Screen
    data object Edit : Screen
    data object NewTask : Screen
}

data class TaskDraft(
    val id: Long,
    val title: String,
    val notes: String,
    val dueDate: String,
    val dueTime: LocalTime?,
    val statusSlug: String,
    val tags: List<String>,
    val recurrenceDays: String = "",
    val recurrenceFrom: String = RECURRENCE_FROM_COMPLETION,
    val workspaceId: Long = 0,
    // Blank for the personal workspace.
    val workspaceName: String = "",
    // Null: the workspace's Inbox.
    val projectId: Long? = null,
    // Custom field values by name, as edited.
    val customFields: Map<String, String> = emptyMap(),
    // Reasons typed in this edit, for fields that ask why.
    val fieldReasons: Map<String, String> = emptyMap(),
    // The reasons the task has now.
    val currentReasons: Map<String, String> = emptyMap(),
    // Null: nobody. The name is for showing someone the phone has no list for.
    val assigneeId: Long? = null,
    val assigneeName: String = "",
    // Dependencies, shown on the task page. Changed on the website or over the API.
    val blockedBy: List<TaskLink> = emptyList(),
    val blocks: List<TaskLink> = emptyList(),
    val isBlocked: Boolean = false,
    // The task as the phone last saw it when this draft was opened. Saving
    // sends only what differs from it.
    val baseline: TaskWrite,
)

data class NewTaskDraft(
    val title: String = "",
    val notes: String = "",
    val dueDate: String = "",
    val dueTime: LocalTime? = null,
    val tags: List<String> = emptyList(),
    val recurrenceDays: String = "",
    val recurrenceFrom: String = RECURRENCE_FROM_COMPLETION,
    // Where it goes: the project you're looking at, or your personal Inbox.
    val destination: Destination = Destination(0),
    val customFields: Map<String, String> = emptyMap(),
    val fieldReasons: Map<String, String> = emptyMap(),
    // Null: nobody, which the website counts as yours since you made it.
    val assigneeId: Long? = null,
)

/** The open task's files, loaded from the server when the task opens. */
data class FilesUi(
    val loading: Boolean = false,
    val items: List<AttachmentDto> = emptyList(),
    val error: String? = null,
)

data class AppUiState(
    // False until the phone has read whether it's signed in (SessionStore.loaded).
    val loaded: Boolean = false,
    val signedIn: Boolean = false,
    val section: Section = Section.MyWork,
    val today: List<TodayTask> = emptyList(),
    val open: List<OpenTask> = emptyList(),
    val statuses: List<StatusRecord> = emptyList(),
    val screen: Screen = Screen.List,
    val draft: TaskDraft? = null,
    val newTask: NewTaskDraft = NewTaskDraft(),
    val refreshing: Boolean = false,
    val saving: Boolean = false,
    val message: String? = null,
    // Something that worked and is worth saying, like "Moved to Chores."
    val notice: String? = null,
    val busy: Set<Long> = emptySet(),
    // Why the server signed this phone out, for the sign-in screen.
    val signedOutReason: String? = null,
    val files: FilesUi = FilesUi(),
    // Every workspace with its projects: the header's picker and where tasks can go.
    val workspaces: List<WorkspaceRecord> = emptyList(),
    // Search text, chip filters and project for the list. Kept while a task is open,
    // so coming back lands on the same narrowed list.
    val query: ListQuery = ListQuery(),
    // Every workspace's custom fields.
    val fields: List<FieldRecord> = emptyList(),
) {
    /** A workspace's fields in order; 0 is the personal workspace. */
    fun fieldsIn(workspaceId: Long): List<FieldRecord> {
        val id = if (workspaceId > 0) workspaceId else workspaces.firstOrNull { it.personal }?.id ?: 0L
        return fieldsFor(fields, id)
    }

    /** Who a workspace's tasks can be assigned to; 0 is the personal workspace. */
    fun assigneesIn(workspaceId: Long): List<AssigneeRecord> {
        val workspace = if (workspaceId > 0) workspaces.firstOrNull { it.id == workspaceId } else workspaces.firstOrNull { it.personal }
        return workspace?.assignees.orEmpty()
    }
}

class AppViewModel(app: Application) : AndroidViewModel(app) {
    private val graph = (app as VtodoApp).graph
    private val section = MutableStateFlow(Section.MyWork)
    private val screen = MutableStateFlow<Screen>(Screen.List)
    private val draft = MutableStateFlow<TaskDraft?>(null)
    private val newTask = MutableStateFlow(NewTaskDraft())
    private val refreshing = MutableStateFlow(false)
    private val saving = MutableStateFlow(false)
    private val message = MutableStateFlow<String?>(null)
    private val notice = MutableStateFlow<String?>(null)
    private val busy = MutableStateFlow<Set<Long>>(emptySet())
    private val files = MutableStateFlow(FilesUi())
    private val query = MutableStateFlow(ListQuery())

    // Survives rotation with this ViewModel, and is gone after process death.
    private var launchIntentConsumed = false

    val state: StateFlow<AppUiState> = combine(
        combine(graph.sessionStore.session, graph.sessionStore.signedOutReason, graph.sessionStore.loaded) { session, reason, loaded ->
            Triple(session, reason, loaded)
        },
        graph.repository.observeLists(),
        combine(section, screen, draft, newTask) { section, screen, draft, newTask ->
            Chrome(section, screen, draft, newTask)
        },
        combine(refreshing, saving, message, busy, notice) { refreshing, saving, message, busy, notice ->
            Activity(refreshing, saving, message, busy, notice)
        },
        combine(files, query) { files, query -> files to query },
    ) { (session, signedOutReason, loaded), lists, chrome, activity, (files, query) ->
        AppUiState(
            loaded = loaded,
            signedIn = session != null,
            signedOutReason = signedOutReason,
            section = chrome.section,
            today = lists.today,
            open = lists.open,
            statuses = lists.statuses,
            screen = chrome.screen,
            draft = chrome.draft,
            newTask = chrome.newTask,
            refreshing = activity.refreshing,
            saving = activity.saving,
            message = activity.message,
            notice = activity.notice,
            busy = activity.busy,
            files = files,
            query = query,
            workspaces = lists.workspaces,
            fields = lists.fields,
        )
    }.stateIn(
        viewModelScope,
        SharingStarted.WhileSubscribed(5_000),
        // Not current(): that waits for the session prefs, on the main thread.
        AppUiState(loaded = graph.sessionStore.loaded.value, signedIn = graph.sessionStore.session.value != null),
    )

    /** Whether the first frame can be drawn (MainActivity holds it until then). */
    val loaded: StateFlow<Boolean> = graph.sessionStore.loaded

    init {
        onAppOpened()
        // The repository signs the phone out by itself when the server rejects
        // the token, so the open task can belong to the old session.
        viewModelScope.launch {
            graph.sessionStore.session.collect { session ->
                if (session == null) {
                    screen.value = Screen.List
                    draft.value = null
                    // Filters and the project belong to the old account.
                    query.value = ListQuery()
                }
            }
        }
    }

    /**
     * The app was opened: catch up with the server, and bring the widget and
     * reminders up to date. This used to run in VtodoApp.onCreate, so a widget
     * tap, a reminder or a background sync started a sync too.
     */
    private fun onAppOpened() {
        viewModelScope.launch(Dispatchers.Default) {
            if (graph.sessionStore.current() == null) return@launch
            SyncScheduler.onSignedIn(getApplication())
            refreshOnPhone(getApplication())
        }
    }

    fun signIn(baseUrl: String, token: String) {
        if (refreshing.value) return
        viewModelScope.launch {
            refreshing.value = true
            message.value = null
            try {
                finishSignIn(graph.repository.signIn(baseUrl, token))
            } finally {
                refreshing.value = false
            }
        }
    }

    /** Opens Antigen in the browser. It returns through [openFromIntent]. */
    fun signInWithAntigen(baseUrl: String) {
        if (refreshing.value) return
        viewModelScope.launch {
            refreshing.value = true
            message.value = null
            try {
                graph.repository.startSignIn(baseUrl)
                    .onSuccess(::openInBrowser)
                    .onFailure { message.value = it.message }
            } finally {
                refreshing.value = false
            }
        }
    }

    private fun openInBrowser(page: String) {
        try {
            getApplication<Application>().startActivity(
                Intent(Intent.ACTION_VIEW, Uri.parse(page)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
        } catch (_: ActivityNotFoundException) {
            message.value = "Signing in needs a browser on this phone."
        }
    }

    /** Back from Antigen. Somebody who is signed in already stays as they are. */
    private fun returnFromAntigen(returned: String) {
        viewModelScope.launch {
            if (refreshing.value || session() != null) return@launch
            refreshing.value = true
            message.value = null
            try {
                finishSignIn(graph.repository.finishSignIn(returned))
            } finally {
                refreshing.value = false
            }
        }
    }

    private suspend fun finishSignIn(result: Result<Unit>) {
        result.onSuccess {
            SyncScheduler.onSignedIn(getApplication())
            refreshOnPhone(getApplication())
        }.onFailure { error ->
            message.value = error.message
        }
    }

    fun refresh() {
        if (refreshing.value) return
        viewModelScope.launch {
            refreshing.value = true
            message.value = null
            graph.repository.sync()
                .onFailure { message.value = it.message }
            refreshOnPhone(getApplication())
            refreshing.value = false
        }
    }

    fun dismissNotice() {
        notice.value = null
    }

    fun showSection(next: Section) {
        section.value = next
    }

    fun search(text: String) {
        query.value = query.value.copy(text = text)
    }

    /** Tapping a chip on a task narrows the list to tasks that share it; tapping again undoes it. */
    fun toggleFilter(filter: ChipFilter) {
        query.value = query.value.toggle(filter)
    }

    /** From a task's detail page: show the list narrowed to that chip. */
    fun filterList(filter: ChipFilter) {
        if (!query.value.has(filter)) query.value = query.value.toggle(filter)
        showList()
    }

    /** Clears the search and filters; the project stays. */
    fun clearQuery() {
        query.value = query.value.cleared()
    }

    /** Look at one project, an Inbox, or everything ([ProjectScope.All]). */
    fun showScope(scope: ProjectScope) {
        query.value = query.value.copy(scope = scope)
    }

    /** "Mine" (false, the default) or "Everyone" (true). */
    fun showEveryone(everyone: Boolean) {
        query.value = query.value.copy(everyone = everyone)
    }

    /** From a task's detail page: the list, showing that project or Inbox. */
    fun openScope(scope: ProjectScope) {
        showScope(scope)
        showList()
    }

    fun showList() {
        screen.value = Screen.List
        draft.value = null
        message.value = null
        files.value = FilesUi()
    }

    fun startNewTask() {
        newTask.value = NewTaskDraft(destination = state.value.workspaces.destinationFor(query.value.scope))
        message.value = null
        screen.value = Screen.NewTask
    }

    fun startEditing() {
        if (draft.value == null) return
        message.value = null
        screen.value = Screen.Edit
    }

    fun backFromEditor() {
        if (screen.value == Screen.NewTask || draft.value == null) {
            showList()
            return
        }
        showTask(draft.value?.id ?: return)
    }

    fun updateNewTask(
        title: String? = null,
        notes: String? = null,
        dueDate: String? = null,
        dueTime: LocalTime? = null,
        clearDueTime: Boolean = false,
        tags: List<String>? = null,
        recurrenceDays: String? = null,
        recurrenceFrom: String? = null,
        destination: Destination? = null,
    ) {
        val current = newTask.value
        val nextDate = dueDate ?: current.dueDate
        newTask.value = current.copy(
            title = title ?: current.title,
            notes = notes ?: current.notes,
            dueDate = nextDate,
            dueTime = nextDueTime(nextDate, current.dueTime, dueTime, clearDueTime),
            tags = tags?.let(::normalizeTags) ?: current.tags,
            recurrenceDays = recurrenceDays ?: current.recurrenceDays,
            recurrenceFrom = recurrenceFrom?.let(::normalizeRecurrenceFrom) ?: current.recurrenceFrom,
            destination = destination ?: current.destination,
        )
    }

    /** Notifications were just allowed: show any reminder that came due while they weren't. */
    fun remindersAllowed() {
        viewModelScope.launch { refreshOnPhone(getApplication()) }
    }

    fun shouldApplyLaunchIntent(restoredInstance: Boolean): Boolean =
        !launchIntentConsumed || !restoredInstance

    fun openFromIntent(intent: Intent?) {
        launchIntentConsumed = true
        if (intent?.action == Intent.ACTION_VIEW) {
            openLink(intent)
            return
        }
        if (intent?.action != MainActivity.ACTION_OPEN) return
        if (!intent.hasExtra(MainActivity.EXTRA_TASK_ID)) {
            showList()
            return
        }
        val id = intent.getLongExtra(MainActivity.EXTRA_TASK_ID, -1L)
        intent.removeExtra(MainActivity.EXTRA_TASK_ID)
        if (id > 0) showTask(id)
    }

    /** A https link to the website (App Links), from a browser, vJournal or a chat, or the way back from Antigen. */
    private fun openLink(intent: Intent) {
        val link = intent.dataString
        // Process death delivers the same intent again. Drop the link so it
        // doesn't reopen the task over whatever the person had open.
        intent.data = null
        if (link != null && link.startsWith(ANTIGEN_RETURN)) {
            returnFromAntigen(link)
            return
        }
        viewModelScope.launch {
            when (val target = parseAppLink(link, session()?.baseUrl)) {
                is AppLink.Task -> showTask(target.id)
                AppLink.Home -> showList()
            }
        }
    }

    /**
     * The session, read off the main thread. A link or a notification can open
     * the app before the session prefs are open (SessionStore), and the main
     * thread mustn't wait for them.
     */
    private suspend fun session() = withContext(Dispatchers.Default) { graph.sessionStore.current() }

    fun showTask(id: Long) {
        viewModelScope.launch {
            val session = session() ?: return@launch
            val task = graph.repository.findTask(id)
            // A sign-out can land while the lookup is suspended. Writing the
            // task back would reopen the previous account on the next sign-in.
            if (graph.sessionStore.current() != session) return@launch
            if (task == null) {
                message.value = "That task isn't on this phone yet. Refresh and try again."
                return@launch
            }
            draft.value = task.toDraft()
            message.value = null
            screen.value = Screen.Task
            loadFiles(id)
        }
    }

    private fun loadFiles(taskId: Long) {
        files.value = FilesUi(loading = true)
        viewModelScope.launch {
            val result = graph.repository.attachments(taskId)
            if (draft.value?.id != taskId) return@launch // another task opened meanwhile
            files.value = result.fold(
                onSuccess = { FilesUi(items = it) },
                onFailure = { FilesUi(error = "Files couldn't load. ${it.message.orEmpty()}".trim()) },
            )
        }
    }

    /** Gets a short-lived link to the file and hands it to [open] (the browser). */
    fun openFile(attachmentId: Long, open: (String) -> Unit) {
        val taskId = draft.value?.id ?: return
        viewModelScope.launch {
            graph.repository.attachmentLink(taskId, attachmentId).fold(
                onSuccess = open,
                onFailure = { message.value = it.message ?: "That file couldn't be opened." },
            )
        }
    }

    fun updateDraft(
        title: String? = null,
        notes: String? = null,
        dueDate: String? = null,
        dueTime: LocalTime? = null,
        clearDueTime: Boolean = false,
        tags: List<String>? = null,
        recurrenceDays: String? = null,
        recurrenceFrom: String? = null,
    ) {
        val current = draft.value ?: return
        val nextDate = dueDate ?: current.dueDate
        draft.value = current.copy(
            title = title ?: current.title,
            notes = notes ?: current.notes,
            dueDate = nextDate,
            dueTime = nextDueTime(nextDate, current.dueTime, dueTime, clearDueTime),
            tags = tags?.let(::normalizeTags) ?: current.tags,
            recurrenceDays = recurrenceDays ?: current.recurrenceDays,
            recurrenceFrom = recurrenceFrom?.let(::normalizeRecurrenceFrom) ?: current.recurrenceFrom,
        )
    }

    /** Sets a custom field in the task being written (blank clears it). */
    fun setField(name: String, value: String) {
        if (screen.value == Screen.NewTask) {
            newTask.value = newTask.value.let { it.copy(customFields = it.customFields + (name to value)) }
        } else {
            draft.value = draft.value?.let { it.copy(customFields = it.customFields + (name to value)) }
        }
    }

    /** Assigns the task being written to someone, or to nobody (null). */
    fun setAssignee(id: Long?) {
        if (screen.value == Screen.NewTask) {
            newTask.value = newTask.value.copy(assigneeId = id)
        } else {
            draft.value = draft.value?.let { current ->
                val name = state.value.assigneesIn(current.workspaceId).firstOrNull { it.id == id }?.name.orEmpty()
                current.copy(assigneeId = id, assigneeName = name)
            }
        }
    }

    /** Why, for a field that asks (Waiting on). Clearing the field, it's the answer. */
    fun setFieldReason(name: String, text: String) {
        if (screen.value == Screen.NewTask) {
            newTask.value = newTask.value.let { it.copy(fieldReasons = it.fieldReasons + (name to text)) }
        } else {
            draft.value = draft.value?.let { it.copy(fieldReasons = it.fieldReasons + (name to text)) }
        }
    }

    /** Says which field still needs a reason, or null when saving can go ahead. */
    private fun reasonProblem(workspaceId: Long, before: Map<String, String>, after: Map<String, String>, reasons: Map<String, String>): String? {
        val field = missingReason(state.value.fieldsIn(workspaceId), before, after, reasons) ?: return null
        return "Say why you set ${field.name}: what's needed from ${after[field.name].orEmpty().trim()}?"
    }

    fun saveNewTask() {
        if (saving.value) return
        val draft = newTask.value
        reasonProblem(draft.destination.workspaceId, emptyMap(), draft.customFields, draft.fieldReasons)?.let {
            message.value = it
            return
        }
        val schedule = scheduleFrom(draft.dueDate, draft.dueTime, draft.recurrenceDays, draft.recurrenceFrom) ?: return
        viewModelScope.launch {
            saving.value = true
            message.value = null
            val result = graph.repository.createTask(
                draft.toWrite(
                    schedule,
                    state.value.fieldsIn(draft.destination.workspaceId),
                    state.value.assigneesIn(draft.destination.workspaceId),
                ),
            )
            result.onSuccess {
                refreshOnPhone(getApplication())
                // Your personal Inbox goes without saying; anywhere else is worth a word.
                val personal = state.value.workspaces.firstOrNull { it.personal }?.id
                if (draft.destination.projectId != null || draft.destination.workspaceId != personal) {
                    notice.value = "Added to ${placeName(draft.destination)}."
                }
                // My work has a place for any date (or none): Later.
                section.value = Section.MyWork
                screen.value = Screen.List
            }.onFailure { message.value = it.message }
            saving.value = false
        }
    }

    fun saveTask() {
        if (saving.value) return
        val current = draft.value ?: return
        val session = graph.sessionStore.current() ?: return
        reasonProblem(current.workspaceId, current.baseline.customFields, current.customFields, current.fieldReasons)?.let {
            message.value = it
            return
        }
        val schedule = scheduleFrom(current.dueDate, current.dueTime, current.recurrenceDays, current.recurrenceFrom) ?: return
        viewModelScope.launch {
            saving.value = true
            message.value = null
            val result = graph.repository.saveTask(
                current.id,
                current.toWrite(schedule, state.value.fieldsIn(current.workspaceId)),
                current.baseline,
            )
            if (graph.sessionStore.current() != session) {
                result.onFailure { message.value = it.message }
                saving.value = false
                return@launch
            }
            result.onSuccess {
                refreshOnPhone(getApplication())
                val fresh = graph.repository.findTask(current.id)
                if (graph.sessionStore.current() != session) return@onSuccess
                if (fresh == null) {
                    showList()
                } else {
                    draft.value = fresh.toDraft()
                    screen.value = Screen.Task
                }
            }.onFailure { message.value = it.message }
            saving.value = false
        }
    }

    fun deleteTask() {
        if (saving.value) return
        val current = draft.value ?: return
        viewModelScope.launch {
            saving.value = true
            message.value = null
            val result = graph.repository.deleteTask(current.id)
            result.onSuccess {
                refreshOnPhone(getApplication())
                showList()
            }.onFailure { message.value = it.message }
            saving.value = false
        }
    }

    fun moveTask(statusSlug: String) {
        val current = draft.value ?: return
        if (current.statusSlug == statusSlug || current.id in busy.value) return
        viewModelScope.launch {
            busy.value = busy.value + current.id
            message.value = null
            val result = graph.repository.move(current.id, statusSlug)
            refreshOnPhone(getApplication())
            result.onSuccess {
                draft.value = draft.value?.copy(statusSlug = statusSlug)
            }.onFailure { message.value = it.message ?: "Couldn't move that task." }
            busy.value = busy.value - current.id
        }
    }

    /** Files the open task into a project or an Inbox, here or in another workspace. */
    fun moveToProject(target: Destination) {
        val current = draft.value ?: return
        if (current.id in busy.value) return
        if (target.workspaceId == current.workspaceId && target.projectId == current.projectId) return
        viewModelScope.launch {
            busy.value = busy.value + current.id
            message.value = null
            val result = graph.repository.moveToProject(current.id, target)
            refreshOnPhone(getApplication())
            result.onSuccess {
                notice.value = "Moved to ${placeName(target)}."
                val fresh = graph.repository.findTask(current.id)
                if (fresh == null) {
                    // Not on this phone any more (a shared workspace keeps only your tasks).
                    showList()
                } else {
                    draft.value = fresh.toDraft()
                }
            }.onFailure { message.value = it.message ?: "Couldn't move that task." }
            busy.value = busy.value - current.id
        }
    }

    private fun placeName(destination: Destination): String =
        state.value.workspaces.placeLabel(destination.workspaceId, destination.projectId, "Inbox")

    fun complete(taskId: Long) {
        if (taskId in busy.value) return
        viewModelScope.launch {
            busy.value = busy.value + taskId
            val result = graph.repository.complete(taskId)
            refreshOnPhone(getApplication())
            result.onFailure { message.value = it.message ?: "Couldn't complete that task." }
            busy.value = busy.value - taskId
        }
    }

    private fun scheduleFrom(
        dueText: String,
        dueTime: LocalTime?,
        recurrenceText: String,
        recurrenceFrom: String,
    ): Schedule? {
        val due = parseDueInput(dueText).getOrElse {
            message.value = it.message
            return null
        }
        val days = parseRecurrenceDays(recurrenceText).getOrElse {
            message.value = it.message
            return null
        }
        return Schedule(
            dueDate = due,
            dueTime = if (due == null) null else dueTime,
            recurrenceDays = days,
            recurrenceFrom = normalizeRecurrenceFrom(recurrenceFrom),
        )
    }

    fun signOut() {
        viewModelScope.launch {
            SyncScheduler.cancel(getApplication())
            graph.repository.signOut()
            message.value = null
            draft.value = null
            screen.value = Screen.List
            refreshOnPhone(getApplication())
        }
    }

    private data class Chrome(
        val section: Section,
        val screen: Screen,
        val draft: TaskDraft?,
        val newTask: NewTaskDraft,
    )

    private data class Activity(
        val refreshing: Boolean,
        val saving: Boolean,
        val message: String?,
        val busy: Set<Long>,
        val notice: String?,
    )
}

private fun OpenTask.toDraft() = TaskDraft(
    id = id,
    title = title,
    notes = notes,
    dueDate = dueDate?.toString().orEmpty(),
    dueTime = dueTime,
    statusSlug = statusSlug,
    tags = tags,
    recurrenceDays = recurrenceDays?.toString().orEmpty(),
    recurrenceFrom = normalizeRecurrenceFrom(recurrenceFrom),
    workspaceId = workspaceId,
    workspaceName = workspaceName,
    projectId = projectId,
    customFields = customFields,
    currentReasons = fieldReasons,
    assigneeId = assigneeId,
    assigneeName = assigneeName,
    blockedBy = blockedBy,
    blocks = blocks,
    isBlocked = isBlocked,
    baseline = TaskWrite(
        title = title,
        notes = notes,
        dueDate = dueDate,
        dueTime = dueTime,
        tags = tags,
        recurrenceDays = recurrenceDays,
        recurrenceFrom = normalizeRecurrenceFrom(recurrenceFrom),
        customFields = customFields,
        assigneeId = assigneeId,
    ),
)

private data class Schedule(
    val dueDate: LocalDate?,
    val dueTime: LocalTime?,
    val recurrenceDays: Int?,
    val recurrenceFrom: String,
)

private fun nextDueTime(
    nextDate: String,
    current: LocalTime?,
    dueTime: LocalTime?,
    clearDueTime: Boolean,
): LocalTime? {
    return when {
        nextDate.isBlank() || clearDueTime -> null
        dueTime != null -> dueTime
        else -> current
    }
}

private fun NewTaskDraft.toWrite(schedule: Schedule, fields: List<FieldRecord>, assignees: List<AssigneeRecord>) = TaskWrite(
    title = title,
    notes = notes,
    dueDate = schedule.dueDate,
    dueTime = schedule.dueTime,
    tags = tags,
    recurrenceDays = schedule.recurrenceDays,
    recurrenceFrom = schedule.recurrenceFrom,
    destination = destination,
    // Only this workspace's fields: the project picker may have moved it.
    customFields = customFields.filterKeys { name -> fields.any { it.name == name } },
    fieldReasons = reasonsToSend(fields, emptyMap(), customFields, fieldReasons),
    // Only someone who can be assigned there: the project picker may have moved it.
    assigneeId = assigneeId?.takeIf { id -> assignees.any { it.id == id } },
)

private fun TaskDraft.toWrite(schedule: Schedule, fields: List<FieldRecord>) = TaskWrite(
    title = title,
    notes = notes,
    dueDate = schedule.dueDate,
    dueTime = schedule.dueTime,
    tags = tags,
    recurrenceDays = schedule.recurrenceDays,
    recurrenceFrom = schedule.recurrenceFrom,
    customFields = customFields,
    fieldReasons = reasonsToSend(fields, baseline.customFields, customFields, fieldReasons, currentReasons),
    assigneeId = assigneeId,
)
