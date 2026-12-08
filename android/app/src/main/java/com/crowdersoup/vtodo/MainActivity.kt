package com.crowdersoup.vtodo

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.ViewTreeObserver
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Surface
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.crowdersoup.vtodo.ui.AppViewModel
import com.crowdersoup.vtodo.ui.Screen
import com.crowdersoup.vtodo.ui.SignInScreen
import com.crowdersoup.vtodo.ui.TaskDetailScreen
import com.crowdersoup.vtodo.ui.TaskEditorScreen
import com.crowdersoup.vtodo.ui.TaskListScreen
import com.crowdersoup.vtodo.ui.VtodoTheme

class MainActivity : ComponentActivity() {
    private val viewModel: AppViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        // Rotation keeps the ViewModel, so the launch intent was already applied.
        // Process death does not, and Android delivers the original intent again.
        if (viewModel.shouldApplyLaunchIntent(savedInstanceState != null)) {
            viewModel.openFromIntent(intent)
        }
        holdFirstFrameUntilLoaded()
        setContent {
            VtodoTheme {
                val state by viewModel.state.collectAsStateWithLifecycle()
                // Reminders only show once the person allows notifications (Android 13+).
                val askForNotifications = rememberLauncherForActivityResult(
                    ActivityResultContracts.RequestPermission(),
                ) { granted -> if (granted) viewModel.remindersAllowed() }
                LaunchedEffect(state.signedIn) {
                    if (state.signedIn && shouldAskForNotifications()) {
                        askForNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
                    }
                }
                // Back steps out of a task or editor instead of closing the app.
                BackHandler(enabled = state.signedIn && state.screen != Screen.List) {
                    if (state.screen == Screen.Task) viewModel.showList() else viewModel.backFromEditor()
                }
                Surface(modifier = Modifier.fillMaxSize()) {
                    when {
                        // Not drawn (holdFirstFrameUntilLoaded): the session is still opening.
                        !state.loaded -> Unit
                        !state.signedIn -> SignInScreen(state, viewModel)
                        state.screen == Screen.List -> TaskListScreen(state, viewModel)
                        state.screen == Screen.Task -> TaskDetailScreen(state, viewModel)
                        else -> TaskEditorScreen(state, viewModel)
                    }
                }
            }
        }
    }

    /**
     * The session prefs open off the main thread (SessionStore), usually before
     * the first frame. Until they have, keep the launch screen up rather than
     * flash the sign-in screen at someone who is signed in.
     */
    private fun holdFirstFrameUntilLoaded() {
        if (viewModel.loaded.value) return
        val content = findViewById<View>(android.R.id.content)
        content.viewTreeObserver.addOnPreDrawListener(
            object : ViewTreeObserver.OnPreDrawListener {
                override fun onPreDraw(): Boolean {
                    if (!viewModel.loaded.value) return false
                    content.viewTreeObserver.removeOnPreDrawListener(this)
                    return true
                }
            },
        )
    }

    /** Asks once, after the first sign-in. Settings can turn them on later. */
    private fun shouldAskForNotifications(): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return false
        val permission = Manifest.permission.POST_NOTIFICATIONS
        if (ContextCompat.checkSelfPermission(this, permission) == PackageManager.PERMISSION_GRANTED) return false
        val prefs = getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        if (prefs.getBoolean(KEY_ASKED_NOTIFICATIONS, false)) return false
        prefs.edit().putBoolean(KEY_ASKED_NOTIFICATIONS, true).apply()
        return true
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        viewModel.openFromIntent(intent)
    }

    companion object {
        const val ACTION_OPEN = "com.crowdersoup.vtodo.OPEN"
        const val EXTRA_TASK_ID = "task_id"
        private const val PREFS = "main"
        private const val KEY_ASKED_NOTIFICATIONS = "asked_notifications"
    }
}
