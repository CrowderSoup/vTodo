package com.crowdersoup.vtodo.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.serializer
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.FormBody
import okhttp3.MediaType.Companion.toMediaType
import io.sentry.okhttp.SentryOkHttpInterceptor
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.concurrent.TimeUnit

class VtodoApiException(val httpCode: Int?, message: String) : Exception(message)

@Serializable
data class TaskDto(
    val id: Long,
    val title: String,
    val status: String,
    @SerialName("due_date") val dueDate: String? = null,
    @SerialName("due_time") val dueTime: String? = null,
    @SerialName("is_archived") val isArchived: Boolean = false,
    @SerialName("completed_at") val completedAt: String? = null,
    val order: Int = 0,
    val notes: String = "",
    val tags: List<String> = emptyList(),
    @SerialName("recurrence_days") val recurrenceDays: Int? = null,
    @SerialName("recurrence_from") val recurrenceFrom: String = "completion",
    // Null: the workspace's Inbox.
    val project: Long? = null,
    // Yours by the website's My work rule: assigned to you, or unassigned and
    // made by you (or in a workspace that's only you). A server without the
    // field counts everything as yours.
    @SerialName("is_mine") val isMine: Boolean = true,
    // Who it's assigned to (a person or an agent), or null.
    val assignee: Long? = null,
    @SerialName("assignee_name") val assigneeName: String? = null,
    // The workspace's custom fields this task has set, by name: an option's
    // label, a person's name, a number or a date, as text.
    @SerialName("custom_fields") val customFields: Map<String, JsonElement> = emptyMap(),
    // Why a field that asks why (Waiting on) has its value.
    @SerialName("field_reasons") val fieldReasons: Map<String, String> = emptyMap(),
    // Dependencies: the tasks that have to be done first, and the ones
    // waiting on this one. is_blocked: one it waits on isn't done yet.
    @SerialName("blocked_by") val blockedBy: List<TaskLinkDto> = emptyList(),
    val blocks: List<TaskLinkDto> = emptyList(),
    @SerialName("is_blocked") val isBlocked: Boolean = false,
)

/** The task on the other side of a dependency. Done includes archived. */
@Serializable
data class TaskLinkDto(
    val id: Long,
    val title: String = "",
    val status: String = "",
    @SerialName("is_done") val isDone: Boolean = false,
)

/** A workspace's custom field: Priority, Size, Waiting on. */
@Serializable
data class FieldDto(
    val id: Long,
    val name: String,
    // "select", "person", "number", "text", "date" or "checkbox".
    val kind: String = "text",
    // A select's options; for a person field, who it can name.
    val options: List<FieldOptionDto> = emptyList(),
    @SerialName("ask_reason") val askReason: Boolean = false,
    val order: Int = 0,
)

/** Someone a task in a workspace can be assigned to: a member who can change its tasks, or their agent. */
@Serializable
data class AssigneeDto(
    val id: Long,
    val name: String = "",
    // "person" or "agent".
    val kind: String = "person",
)

@Serializable
data class FieldOptionDto(val label: String, val color: String = "")

data class TaskBody(
    val title: String,
    val notes: String,
    val dueDate: String?,
    val dueTime: String?,
    val tags: List<String>,
    val recurrenceDays: Int?,
    val recurrenceFrom: String,
    // Null: the workspace's Inbox.
    val project: Long? = null,
    // Custom field values by name; blank clears one.
    val customFields: Map<String, String> = emptyMap(),
    // Why, for fields that ask (sent with the value they explain).
    val fieldReasons: Map<String, String> = emptyMap(),
    // Null: nobody.
    val assignee: Long? = null,
)

/** What a task is part of, inside a workspace: Chores, Cars, a trip. */
@Serializable
data class ProjectDto(
    val id: Long,
    val name: String = "",
    val color: String = "",
    @SerialName("is_archived") val isArchived: Boolean = false,
)

@Serializable
data class StatusDto(
    val id: Long,
    val name: String = "",
    val slug: String,
    val order: Int = 0,
    val color: String = "",
    @SerialName("is_done") val isDone: Boolean = false,
)

