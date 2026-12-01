package com.crowdersoup.vtodo.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

// The pieces vJournal and the website draw with: round buttons either side of
// a title, cards of rows under a small label, chips, and the floating bar.

/** A round button with an icon, as either side of vJournal's title. */
@Composable
fun RoundButton(
    icon: ImageVector,
    description: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    filled: Boolean = false,
    enabled: Boolean = true,
) {
    val colors = Vtodo.colors
    Box(
        modifier = modifier
            .size(44.dp)
            .clip(CircleShape)
            .background(if (filled) MaterialTheme.colorScheme.primary else colors.card)
            .border(1.dp, if (filled) Color.Transparent else colors.line, CircleShape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { contentDescription = description },
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            imageVector = icon,
            contentDescription = null,
            tint = if (filled) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onSurface,
            modifier = Modifier.size(22.dp),
        )
    }
}

/** The empty ring you tap to complete a task. */
@Composable
fun CheckRing(onClick: () -> Unit, enabled: Boolean, description: String) {
    Box(
        modifier = Modifier
            .size(44.dp)
            .clip(CircleShape)
            .clickable(enabled = enabled, role = Role.Checkbox, onClick = onClick)
            .semantics { contentDescription = description },
        contentAlignment = Alignment.Center,
    ) {
        Box(
            modifier = Modifier
                .size(24.dp)
                .border(2.dp, Vtodo.colors.boxLine.copy(alpha = if (enabled) 1f else 0.4f), CircleShape),
        )
    }
}

/** A small uppercase label over a card, like vJournal's section labels. */
@Composable
fun SectionLabel(
    text: String,
    modifier: Modifier = Modifier,
    dot: Color? = null,
    count: Int? = null,
    expanded: Boolean? = null,
) {
    Row(
        modifier = modifier.padding(horizontal = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (expanded != null) {
            Icon(
                imageVector = VIcons.ChevronDown,
                contentDescription = null,
                tint = Vtodo.colors.inkSubtle,
                modifier = Modifier
                    .size(14.dp)
                    .rotate(if (expanded) 0f else -90f),
            )
        }
        if (dot != null) {
            Box(Modifier.size(8.dp).clip(CircleShape).background(dot))
        }
        Text(
            text = text.uppercase(),
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (count != null) {
            Text(
                text = count.toString(),
                style = MaterialTheme.typography.labelMedium,
                color = Vtodo.colors.inkSubtle,
            )
        }
    }
}

/** A card holding rows, with hairlines between them. */
@Composable
fun RowCard(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(18.dp),
        color = Vtodo.colors.card,
        border = androidx.compose.foundation.BorderStroke(1.dp, Vtodo.colors.line),
    ) {
        Column(content = content)
    }
}

@Composable
fun RowDivider() {
    HorizontalDivider(thickness = 1.dp, color = Vtodo.colors.lineSoft)
}

enum class ChipTone { Plain, Teal, Danger, Today, Done }

/** A pill of text: tags, due dates, filters. */
@Composable
fun Pill(
    text: String,
    modifier: Modifier = Modifier,
    tone: ChipTone = ChipTone.Plain,
    icon: ImageVector? = null,
    onClick: (() -> Unit)? = null,
    small: Boolean = false,
) {
    val colors = Vtodo.colors
    val (bg, fg) = when (tone) {
        ChipTone.Plain -> colors.lineSoft to MaterialTheme.colorScheme.onSurfaceVariant
        ChipTone.Teal -> colors.tealSoft to colors.tealStrong
        ChipTone.Danger -> colors.dangerSoft to MaterialTheme.colorScheme.error
        ChipTone.Today -> colors.marigoldSoft to colors.marigoldInk
        ChipTone.Done -> colors.successSoft to colors.success
    }
    Row(
        modifier = modifier
            .clip(CircleShape)
            .background(bg)
            .then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)
            .padding(horizontal = if (small) 8.dp else 12.dp, vertical = if (small) 3.dp else 7.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        if (icon != null) {
            Icon(icon, contentDescription = null, tint = fg, modifier = Modifier.size(if (small) 13.dp else 15.dp))
        }
        Text(
            text = text,
            color = fg,
            style = MaterialTheme.typography.labelMedium.copy(fontSize = if (small) 12.sp else 13.sp),
            maxLines = 1,
        )
    }
}

data class PillItem(
    val label: String,
    val icon: ImageVector,
    val selected: Boolean,
    val onClick: () -> Unit,
)

/** vJournal's floating bar: a pill of destinations with the new button in the middle. */
@Composable
fun PillBar(left: List<PillItem>, right: List<PillItem>, newLabel: String, onNew: () -> Unit, modifier: Modifier = Modifier) {
    val colors = Vtodo.colors
    Row(
        modifier = modifier
            .shadow(14.dp, RoundedCornerShape(26.dp))
            .clip(RoundedCornerShape(26.dp))
            .background(colors.card)
            .border(1.dp, colors.line, RoundedCornerShape(26.dp))
            .padding(6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        left.forEach { PillBarItem(it) }
        Box(
            modifier = Modifier
                .padding(horizontal = 6.dp)
                .size(50.dp)
                .clip(CircleShape)
                .background(MaterialTheme.colorScheme.primary)
                .clickable(role = Role.Button, onClick = onNew)
                .semantics { contentDescription = newLabel },
            contentAlignment = Alignment.Center,
        ) {
            Icon(VIcons.Plus, contentDescription = null, tint = MaterialTheme.colorScheme.onPrimary, modifier = Modifier.size(26.dp))
        }
        right.forEach { PillBarItem(it) }
    }
}

@Composable
private fun PillBarItem(item: PillItem) {
    val colors = Vtodo.colors
    val fg = if (item.selected) colors.tealStrong else MaterialTheme.colorScheme.onSurfaceVariant
    Column(
        modifier = Modifier
            .width(72.dp)
            .clip(RoundedCornerShape(18.dp))
            .background(if (item.selected) colors.tealSoft else Color.Transparent)
            .clickable(role = Role.Tab, onClick = item.onClick)
            .padding(vertical = 6.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Icon(item.icon, contentDescription = null, tint = fg, modifier = Modifier.size(24.dp))
        Box(Modifier.height(2.dp))
        Text(item.label, color = fg, style = MaterialTheme.typography.labelMedium.copy(fontSize = 11.sp))
    }
}
