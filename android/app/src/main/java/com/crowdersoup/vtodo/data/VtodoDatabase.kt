package com.crowdersoup.vtodo.data

import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.RoomDatabase
import com.crowdersoup.vtodo.today.AssigneeRecord
import com.crowdersoup.vtodo.today.FieldOption
import com.crowdersoup.vtodo.today.FieldRecord
import com.crowdersoup.vtodo.today.ProjectRecord
import com.crowdersoup.vtodo.today.fieldValues
import com.crowdersoup.vtodo.today.RECURRENCE_FROM_COMPLETION
import com.crowdersoup.vtodo.today.StatusRecord
import com.crowdersoup.vtodo.today.TaskLink
import com.crowdersoup.vtodo.today.TaskRecord
import com.crowdersoup.vtodo.today.WorkspaceRecord
import com.crowdersoup.vtodo.today.normalizeRecurrenceFrom
import kotlinx.coroutines.flow.Flow
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.MapSerializer
import kotlinx.serialization.builtins.serializer
import kotlinx.serialization.json.Json

@Entity(tableName = "tasks")
data class TaskEntity(
    @PrimaryKey val id: Long,
    val title: String,
    val status: String,
    val dueDate: String?,
    val dueTime: String?,
    val isArchived: Boolean,
    val completedAt: String?,
    val sortOrder: Int,
    val notes: String,
    val tags: String,
    val recurrenceDays: Int? = null,
    val recurrenceFrom: String? = null,
    // 0 for rows synced before the app knew about workspaces: those are all
    // personal, and requests for them go out without a workspace header.
    val workspaceId: Long = 0,
    // Blank for the personal workspace.
    val workspaceName: String = "",
    // Null: the workspace's Inbox.
    val projectId: Long? = null,
    // Shown under "Mine"; the rest only under "Everyone".
    val isMine: Boolean = true,
    val assigneeName: String? = null,
    val assigneeId: Long? = null,
    // JSON objects: {field name: value} and {field name: why}.
    val customFields: String = "{}",
    val fieldReasons: String = "{}",
    // JSON lists of TaskLinkDto: what blocks this task, and what it blocks.
    val blockedBy: String = "[]",
    val blocks: String = "[]",
    val isBlocked: Boolean = false,
)

/** A workspace's custom fields, so tasks show them and the editor offers them. */
@Entity(tableName = "fields")
data class FieldEntity(
    @PrimaryKey val id: Long,
    val workspaceId: Long,
    val name: String,
    val kind: String,
    // JSON list of {"label", "color"}.
    val options: String,
    val askReason: Boolean,
    val sortOrder: Int,
)

/** Who a workspace's tasks can be assigned to, in the server's order. */
@Entity(tableName = "assignees", primaryKeys = ["workspaceId", "id"])
data class AssigneeEntity(
    val workspaceId: Long,
    val id: Long,
    val name: String,
    // "person" or "agent".
    val kind: String,
    val position: Int,
)

/** Every workspace this user is in, so the project picker can list them. */
@Entity(tableName = "workspaces")
data class WorkspaceEntity(
    @PrimaryKey val id: Long,
    val name: String,
    val kind: String,
    val canWrite: Boolean,
    // The server's order: personal first, then by name.
    val position: Int,
)

/** A workspace's projects, archived ones too: their tasks still name them. */
@Entity(tableName = "projects")
data class ProjectEntity(
    @PrimaryKey val id: Long,
    val workspaceId: Long,
    val name: String,
    val color: String,
    val isArchived: Boolean,
)

@Entity(tableName = "statuses", primaryKeys = ["workspaceId", "slug"])
data class StatusEntity(
    val slug: String,
    val id: Long,
    val name: String,
    val sortOrder: Int,
    val isDone: Boolean,
    val color: String,
    val workspaceId: Long = 0,
)

/** The X-Workspace-Id to send for a row, or null for the personal default. */
fun workspaceHeader(workspaceId: Long): Long? = workspaceId.takeIf { it > 0 }

fun TaskDto.toEntity(workspace: WorkspaceDto) = TaskEntity(
    id = id,
    title = title,
    status = status,
    dueDate = dueDate,
    dueTime = dueTime,
    isArchived = isArchived,
    completedAt = completedAt,
    sortOrder = order,
    notes = notes,
    tags = tagsToJson(tags),
    recurrenceDays = recurrenceDays,
    recurrenceFrom = recurrenceFrom.ifBlank { RECURRENCE_FROM_COMPLETION },
    workspaceId = workspace.id,
    workspaceName = if (workspace.isPersonal) "" else workspace.name,
    projectId = project,
    isMine = isMine,
    assigneeName = assigneeName,
    assigneeId = assignee,
    customFields = mapToJson(customFields.mapNotNull { (name, value) -> fieldText(value)?.let { name to it } }.toMap()),
    fieldReasons = mapToJson(fieldReasons.filterValues { it.isNotBlank() }),
    blockedBy = linksToJson(blockedBy),
    blocks = linksToJson(blocks),
    isBlocked = isBlocked,
)