@Serializable
data class WorkspaceDto(
    val id: Long,
    val name: String = "",
    val kind: String = "",
    @SerialName("can_write") val canWrite: Boolean = true,
) {
    val isPersonal: Boolean get() = kind == "personal"
}

/** A file on a task or one of its comments (read-only on the phone). */
@Serializable
data class AttachmentDto(
    val id: Long,
    val filename: String,
    @SerialName("content_type") val contentType: String = "",
    val size: Long = 0,
    @SerialName("is_image") val isImage: Boolean = false,
    val comment: Long? = null,
    @SerialName("uploaded_by_name") val uploadedByName: String? = null,
    @SerialName("created_at") val createdAt: String = "",
)

@Serializable
private data class LinkResponse(val url: String = "")

@Serializable
private data class MoveRequest(@SerialName("new_status") val newStatus: String)

@Serializable
private data class MoveWorkspaceRequest(val ids: List<Long>, val workspace: Long, val project: Long? = null)

@Serializable
private data class AntigenClientResponse(val issuer: String = "", @SerialName("client_id") val clientId: String = "")

@Serializable
private data class AntigenAddresses(
    @SerialName("authorization_endpoint") val authorizationEndpoint: String = "",
    @SerialName("token_endpoint") val tokenEndpoint: String = "",
)

@Serializable
private data class AntigenTokens(@SerialName("id_token") val idToken: String = "")

@Serializable
private data class PhoneSignInRequest(
    @SerialName("id_token") val idToken: String,
    val nonce: String,
    @SerialName("device_name") val deviceName: String,
)

@Serializable
private data class PhoneSignInResponse(val token: String = "")

@Serializable
private data class ErrorBody(val detail: String? = null)

internal fun defaultClient(): OkHttpClient = OkHttpClient.Builder()
    .connectTimeout(15, TimeUnit.SECONDS)
    .readTimeout(30, TimeUnit.SECONDS)
    .writeTimeout(30, TimeUnit.SECONDS)
    // A span per API call, and the trace header for our own server
    // (Telemetry.TRACE_TARGETS), so the request and the server's work
    // are one trace in GlitchTip. Does nothing while Sentry is off.
    .addInterceptor(SentryOkHttpInterceptor())
    .build()

