package com.crowdersoup.vtodo.today

import java.util.Locale

/** "820 B", "14 KB", "2.4 MB": the sizes the website shows, roughly. */
fun fileSizeLabel(bytes: Long, locale: Locale = Locale.getDefault()): String = when {
    bytes < 1024 -> "$bytes B"
    bytes < 1024 * 1024 -> "${(bytes + 512) / 1024} KB"
    else -> String.format(locale, "%.1f MB", bytes / (1024.0 * 1024.0))
}