fun FieldDto.toEntity(workspaceId: Long) = FieldEntity(
    id = id,
    workspaceId = workspaceId,
    name = name,
    kind = kind,
    options = optionsToJson(options.map { StoredOption(it.label, it.color) }),
    askReason = askReason,
    sortOrder = order,
)

fun FieldEntity.toRecord() = FieldRecord(
    id = id,
    workspaceId = workspaceId,
    name = name,
    kind = kind,
    options = optionsFromJson(options).map { FieldOption(it.label, it.color) },
    askReason = askReason,
    sortOrder = sortOrder,
)

fun WorkspaceDto.toEntity(position: Int) = WorkspaceEntity(
    id = id,
    name = name,
    kind = kind,
    canWrite = canWrite,
    position = position,
)

fun ProjectDto.toEntity(workspaceId: Long) = ProjectEntity(
    id = id,
    workspaceId = workspaceId,
    name = name,
    color = color,
    isArchived = isArchived,
)

fun ProjectEntity.toRecord() = ProjectRecord(
    id = id,
    workspaceId = workspaceId,
    name = name,
    color = color,
    isArchived = isArchived,
)

/** Workspaces in order, each with its projects that aren't archived, by name. */
fun workspaceRecords(
    workspaces: List<WorkspaceEntity>,
    projects: List<ProjectEntity>,
    assignees: List<AssigneeEntity> = emptyList(),
): List<WorkspaceRecord> {
    val byWorkspace = projects.filter { !it.isArchived }.groupBy { it.workspaceId }
    val people = assignees.groupBy { it.workspaceId }
    return workspaces.sortedBy { it.position }.map { ws ->
        WorkspaceRecord(
            id = ws.id,
            name = ws.name,
            personal = ws.kind == "personal",
            canWrite = ws.canWrite,
            projects = byWorkspace[ws.id].orEmpty()
                .sortedBy { it.name.lowercase() }
                .map { it.toRecord() },
            assignees = people[ws.id].orEmpty()
                .sortedBy { it.position }
                .map { AssigneeRecord(it.id, it.name, isAgent = it.kind == "agent") },
        )
    }
}

fun AssigneeDto.toEntity(workspaceId: Long, position: Int) = AssigneeEntity(
    workspaceId = workspaceId,
    id = id,
    name = name,
    kind = kind,
    position = position,
)

/**
 * [projects] by id, to name each task's project; [fields] by workspace id, to
 * put its custom field values in order.
 */
fun TaskEntity.toRecord(
    projects: Map<Long, ProjectEntity> = emptyMap(),
    fields: Map<Long, List<FieldRecord>> = emptyMap(),
) = TaskRecord(
    id = id,
    title = title,
    status = status,
    dueDate = dueDate,
    dueTime = dueTime,
    isArchived = isArchived,
    completedAt = completedAt,
    sortOrder = sortOrder,
    notes = notes,
    tags = tagsFromJson(tags),
    recurrenceDays = recurrenceDays,
    recurrenceFrom = normalizeRecurrenceFrom(recurrenceFrom.orEmpty()),
    workspaceId = workspaceId,
    workspaceName = workspaceName,
    projectId = projectId,
    projectName = projectId?.let { projects[it]?.name }.orEmpty(),
    projectColor = projectId?.let { projects[it]?.color }.orEmpty(),
    isMine = isMine,
    assigneeName = assigneeName.orEmpty(),
    assigneeId = assigneeId,
    customFields = mapFromJson(customFields),
    fieldReasons = mapFromJson(fieldReasons),
    fields = fieldValues(mapFromJson(customFields), mapFromJson(fieldReasons), fields[workspaceId].orEmpty()),
    blockedBy = linksFromJson(blockedBy).map { it.toLink() },
    blocks = linksFromJson(blocks).map { it.toLink() },
    isBlocked = isBlocked,
)

private fun TaskLinkDto.toLink() = TaskLink(id = id, title = title, status = status, isDone = isDone)

fun StatusDto.toEntity(workspaceId: Long) = StatusEntity(
    slug = slug,
    id = id,
    name = name,
    sortOrder = order,
    isDone = isDone,
    color = color,
    workspaceId = workspaceId,
)

fun StatusEntity.toRecord() = StatusRecord(
    slug = slug,
    name = name,
    sortOrder = sortOrder,
    isDone = isDone,
    color = color,
    workspaceId = workspaceId,
)

