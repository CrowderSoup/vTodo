package com.crowdersoup.vtodo.data

import androidx.room.withTransaction
import com.crowdersoup.vtodo.today.Destination
import com.crowdersoup.vtodo.today.FieldRecord
import com.crowdersoup.vtodo.today.OpenTask
import com.crowdersoup.vtodo.today.OpenTasks
import com.crowdersoup.vtodo.today.StatusRecord
import com.crowdersoup.vtodo.today.TodayTask
import com.crowdersoup.vtodo.today.TodayTasks
import com.crowdersoup.vtodo.today.WorkspaceRecord
import com.crowdersoup.vtodo.today.formatDueTime
import com.crowdersoup.vtodo.today.normalizeRecurrenceFrom
import com.crowdersoup.vtodo.today.normalizeTags
import java.time.LocalDate
import java.time.LocalTime
import kotlinx.coroutines.withContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.time.Instant
import kotlin.coroutines.cancellation.CancellationException

data class TaskWrite(
    val title: String,
    val notes: String,
    val dueDate: LocalDate?,
    val dueTime: LocalTime?,
    val tags: List<String>,
    val recurrenceDays: Int?,
    val recurrenceFrom: String,
    // Where a new task goes. Ignored for edits: refiling is moveToProject.
    val destination: Destination? = null,
    // Custom field values by name; blank clears one.
    val customFields: Map<String, String> = emptyMap(),
    // Why, for the fields that ask (Waiting on).
    val fieldReasons: Map<String, String> = emptyMap(),
    // Null: nobody.
    val assigneeId: Long? = null,
)

data class TaskLists(
    val today: List<TodayTask> = emptyList(),
    val open: List<OpenTask> = emptyList(),
    val statuses: List<StatusRecord> = emptyList(),
    // Every workspace with its projects, for the project picker.
    val workspaces: List<WorkspaceRecord> = emptyList(),
    // Every workspace's custom fields, for showing and editing tasks.
    val fields: List<FieldRecord> = emptyList(),
)