class VtodoApi(
    // Built on the first request, on an IO thread, rather than when the app
    // starts: building one loads the TLS trust store.
    makeClient: () -> OkHttpClient = ::defaultClient,
) {
    private val client: OkHttpClient by lazy(makeClient)
    private val json = Json { ignoreUnknownKeys = true }
    private val jsonMedia = "application/json; charset=utf-8".toMediaType()

    /** Every workspace the caller belongs to, personal first. */
    suspend fun fetchWorkspaces(session: Session): List<WorkspaceDto> =
        fetchList(session, "/api/v1/workspaces/", null)

    /** Only open tasks: the app never shows archived or completed ones. */
    suspend fun fetchTasks(session: Session, workspaceId: Long?): List<TaskDto> =
        fetchList(session, "/api/v1/tasks/?open=true", workspaceId)

    /**
     * The workspace's projects, archived ones too (their tasks still name
     * them). Empty from a server that doesn't have projects yet.
     */
    suspend fun fetchProjects(session: Session, workspaceId: Long?): List<ProjectDto> =
        try {
            fetchList(session, "/api/v1/projects/?archived=true", workspaceId)
        } catch (e: VtodoApiException) {
            if (e.httpCode == 404) emptyList() else throw e
        }

    /** The workspace's custom fields. Empty from a server that doesn't have them yet. */
    suspend fun fetchFields(session: Session, workspaceId: Long?): List<FieldDto> =
        try {
            fetchList(session, "/api/v1/fields/", workspaceId)
        } catch (e: VtodoApiException) {
            if (e.httpCode == 404) emptyList() else throw e
        }

    suspend fun fetchAssignees(session: Session, workspaceId: Long?): List<AssigneeDto> =
        try {
            fetchList(session, "/api/v1/assignees/", workspaceId)
        } catch (e: VtodoApiException) {
            if (e.httpCode == 404) emptyList() else throw e
        }

    suspend fun fetchStatuses(session: Session, workspaceId: Long? = null): List<StatusDto> =
        fetchList(session, "/api/v1/statuses/", workspaceId)

    /** The task's files, its comments' included. Empty when attachments are off. */
    suspend fun fetchAttachments(session: Session, taskId: Long, workspaceId: Long?): List<AttachmentDto> =
        fetchList(session, "/api/v1/tasks/$taskId/attachments/", workspaceId)

    /**
     * A link to the file's bytes that works for 5 minutes. It points at the
     * storage bucket, not this server, and carries no token, so it's safe to
     * hand to the browser or another app.
     */
    suspend fun attachmentLink(session: Session, attachmentId: Long, workspaceId: Long?): String {
        val body = call(
            request(session, "/api/v1/attachments/$attachmentId/download/?redirect=false", workspaceId).get().build(),
        )
        val url = decode<LinkResponse>(body).url
        if (!url.startsWith("https://")) {
            throw VtodoApiException(null, "The server sent a link the app didn't understand.")
        }
        return url
    }

    /**
     * Reads a list endpoint whether the server returns a plain array (today)
     * or DRF's paginated {"results": [...], "next": url} shape, so turning on
     * pagination on the server doesn't break the app.
     */
    private suspend inline fun <reified T> fetchList(session: Session, path: String, workspaceId: Long?): List<T> {
        val items = ArrayList<T>()
        var url: String? = session.baseUrl + path
        var pages = 0
        while (url != null) {
            if (++pages > MAX_PAGES) {
                throw VtodoApiException(null, "The server sent more pages than the app expected.")
            }
            val page = decode<JsonElement>(call(authorized(session, url, workspaceId).get().build()))
            when (page) {
                is JsonArray -> {
                    items += decodeElement<List<T>>(page)
                    url = null
                }
                is JsonObject -> {
                    val results = page["results"]
                        ?: throw VtodoApiException(null, "The server sent a response the app didn't understand.")
                    items += decodeElement<List<T>>(results)
                    url = nextPageUrl(session.baseUrl, page["next"])
                }
                else -> throw VtodoApiException(null, "The server sent a response the app didn't understand.")
            }
        }
        return items
    }

    /** Starts a sign-in: what to remember until the browser is back, and the page to open in it. */
    suspend fun startSignIn(baseUrl: String): Pair<PendingSignIn, String> {
        val client = try {
            decode<AntigenClientResponse>(call(anonymous("$baseUrl/api/v1/auth/antigen/").get().build()))
        } catch (e: VtodoApiException) {
            if (e.httpCode != 404) throw e
            throw VtodoApiException(404, "This server doesn't support signing in with Antigen yet. Update it, or paste an API token.")
        }
        val addresses = decode<AntigenAddresses>(
            call(anonymous(client.issuer.trimEnd('/') + "/.well-known/openid-configuration").get().build()),
        )
        val pending = PendingSignIn(
            baseUrl = baseUrl,
            clientId = client.clientId,
            tokenEndpoint = addresses.tokenEndpoint,
            state = randomText(),
            nonce = randomText(),
            verifier = randomText(),
        )
        return pending to antigenPage(addresses.authorizationEndpoint, pending)
    }

    /** Trades the code that Antigen gave for an ID token, and that for this phone's own API token. */
    suspend fun finishSignIn(pending: PendingSignIn, code: String, deviceName: String): String {
        val form = FormBody.Builder()
            .add("grant_type", "authorization_code")
            .add("code", code)
            .add("redirect_uri", ANTIGEN_RETURN)
            .add("client_id", pending.clientId)
            .add("code_verifier", pending.verifier)
            .build()
        val tokens = decode<AntigenTokens>(call(anonymous(pending.tokenEndpoint).post(form).build()))
        val payload = json.encodeToString(PhoneSignInRequest(tokens.idToken, pending.nonce, deviceName))
        val body = call(
            anonymous("${pending.baseUrl}/api/v1/auth/antigen/").post(payload.toRequestBody(jsonMedia)).build(),
        )
        val token = decode<PhoneSignInResponse>(body).token
        if (token.isBlank()) {
            throw VtodoApiException(null, "The server didn't return an API token.")
        }
        return token
    }

    /** Revokes this phone's token. A pasted Settings token is left alone by the server. */
    suspend fun signOut(session: Session) {
        call(
            request(session, "/api/v1/auth/sign-out/")
                .post("".toRequestBody(jsonMedia))
                .build(),
            withContext(Dispatchers.IO) { client.newBuilder().callTimeout(5, TimeUnit.SECONDS).build() },
        )
    }

    /** Creates a task in [workspaceId] (null: personal), in [TaskBody.project] if set. */
    suspend fun createTask(session: Session, body: TaskBody, workspaceId: Long? = null) {
        call(
            request(session, "/api/v1/tasks/", workspaceId)
                .post(taskPayload(body, null).toString().toRequestBody(jsonMedia))
                .build(),
        )
    }

    suspend fun patchTask(session: Session, taskId: Long, changes: JsonObject, workspaceId: Long?) {
        call(
            request(session, "/api/v1/tasks/$taskId/", workspaceId)
                .patch(changes.toString().toRequestBody(jsonMedia))
                .build(),
        )
    }

    suspend fun deleteTask(session: Session, taskId: Long, workspaceId: Long?) {
        call(request(session, "/api/v1/tasks/$taskId/", workspaceId).delete().build())
    }

    suspend fun moveTask(session: Session, taskId: Long, newStatus: String, workspaceId: Long?) {
        val payload = json.encodeToString(MoveRequest(newStatus))
        call(
            request(session, "/api/v1/tasks/$taskId/move/", workspaceId)
                .post(payload.toRequestBody(jsonMedia))
                .build(),
        )
    }

    /**
     * File tasks from [fromWorkspaceId] (null: personal) into [projectId], or
     * into [toWorkspaceId]'s Inbox when there's no project. The server moves
     * them between workspaces when it has to.
     */
    suspend fun moveToWorkspace(
        session: Session,
        taskIds: List<Long>,
        toWorkspaceId: Long,
        fromWorkspaceId: Long?,
        projectId: Long? = null,
    ) {
        val payload = json.encodeToString(MoveWorkspaceRequest(taskIds, toWorkspaceId, projectId))
        call(
            request(session, "/api/v1/tasks/move-workspace/", fromWorkspaceId)
                .post(payload.toRequestBody(jsonMedia))
                .build(),
        )
    }

    private fun request(session: Session, path: String, workspaceId: Long? = null): Request.Builder {
        return authorized(session, session.baseUrl + path, workspaceId)
    }

    /**
     * Without [workspaceId] the server uses the caller's personal workspace.
     * A task in a shared workspace is only found when its id is sent.
     */
    private fun authorized(session: Session, url: String, workspaceId: Long? = null): Request.Builder {
        val builder = Request.Builder()
            .url(url)
            .header("Accept", "application/json")
            .header("User-Agent", "vtodo-android")
            .header("Authorization", "Token ${session.token}")
        if (workspaceId != null) builder.header("X-Workspace-Id", workspaceId.toString())
        return builder
    }

    private fun anonymous(url: String): Request.Builder {
        return Request.Builder()
            .url(url)
            .header("Accept", "application/json")
            .header("User-Agent", "vtodo-android")
    }

    private suspend fun call(request: Request, using: OkHttpClient = client): String = withContext(Dispatchers.IO) {
        try {
            using.newCall(request).execute().use { response ->
                val body = response.body?.string().orEmpty()
                if (!response.isSuccessful) {
                    throw VtodoApiException(response.code, httpError(response.code, body))
                }
                body
            }
        } catch (e: VtodoApiException) {
            throw e
        } catch (_: IOException) {
            throw VtodoApiException(null, "Couldn't reach the server.")
        }
    }

    private inline fun <reified T> decode(body: String): T {
        try {
            return json.decodeFromString(body)
        } catch (_: SerializationException) {
            throw VtodoApiException(null, "The server sent a response the app didn't understand.")
        }
    }

    private inline fun <reified T> decodeElement(element: JsonElement): T {
        try {
            return json.decodeFromJsonElement(serializer<T>(), element)
        } catch (_: SerializationException) {
            throw VtodoApiException(null, "The server sent a response the app didn't understand.")
        } catch (_: IllegalArgumentException) {
            throw VtodoApiException(null, "The server sent a response the app didn't understand.")
        }
    }

    private fun httpError(code: Int, body: String): String {
        val detail = runCatching { json.decodeFromString<ErrorBody>(body).detail }
            .getOrNull()
            ?.takeIf { it.isNotBlank() }
            ?: if (code == 400) validationMessage(body) else null
        if (detail != null) return detail
        return when (code) {
            401, 403 -> "That token was rejected. Copy a new one from Settings, then API token."
            else -> "The server returned $code."
        }
    }
}