@Dao
interface TaskDao {
    @Query("SELECT * FROM tasks")
    fun observe(): Flow<List<TaskEntity>>

    @Query("SELECT * FROM tasks")
    suspend fun all(): List<TaskEntity>

    @Query("SELECT * FROM tasks WHERE id = :id")
    suspend fun get(id: Long): TaskEntity?

    @Query("DELETE FROM tasks")
    suspend fun clear()

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insertAll(tasks: List<TaskEntity>)

    @Query("UPDATE tasks SET completedAt = :completedAt WHERE id = :id")
    suspend fun setCompleted(id: Long, completedAt: String?)

    @Query("UPDATE tasks SET status = :status, completedAt = :completedAt WHERE id = :id")
    suspend fun updateStatus(id: Long, status: String, completedAt: String?)
}

@Dao
interface StatusDao {
    @Query("SELECT * FROM statuses")
    fun observe(): Flow<List<StatusEntity>>

    @Query("SELECT * FROM statuses")
    suspend fun all(): List<StatusEntity>

    @Query("DELETE FROM statuses")
    suspend fun clear()

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insertAll(statuses: List<StatusEntity>)
}

@Dao
interface WorkspaceDao {
    @Query("SELECT * FROM workspaces")
    fun observe(): Flow<List<WorkspaceEntity>>

    @Query("SELECT * FROM workspaces")
    suspend fun all(): List<WorkspaceEntity>

    @Query("DELETE FROM workspaces")
    suspend fun clear()

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insertAll(workspaces: List<WorkspaceEntity>)
}

@Dao
interface FieldDao {
    @Query("SELECT * FROM fields")
    fun observe(): Flow<List<FieldEntity>>

    @Query("SELECT * FROM fields")
    suspend fun all(): List<FieldEntity>

    @Query("DELETE FROM fields")
    suspend fun clear()

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insertAll(fields: List<FieldEntity>)
}

@Dao
interface AssigneeDao {
    @Query("SELECT * FROM assignees")
    fun observe(): Flow<List<AssigneeEntity>>

    @Query("DELETE FROM assignees")
    suspend fun clear()

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insertAll(assignees: List<AssigneeEntity>)
}

@Dao
interface ProjectDao {
    @Query("SELECT * FROM projects")
    fun observe(): Flow<List<ProjectEntity>>

    @Query("SELECT * FROM projects")
    suspend fun all(): List<ProjectEntity>

    @Query("DELETE FROM projects")
    suspend fun clear()

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insertAll(projects: List<ProjectEntity>)
}

private val tagJson = Json { ignoreUnknownKeys = true }
private val tagListSerializer = ListSerializer(String.serializer())

internal fun tagsToJson(tags: List<String>): String = tagJson.encodeToString(tagListSerializer, tags)

internal fun tagsFromJson(raw: String): List<String> {
    return runCatching { tagJson.decodeFromString(tagListSerializer, raw) }.getOrDefault(emptyList())
}

private val stringMapSerializer = MapSerializer(String.serializer(), String.serializer())

internal fun mapToJson(map: Map<String, String>): String = tagJson.encodeToString(stringMapSerializer, map)

internal fun mapFromJson(raw: String): Map<String, String> =
    runCatching { tagJson.decodeFromString(stringMapSerializer, raw) }.getOrDefault(emptyMap())

private val linkListSerializer = ListSerializer(TaskLinkDto.serializer())

internal fun linksToJson(links: List<TaskLinkDto>): String = tagJson.encodeToString(linkListSerializer, links)

internal fun linksFromJson(raw: String): List<TaskLinkDto> =
    runCatching { tagJson.decodeFromString(linkListSerializer, raw) }.getOrDefault(emptyList())

@Serializable
internal data class StoredOption(val label: String, val color: String = "")

private val optionListSerializer = ListSerializer(StoredOption.serializer())

internal fun optionsToJson(options: List<StoredOption>): String = tagJson.encodeToString(optionListSerializer, options)

internal fun optionsFromJson(raw: String): List<StoredOption> =
    runCatching { tagJson.decodeFromString(optionListSerializer, raw) }.getOrDefault(emptyList())

@Database(
    entities = [
        TaskEntity::class, StatusEntity::class, WorkspaceEntity::class, ProjectEntity::class, FieldEntity::class,
        AssigneeEntity::class,
    ],
    version = 10,
    exportSchema = false,
)
abstract class VtodoDatabase : RoomDatabase() {
    abstract fun taskDao(): TaskDao
    abstract fun statusDao(): StatusDao
    abstract fun workspaceDao(): WorkspaceDao
    abstract fun projectDao(): ProjectDao
    abstract fun fieldDao(): FieldDao
    abstract fun assigneeDao(): AssigneeDao
}
