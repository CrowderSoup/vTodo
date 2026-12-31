package com.crowdersoup.vtodo.data

import kotlinx.serialization.Serializable
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import java.net.URI
import java.net.URLDecoder
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64

/** Where Antigen sends the browser when somebody has signed in. It is on this app's list in Antigen. */
const val ANTIGEN_RETURN = "com.crowdersoup.vtodo://signed-in"

/**
 * A sign-in that is open in the browser (OAuth code flow with PKCE). It is
 * kept on disk, because Android may end the app while the browser is in front.
 */
@Serializable
data class PendingSignIn(
    val baseUrl: String,
    val clientId: String,
    val tokenEndpoint: String,
    // Comes back in the return address, so another sign-in's can't be used here.
    val state: String,
    // Comes back in the ID token. vTodo's server checks it.
    val nonce: String,
    // Only the app that asked can use the code.
    val verifier: String,
)

internal fun randomText(): String =
    base64Url(ByteArray(32).also { SecureRandom().nextBytes(it) })

internal fun challengeOf(verifier: String): String =
    base64Url(MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray(Charsets.US_ASCII)))

private fun base64Url(bytes: ByteArray): String = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)

/** The page to open in the browser. */
internal fun antigenPage(authorizationEndpoint: String, pending: PendingSignIn): String {
    val endpoint = authorizationEndpoint.toHttpUrlOrNull()
        ?: throw VtodoApiException(null, "Antigen sent a response the app didn't understand.")
    return endpoint.newBuilder()
        .addQueryParameter("client_id", pending.clientId)
        .addQueryParameter("redirect_uri", ANTIGEN_RETURN)
        .addQueryParameter("response_type", "code")
        .addQueryParameter("scope", "openid profile email")
        .addQueryParameter("state", pending.state)
        .addQueryParameter("nonce", pending.nonce)
        .addQueryParameter("code_challenge", challengeOf(pending.verifier))
        .addQueryParameter("code_challenge_method", "S256")
        .build()
        .toString()
}

/** The code in the address that Antigen returned to, if it answers [pending]. */
internal fun codeFrom(returned: String, pending: PendingSignIn): String {
    val values = (URI(returned).rawQuery ?: "").split("&").filter { "=" in it }.associate {
        it.substringBefore("=") to URLDecoder.decode(it.substringAfter("="), "UTF-8")
    }
    if (values["state"] != pending.state) throw VtodoApiException(null, "That sign-in is out of date. Try again.")
    if (values["error"] == "access_denied") throw VtodoApiException(null, "Antigen didn't let you sign in to vTodo.")
    return values["code"]?.takeIf { it.isNotBlank() }
        ?: throw VtodoApiException(null, "Antigen couldn't sign you in. Try again.")
}