/**
 * The JSON for a task write. With [before], only the fields that differ from
 * it are included, so a PATCH from an edit started on an older copy of the
 * task leaves alone whatever someone changed on the website since.
 */
internal fun taskPayload(after: TaskBody, before: TaskBody?) = buildJsonObject {
    fun changed(pick: (TaskBody) -> Any?) = before == null || pick(before) != pick(after)
    val dueTime = if (after.dueDate == null) null else after.dueTime
    val beforeTime = before?.let { if (it.dueDate == null) null else it.dueTime }
    if (changed { it.title }) put("title", after.title)
    if (changed { it.notes }) put("notes", after.notes)
    if (changed { it.dueDate }) put("due_date", after.dueDate?.let { JsonPrimitive(it) } ?: JsonNull)
    if (before == null || beforeTime != dueTime) put("due_time", dueTime?.let { JsonPrimitive(it) } ?: JsonNull)
    if (changed { it.tags }) put("tags", buildJsonArray { after.tags.forEach { add(it) } })
    if (changed { it.recurrenceDays }) {
        put("recurrence_days", after.recurrenceDays?.let { JsonPrimitive(it) } ?: JsonNull)
    }
    if (changed { it.recurrenceFrom }) put("recurrence_from", after.recurrenceFrom)
    if (before == null && after.project != null) put("project", after.project)
    if (before == null) {
        if (after.assignee != null) put("assignee", after.assignee)
    } else if (before.assignee != after.assignee) {
        put("assignee", after.assignee?.let { JsonPrimitive(it) } ?: JsonNull)
    }
    // Only the fields that changed: one set on the website meanwhile stays.
    val oldFields = before?.customFields.orEmpty()
    val fieldChanges = (oldFields.keys + after.customFields.keys).filter { name ->
        oldFields[name].orEmpty().trim() != after.customFields[name].orEmpty().trim()
    }
    if (fieldChanges.isNotEmpty()) {
        put("custom_fields", buildJsonObject {
            fieldChanges.forEach { name ->
                val value = after.customFields[name]?.trim().orEmpty()
                put(name, if (value.isEmpty()) JsonNull else JsonPrimitive(value))
            }
        })
    }
    val reasons = after.fieldReasons.filterValues { it.isNotBlank() }
    if (reasons.isNotEmpty()) {
        put("field_reasons", buildJsonObject { reasons.forEach { (name, why) -> put(name, why.trim()) } })
    }
}

