package com.crowdersoup.vtodo.data

import java.net.URI
import java.net.URISyntaxException

/** Where a website link opens in the app. */
sealed interface AppLink {
    /** A link to one task: the website's `?task=<id>`, on any page. */
    data class Task(val id: Long) : AppLink

    /** Any other page the app claims (My work, a board, a project). */
    data object Home : AppLink
}

/**
 * Reads a https link to the website, e.g.
 * `https://vtodo.crowdersoup.com/projects/8/?task=679`.
 *
 * The task id only counts when the link is for the server this phone signs in
 * to, since ids from another server would open the wrong task. A link for
 * another server, or one that isn't readable, opens the app's home instead.
 */
fun parseAppLink(link: String?, baseUrl: String?): AppLink {
    val uri = try {
        URI(link ?: return AppLink.Home)
    } catch (_: URISyntaxException) {
        return AppLink.Home
    }
    if (baseUrl == null || !sameServer(uri, baseUrl)) return AppLink.Home
    val id = queryParam(uri.rawQuery, "task")?.toLongOrNull()
    return if (id != null && id > 0) AppLink.Task(id) else AppLink.Home
}

private fun sameServer(uri: URI, baseUrl: String): Boolean {
    val base = try {
        URI(baseUrl)
    } catch (_: URISyntaxException) {
        return false
    }
    val host = uri.host?.lowercase()?.trimEnd('.') ?: return false
    return host == base.host?.lowercase()?.trimEnd('.') && effectivePort(uri) == effectivePort(base)
}

private fun effectivePort(uri: URI): Int = when {
    uri.port != -1 -> uri.port
    uri.scheme.equals("http", ignoreCase = true) -> 80
    else -> 443
}

private fun queryParam(rawQuery: String?, name: String): String? =
    rawQuery?.split('&')
        ?.map { it.split('=', limit = 2) }
        ?.firstOrNull { it[0] == name }
        ?.getOrNull(1)
