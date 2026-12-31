package com.crowdersoup.vtodo.data

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.serialization.json.Json
import kotlin.concurrent.thread

data class Session(val baseUrl: String, val token: String)

/**
 * The signed-in server and token, kept in EncryptedSharedPreferences.
 *
 * Opening those prefs takes Android Keystore calls and Tink setup, tens of
 * milliseconds and more on a slow or busy phone, and every process start
 * paid for it on the main thread: opening the app, a widget tap, a reminder.
 * The prefs now open on a background thread as soon as this is made. [loaded]
 * says when they're ready. [current] and the other calls wait for them if they
 * come first, so a background caller still gets the real session.
 */
class SessionStore(context: Context) {
    private val app = context.applicationContext
    private val state = MutableStateFlow<Session?>(null)
    val session: StateFlow<Session?> = state
    private val reason = MutableStateFlow<String?>(null)
    private val ready = MutableStateFlow(false)

    /**
     * Why the phone was signed out when it wasn't the person's doing (the
     * server rejected the token). Kept on disk because that usually happens
     * in a background sync, with nobody looking at the app.
     */
    val signedOutReason: StateFlow<String?> = reason

    /** False until the prefs are open and [session] holds what's on disk. */
    val loaded: StateFlow<Boolean> = ready

    // Synchronized: the background thread and an early caller can't both open it.
    private val prefs: SharedPreferences by lazy {
        encryptedPrefs(app).also { prefs ->
            state.value = read(prefs)
            reason.value = prefs.getString(KEY_SIGNED_OUT_REASON, null)
            ready.value = true
        }
    }

    init {
        // If opening fails here, the first caller tries again and gets the error.
        thread(name = "vtodo-session", isDaemon = true) { runCatching { open() } }
    }

    /** The session on disk. Waits for the prefs to open if they haven't yet. */
    fun current(): Session? {
        open()
        return state.value
    }

    private fun open(): SharedPreferences = prefs

    fun save(session: Session) {
        prefs.edit()
            .putString(KEY_URL, session.baseUrl)
            .putString(KEY_TOKEN, session.token)
            .remove(KEY_SIGNED_OUT_REASON)
            .apply()
        reason.value = null
        state.value = session
    }

    /** Remembers a sign-in while the browser is in front. */
    fun savePending(pending: PendingSignIn) {
        open().edit().putString(KEY_PENDING, Json.encodeToString(pending)).apply()
    }

    /** The sign-in that is open in the browser, once: a code can't be used twice either. */
    fun takePending(): PendingSignIn? {
        val text = open().getString(KEY_PENDING, null) ?: return null
        open().edit().remove(KEY_PENDING).apply()
        return runCatching { Json.decodeFromString<PendingSignIn>(text) }.getOrNull()
    }

    fun clear(signedOutReason: String? = null) {
        prefs.edit()
            .remove(KEY_URL)
            .remove(KEY_TOKEN)
            .putString(KEY_SIGNED_OUT_REASON, signedOutReason)
            .apply()
        reason.value = signedOutReason
        state.value = null
    }

    private fun read(prefs: SharedPreferences): Session? {
        val url = prefs.getString(KEY_URL, null)?.takeIf { it.isNotBlank() } ?: return null
        val token = prefs.getString(KEY_TOKEN, null)?.takeIf { it.isNotBlank() } ?: return null
        return Session(url, token)
    }

    private fun encryptedPrefs(context: Context): SharedPreferences {
        val masterKey = MasterKey.Builder(context)
            .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
            .build()
        return EncryptedSharedPreferences.create(
            context,
            FILE_NAME,
            masterKey,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
        )
    }

    private companion object {
        const val FILE_NAME = "vtodo_session"
        const val KEY_URL = "base_url"
        const val KEY_TOKEN = "token"
        const val KEY_PENDING = "pending_sign_in"
        const val KEY_SIGNED_OUT_REASON = "signed_out_reason"
    }
}