/**
 * The first message in a 400's {"field": ["message"]} body, like the
 * server's "Say why when you set Waiting on". Null when there's none.
 */
internal fun validationMessage(body: String): String? {
    val root = runCatching { Json.parseToJsonElement(body) }.getOrNull() as? JsonObject ?: return null
    for (value in root.values) {
        val first = when (value) {
            is JsonArray -> value.firstOrNull()
            else -> value
        }
        val text = (first as? JsonPrimitive)?.takeIf { it.isString }?.content
        if (!text.isNullOrBlank()) return text
    }
    return null
}

/** A field value from the API as text: "Critical", "Avery", "4". */
internal fun fieldText(value: JsonElement): String? {
    if (value is JsonNull) return null
    return (value as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() }
}

private const val MAX_PAGES = 100

/**
 * The next page to fetch, or null. A next link is followed only when it
 * points back at the signed-in server, because the request carries the
 * API token.
 */
internal fun nextPageUrl(baseUrl: String, next: JsonElement?): String? {
    if (next == null || next is JsonNull) return null
    val url = next.jsonPrimitive.contentOrNull?.takeIf { it.isNotBlank() } ?: return null
    if (url != baseUrl && !url.startsWith("$baseUrl/")) {
        throw VtodoApiException(null, "The server pointed the next page at a different address.")
    }
    return url
}