class VtodoRepository(
    private val database: VtodoDatabase,
    private val api: VtodoApi,
    private val sessionStore: SessionStore,
    // Shown on the website under Settings → API → Signed-in devices.
    private val deviceName: String = "",
    // Queues a background sync for when the phone is back online.
    private val requestSync: () -> Unit = {},
) {
    private val mutex = Mutex()

    fun observeLists(): Flow<TaskLists> {
        val places = combine(
            database.workspaceDao().observe(),
            database.projectDao().observe(),
            database.assigneeDao().observe(),
        ) { workspaces, projects, assignees -> Triple(workspaces, projects, assignees) }
        return combine(
            database.taskDao().observe(),
            database.statusDao().observe(),
            places,
            database.fieldDao().observe(),
        ) { tasks, statuses, (workspaces, projects, assignees), fields ->
            val projectsById = projects.associateBy { it.id }
            val fieldRecords = fields.map { it.toRecord() }
            val fieldsByWorkspace = fieldRecords.groupBy { it.workspaceId }
            val records = tasks.map { it.toRecord(projectsById, fieldsByWorkspace) }
            val statusRecords = statuses.map { it.toRecord() }
            TaskLists(
                today = TodayTasks.select(records, statusRecords, LocalDate.now()),
                open = OpenTasks.select(records, statusRecords),
                statuses = statusRecords.sortedBy { it.sortOrder },
                workspaces = workspaceRecords(workspaces, projects, assignees),
                fields = fieldRecords,
            )
        }
    }

    fun observeToday(): Flow<List<TodayTask>> {
        return combine(database.taskDao().observe(), database.statusDao().observe()) { tasks, statuses ->
            TodayTasks.select(
                tasks.map { it.toRecord() },
                statuses.map { it.toRecord() },
                LocalDate.now(),
            )
        }
    }

    suspend fun todaySnapshot(today: LocalDate = LocalDate.now()): List<TodayTask> {
        val statuses = database.statusDao().all().map { it.toRecord() }
        val projects = database.projectDao().all().associateBy { it.id }
        // The widget shows only your tasks, like the app's default.
        val mine = database.taskDao().all().filter { it.isMine }.map { it.toRecord(projects) }
        return TodayTasks.select(mine, statuses, today)
    }

    /** Every open task on the phone, for scheduling reminders. */
    suspend fun openSnapshot(): List<OpenTask> {
        val statuses = database.statusDao().all().map { it.toRecord() }
        val projects = database.projectDao().all().associateBy { it.id }
        return OpenTasks.select(database.taskDao().all().map { it.toRecord(projects) }, statuses)
    }

    suspend fun findTask(id: Long): OpenTask? {
        val entity = database.taskDao().get(id) ?: return null
        if (entity.isArchived) return null
        val projects = database.projectDao().all().associateBy { it.id }
        val fields = database.fieldDao().all().map { it.toRecord() }.groupBy { it.workspaceId }
        return OpenTasks.from(entity.toRecord(projects, fields), database.statusDao().all().map { it.toRecord() })
    }

    suspend fun signIn(baseUrl: String, token: String): Result<Unit> {
        val normalized = try {
            normalizeBaseUrl(baseUrl)
        } catch (e: IllegalArgumentException) {
            return Result.failure(e)
        }
        val trimmed = token.trim()
        if (trimmed.isEmpty()) {
            return Result.failure(IllegalArgumentException("API token is required."))
        }
        val session = Session(normalized, trimmed)
        return try {
            api.fetchStatuses(session)
            sessionStore.save(session)
            sync()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    /** Starts signing in with Antigen. Gives the page to open in the browser. */
    suspend fun startSignIn(baseUrl: String): Result<String> = try {
        val (pending, page) = api.startSignIn(normalizeBaseUrl(baseUrl))
        withContext(Dispatchers.Default) { sessionStore.savePending(pending) }
        Result.success(page)
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        Result.failure(e)
    }

    /** Antigen sent the browser back to the app, at the address [returned]. */
    suspend fun finishSignIn(returned: String): Result<Unit> {
        var issued: Session? = null
        return try {
            val pending = withContext(Dispatchers.Default) { sessionStore.takePending() }
                ?: throw VtodoApiException(null, "That sign-in is out of date. Try again.")
            val token = api.finishSignIn(pending, codeFrom(returned, pending), deviceName)
            val session = Session(pending.baseUrl, token)
            issued = session
            api.fetchStatuses(session)
            sessionStore.save(session)
            issued = null
            sync()
        } catch (e: CancellationException) {
            issued?.let { discardUnusedToken(it) }
            throw e
        } catch (e: Exception) {
            issued?.let { discardUnusedToken(it) }
            Result.failure(e)
        }
    }

    suspend fun sync(): Result<Unit> = attempt {
        withSession { pull(it) }
    }

    /**
     * Creates a task where [TaskWrite.destination] says (your personal Inbox
     * by default).
     */
    suspend fun createTask(input: TaskWrite): Result<Unit> {
        val body = input.toBody()
            ?: return Result.failure(IllegalArgumentException("A title is required."))
        val workspace = input.destination?.workspaceId?.let(::workspaceHeader)
        return attempt {
            withSession { session ->
                api.createTask(session, body.copy(project = input.destination?.projectId), workspace)
                refreshAfterWrite(session)
            }
        }
    }

    /**
     * Saves an edit. [baseline] is the task as it was when editing started;
     * only fields that differ from it are sent, so a stale copy on the phone
     * does not overwrite changes made elsewhere in the meantime.
     */
    suspend fun saveTask(taskId: Long, input: TaskWrite, baseline: TaskWrite): Result<Unit> {
        val body = input.toBody()
            ?: return Result.failure(IllegalArgumentException("A title is required."))
        val changes = taskPayload(body, baseline.toBody())
        return attempt {
            withSession { session ->
                if (changes.isNotEmpty()) api.patchTask(session, taskId, changes, workspaceOf(taskId))
                refreshAfterWrite(session)
            }
        }
    }

    suspend fun deleteTask(taskId: Long): Result<Unit> = attempt {
        withSession { session ->
            api.deleteTask(session, taskId, workspaceOf(taskId))
            refreshAfterWrite(session)
        }
    }

    suspend fun complete(taskId: Long): Result<Unit> {
        val workspaceId = database.taskDao().get(taskId)?.workspaceId ?: 0
        val done = database.statusDao().all()
            .filter { it.isDone && it.workspaceId == workspaceId }
            .minByOrNull { it.sortOrder }
            ?: return Result.failure(IllegalStateException("Add a completed status on the website first."))
        return move(taskId, done.slug)
    }

    suspend fun move(taskId: Long, statusSlug: String): Result<Unit> {
        var previous: TaskEntity? = null
        val result = attempt {
            withSession { session ->
                previous = database.taskDao().get(taskId)
                val existing = previous
                val workspaceId = existing?.workspaceId ?: 0
                val status = database.statusDao().all()
                    .firstOrNull { it.workspaceId == workspaceId && it.slug == statusSlug }
                    ?: throw IllegalStateException("That status is not on this phone yet. Refresh and try again.")
                if (existing != null) {
                    val completedAt = if (status.isDone) {
                        existing.completedAt ?: Instant.now().toString()
                    } else {
                        null
                    }
                    database.taskDao().updateStatus(taskId, status.slug, completedAt)
                }
                api.moveTask(session, taskId, status.slug, workspaceHeader(workspaceId))
                refreshAfterWrite(session)
            }
        }
        if (result.isFailure) restore(taskId, previous)
        return result
    }

    /**
     * Clears the phone right away, then asks the server to revoke this
     * phone's token. If that request fails (offline), the token stays valid
     * until it is removed under Settings → API → Signed-in devices.
     */
    suspend fun signOut() {
        val session = mutex.withLock {
            sessionStore.current().also { clearLocal() }
        } ?: return
        try {
            api.signOut(session)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // Best effort; see above.
        }
    }

    /**
     * Runs [block] with the signed-in session, holding the same lock as
     * [signOut]. Reading the session inside the lock means work queued behind
     * a sign-out sees no session, instead of pulling the old account's tasks
     * back into the cleared database. A 401 means the server no longer
     * accepts this phone's token, so the phone signs itself out.
     */
    private suspend fun <T> withSession(block: suspend (Session) -> T): T = mutex.withLock {
        val session = sessionStore.current() ?: throw IllegalStateException("Sign in first.")
        try {
            block(session)
        } catch (e: VtodoApiException) {
            if (e.httpCode == 401 && sessionStore.current() == session) {
                clearLocal(SIGNED_OUT_BY_SERVER)
                throw VtodoApiException(401, SIGNED_OUT_BY_SERVER)
            }
            throw e
        }
    }

    /**
     * The write already reached the server. If reading the lists back fails
     * (the connection dropped in between), reporting the write as failed
     * would undo a move the server kept, or get a new task created twice on
     * retry. The phone's copy catches up on the queued sync instead.
     */
    private suspend fun refreshAfterWrite(session: Session) {
        try {
            pull(session)
        } catch (e: VtodoApiException) {
            if (e.httpCode == 401) throw e
            requestSync()
        }
    }

    private suspend fun <T> attempt(block: suspend () -> T): Result<T> {
        return try {
            Result.success(block())
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    /** The server already stored this token, and this phone is not keeping it. */
    private suspend fun discardUnusedToken(session: Session) {
        try {
            api.signOut(session)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // The row stays until it is revoked from Settings.
        }
    }

    /** Callers hold [mutex]. */
    private suspend fun clearLocal(reason: String? = null) {
        sessionStore.clear(reason)
        database.withTransaction {
            database.taskDao().clear()
            database.statusDao().clear()
            database.workspaceDao().clear()
            database.projectDao().clear()
            database.fieldDao().clear()
            database.assigneeDao().clear()
        }
    }

    private fun TaskWrite.toBody(): TaskBody? {
        val trimmed = title.trim()
        if (trimmed.isEmpty()) return null
        val time = if (dueDate == null) null else dueTime
        return TaskBody(
            title = trimmed,
            notes = notes,
            dueDate = dueDate?.toString(),
            dueTime = time?.let(::formatDueTime),
            tags = normalizeTags(tags),
            recurrenceDays = recurrenceDays?.takeIf { it >= 1 },
            recurrenceFrom = normalizeRecurrenceFrom(recurrenceFrom),
            customFields = customFields,
            fieldReasons = fieldReasons,
            assignee = assigneeId,
        )
    }

    /**
     * Files a task into a project or an Inbox, in its own workspace or
     * another. Moving workspaces, it keeps its status, notes, comments and
     * files.
     */
    suspend fun moveToProject(taskId: Long, destination: Destination): Result<Unit> = attempt {
        withSession { session ->
            api.moveToWorkspace(
                session,
                listOf(taskId),
                destination.workspaceId,
                workspaceOf(taskId),
                destination.projectId,
            )
            refreshAfterWrite(session)
        }
    }

    /** Files are read from the server each time; the phone doesn't keep them. */

    suspend fun attachments(taskId: Long): Result<List<AttachmentDto>> = attempt {
        withSession { session -> api.fetchAttachments(session, taskId, workspaceOf(taskId)) }
    }

    suspend fun attachmentLink(taskId: Long, attachmentId: Long): Result<String> = attempt {
        withSession { session -> api.attachmentLink(session, attachmentId, workspaceOf(taskId)) }
    }

    private suspend fun workspaceOf(taskId: Long): Long? =
        workspaceHeader(database.taskDao().get(taskId)?.workspaceId ?: 0)

    /**
     * Every open task in every workspace, each marked whether it's yours (the
     * list shows "Mine" unless you ask for everyone's). Everything is fetched
     * before the tables are replaced, so a failure part way leaves the old copy.
     */
    private suspend fun pull(session: Session) {
        val tasks = ArrayList<TaskEntity>()
        val statuses = ArrayList<StatusEntity>()
        val workspaces = api.fetchWorkspaces(session)
        val projects = ArrayList<ProjectEntity>()
        val fields = ArrayList<FieldEntity>()
        val assignees = ArrayList<AssigneeEntity>()
        for (workspace in workspaces) {
            // Every workspace's projects, for the picker, even with no tasks of ours.
            projects += api.fetchProjects(session, workspace.id).map { it.toEntity(workspace.id) }
            // And its fields, for a new task filed there.
            fields += api.fetchFields(session, workspace.id).map { it.toEntity(workspace.id) }
            // And who its tasks can be assigned to.
            assignees += api.fetchAssignees(session, workspace.id).mapIndexed { i, a -> a.toEntity(workspace.id, i) }
            val fetched = api.fetchTasks(session, workspace.id)
            // No open tasks there: its statuses would only clutter the phone.
            if (fetched.isEmpty() && !workspace.isPersonal) continue
            tasks += fetched.map { it.toEntity(workspace) }
            statuses += api.fetchStatuses(session, workspace.id).map { it.toEntity(workspace.id) }
        }
        database.withTransaction {
            database.taskDao().clear()
            database.statusDao().clear()
            database.workspaceDao().clear()
            database.projectDao().clear()
            database.fieldDao().clear()
            database.assigneeDao().clear()
            database.taskDao().insertAll(tasks)
            database.statusDao().insertAll(statuses)
            database.workspaceDao().insertAll(workspaces.mapIndexed { i, ws -> ws.toEntity(i) })
            database.projectDao().insertAll(projects)
            database.fieldDao().insertAll(fields)
            database.assigneeDao().insertAll(assignees)
        }
    }

    private suspend fun restore(taskId: Long, previous: TaskEntity?) {
        if (sync().isSuccess) return
        // Offline: put the row back by hand. The next sync replaces the table.
        if (previous != null && sessionStore.current() != null) {
            database.taskDao().updateStatus(taskId, previous.status, previous.completedAt)
        }
    }

    private companion object {
        const val SIGNED_OUT_BY_SERVER =
            "The server signed this phone out. It may have been removed under Settings, API. Sign in again."
    }
}
