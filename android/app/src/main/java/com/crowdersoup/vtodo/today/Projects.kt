package com.crowdersoup.vtodo.today

/**
 * A workspace is who sees the work; a project is what it's part of (Chores,
 * Cars, a trip). A task with no project is in its workspace's Inbox.
 */
data class ProjectRecord(
    val id: Long,
    val workspaceId: Long,
    val name: String,
    // One of the website's eight: marigold, teal, copper, rose, plum, sky, sage, slate.
    val color: String,
    val isArchived: Boolean = false,
)

data class WorkspaceRecord(
    val id: Long,
    val name: String,
    val personal: Boolean,
    val canWrite: Boolean,
    // Not archived, by name.
    val projects: List<ProjectRecord> = emptyList(),
    // Who its tasks can be assigned to: members who can change them, then agents.
    val assignees: List<AssigneeRecord> = emptyList(),
)

data class AssigneeRecord(val id: Long, val name: String, val isAgent: Boolean = false) {
    /** "Personal" is how the website names it too. */
    val label: String get() = name
}

/** Which part of the list you're looking at, picked from the header. */
sealed interface ProjectScope {
    data object All : ProjectScope
    data class Inbox(val workspaceId: Long) : ProjectScope
    data class Project(val id: Long) : ProjectScope
}

/** Where a new or refiled task goes: a workspace's Inbox, or one of its projects. */
data class Destination(val workspaceId: Long, val projectId: Long? = null)

fun ListedTask.isIn(scope: ProjectScope): Boolean = when (scope) {
    ProjectScope.All -> true
    is ProjectScope.Inbox -> projectId == null && workspaceId == scope.workspaceId
    is ProjectScope.Project -> projectId == scope.id
}

fun <T : ListedTask> List<T>.inScope(scope: ProjectScope): List<T> =
    if (scope == ProjectScope.All) this else filter { it.isIn(scope) }

fun List<WorkspaceRecord>.projectById(id: Long): ProjectRecord? =
    firstNotNullOfOrNull { ws -> ws.projects.firstOrNull { it.id == id } }

fun List<WorkspaceRecord>.workspaceOf(scope: ProjectScope): WorkspaceRecord? = when (scope) {
    ProjectScope.All -> null
    is ProjectScope.Inbox -> firstOrNull { it.id == scope.workspaceId }
    is ProjectScope.Project -> projectById(scope.id)?.let { p -> firstOrNull { it.id == p.workspaceId } }
}

/**
 * Where a task made while looking at [scope] lands: that project or Inbox
 * when you can add tasks there, otherwise your personal Inbox.
 */
fun List<WorkspaceRecord>.destinationFor(scope: ProjectScope): Destination {
    val personal = firstOrNull { it.personal }?.id ?: 0L
    val workspace = workspaceOf(scope)?.takeIf { it.canWrite } ?: return Destination(personal)
    return when (scope) {
        is ProjectScope.Project -> Destination(workspace.id, scope.id)
        else -> Destination(workspace.id)
    }
}

/** The scope that shows [destination]. */
fun Destination.scope(): ProjectScope =
    projectId?.let { ProjectScope.Project(it) } ?: ProjectScope.Inbox(workspaceId)

/**
 * "Chores" in your personal workspace, "CPU · Race calendar" in a shared one,
 * "Inbox" or "CPU · Inbox" when there's no project.
 */
fun List<WorkspaceRecord>.placeLabel(workspaceId: Long, projectId: Long?, inbox: String): String {
    val workspace = firstOrNull { it.id == workspaceId }
    val place = projectId?.let { projectById(it)?.name } ?: inbox
    return if (workspace == null || workspace.personal) place else "${workspace.name} · $place"
}
