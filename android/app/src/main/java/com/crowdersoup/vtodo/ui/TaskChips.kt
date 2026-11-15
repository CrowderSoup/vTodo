package com.crowdersoup.vtodo.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import com.crowdersoup.vtodo.today.statusColorArgb

/** A status: its colour as a dot. Selected fills it; active (filtering by it) rings it. */
@Composable
fun StatusChip(
    name: String,
    colorHex: String,
    selected: Boolean,
    onClick: (() -> Unit)? = null,
    active: Boolean = false,
) {
    val colors = Vtodo.colors
    val tint = statusColorArgb(colorHex)?.let(::Color) ?: MaterialTheme.colorScheme.primary
    val background = when {
        active -> colors.tealSoft
        selected -> colors.lineSoft
        else -> Color.Transparent
    }
    val border = when {
        active -> MaterialTheme.colorScheme.primary
        selected -> Color.Transparent
        else -> colors.line
    }
    Row(
        modifier = Modifier
            .clip(CircleShape)
            .background(background)
            .border(1.dp, border, CircleShape)
            .then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)
            .padding(horizontal = 12.dp, vertical = 7.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(7.dp),
    ) {
        Box(
            modifier = Modifier
                .size(8.dp)
                .clip(CircleShape)
                .background(tint),
        )
        Text(
            text = name,
            style = MaterialTheme.typography.labelLarge,
            color = if (selected || active) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
fun TagChip(text: String, onClick: (() -> Unit)? = null, active: Boolean = false) {
    Pill(text = text, tone = if (active) ChipTone.Teal else ChipTone.Plain, onClick = onClick)
}

@Composable
fun MetaChip(
    text: String,
    danger: Boolean = false,
    onClick: (() -> Unit)? = null,
    active: Boolean = false,
) {
    val tone = when {
        danger -> ChipTone.Danger
        active -> ChipTone.Teal
        else -> ChipTone.Plain
    }
    Pill(text = text, tone = tone, onClick = onClick)
}
