package com.crowdersoup.vtodo.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.crowdersoup.vtodo.R
import com.crowdersoup.vtodo.today.Destination
import com.crowdersoup.vtodo.today.ListedTask
import com.crowdersoup.vtodo.today.ProjectScope
import com.crowdersoup.vtodo.today.WorkspaceRecord
import com.crowdersoup.vtodo.today.isIn
import com.crowdersoup.vtodo.today.projectById

// The website's project palette (worker/static/app.css, --proj-*), light then dark.
private val ProjectColors = mapOf(
    "marigold" to (0xFFD69E2E to 0xFFF2B544),
    "teal" to (0xFF0F766E to 0xFF38B2AC),
    "copper" to (0xFFC3722C to 0xFFE0904A),
    "rose" to (0xFFC2506B to 0xFFE57A95),
    "plum" to (0xFF7E5AA6 to 0xFFA98BD0),
    "sky" to (0xFF2F7FB8 to 0xFF5FA8DB),
    "sage" to (0xFF5F8D4E to 0xFF8DB67A),
    "slate" to (0xFF64748B to 0xFF94A3B8),
)

@Composable
fun projectColor(key: String): Color {
    val (light, dark) = ProjectColors[key] ?: ProjectColors.getValue("teal")
    return Color(if (isSystemInDarkTheme()) dark else light)
}

@Composable
fun ProjectDot(color: String, size: Dp = 10.dp) {
    Box(Modifier.size(size).clip(CircleShape).background(projectColor(color)))
}

/** What the header calls a scope: "All tasks", "Inbox", or the project's name. */
@Composable
fun scopeTitle(scope: ProjectScope, workspaces: List<WorkspaceRecord>): String = when (scope) {
    ProjectScope.All -> stringResource(R.string.all_tasks)
    is ProjectScope.Inbox -> stringResource(R.string.inbox)
    is ProjectScope.Project -> workspaces.projectById(scope.id)?.name ?: stringResource(R.string.all_tasks)
}

/**
 * The header's picker: everything, or one workspace's Inbox or project, with
 * how many of the phone's open tasks are in each.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ProjectScopeSheet(
    current: ProjectScope,
    workspaces: List<WorkspaceRecord>,
    tasks: List<ListedTask>,
    onPick: (ProjectScope) -> Unit,
    onDismiss: () -> Unit,
) {
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = sheet, containerColor = Vtodo.colors.card) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .navigationBarsPadding()
                .padding(start = 12.dp, end = 12.dp, bottom = 20.dp),
            verticalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            fun count(scope: ProjectScope) = tasks.count { it.isIn(scope) }
            ScopeRow(
                label = stringResource(R.string.all_tasks),
                count = tasks.size,
                selected = current == ProjectScope.All,
                leading = { Icon(VIcons.Layers, contentDescription = null, modifier = Modifier.size(18.dp)) },
                onClick = { onPick(ProjectScope.All) },
            )
            workspaces.forEach { workspace ->
                SectionLabel(workspace.name, modifier = Modifier.padding(top = 14.dp, bottom = 4.dp))
                val inbox = ProjectScope.Inbox(workspace.id)
                ScopeRow(
                    label = stringResource(R.string.inbox),
                    count = count(inbox),
                    selected = current == inbox,
                    leading = { Icon(VIcons.Inbox, contentDescription = null, modifier = Modifier.size(18.dp)) },
                    onClick = { onPick(inbox) },
                )
                workspace.projects.forEach { project ->
                    val scope = ProjectScope.Project(project.id)
                    ScopeRow(
                        label = project.name,
                        count = count(scope),
                        selected = current == scope,
                        leading = { ProjectDot(project.color) },
                        onClick = { onPick(scope) },
                    )
                }
            }
        }
    }
}

@Composable
private fun ScopeRow(
    label: String,
    count: Int,
    selected: Boolean,
    leading: @Composable () -> Unit,
    onClick: () -> Unit,
) {
    val colors = Vtodo.colors
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(if (selected) colors.tealSoft else Color.Transparent)
            .clickable(role = Role.RadioButton, onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Box(Modifier.width(20.dp), contentAlignment = Alignment.Center) { leading() }
        Text(
            text = label,
            style = MaterialTheme.typography.bodyLarge,
            fontWeight = if (selected) FontWeight.Bold else null,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.weight(1f),
        )
        if (count > 0) {
            Text(
                text = count.toString(),
                style = MaterialTheme.typography.labelMedium,
                color = colors.inkSubtle,
            )
        }
    }
}

/**
 * A dropdown of where a task can go: each workspace you can add to, its
 * Inbox and its projects.
 */
@Composable
fun DestinationMenu(
    expanded: Boolean,
    workspaces: List<WorkspaceRecord>,
    current: Destination?,
    onDismiss: () -> Unit,
    onPick: (Destination) -> Unit,
) {
    DropdownMenu(expanded = expanded, onDismissRequest = onDismiss) {
        workspaces.filter { it.canWrite }.forEach { workspace ->
            Text(
                text = workspace.name.uppercase(),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(start = 16.dp, end = 16.dp, top = 10.dp, bottom = 4.dp),
            )
            DestinationItem(
                label = stringResource(R.string.inbox),
                icon = VIcons.Inbox,
                selected = current == Destination(workspace.id),
                onClick = { onPick(Destination(workspace.id)) },
            )
            workspace.projects.forEach { project ->
                val destination = Destination(workspace.id, project.id)
                DestinationItem(
                    label = project.name,
                    dot = project.color,
                    selected = current == destination,
                    onClick = { onPick(destination) },
                )
            }
        }
    }
}

@Composable
private fun DestinationItem(
    label: String,
    selected: Boolean,
    onClick: () -> Unit,
    icon: ImageVector? = null,
    dot: String? = null,
) {
    DropdownMenuItem(
        text = { Text(label, fontWeight = if (selected) FontWeight.Bold else null) },
        leadingIcon = {
            Box(Modifier.width(20.dp), contentAlignment = Alignment.Center) {
                if (icon != null) Icon(icon, contentDescription = null, modifier = Modifier.size(18.dp))
                if (dot != null) ProjectDot(dot)
            }
        },
        trailingIcon = if (selected) {
            { Icon(VIcons.Check, contentDescription = null, modifier = Modifier.size(18.dp)) }
        } else {
            null
        },
        onClick = onClick,
    )
}

/** A task's project (dot and name) or Inbox, as a pill; tapping it shows that part of the list. */
@Composable
fun ProjectPill(
    label: String,
    color: String?,
    onClick: (() -> Unit)?,
    modifier: Modifier = Modifier,
    selected: Boolean = false,
) {
    val colors = Vtodo.colors
    Row(
        modifier = modifier
            .clip(CircleShape)
            .background(if (selected) colors.tealSoft else colors.lineSoft)
            .then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)
            .padding(horizontal = 9.dp, vertical = 3.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (color != null) {
            ProjectDot(color, size = 8.dp)
        } else {
            Icon(VIcons.Inbox, contentDescription = null, modifier = Modifier.size(13.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Text(
            text = label,
            style = MaterialTheme.typography.labelMedium,
            color = if (selected) colors.tealStrong else MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

