package com.crowdersoup.vtodo.ui

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.crowdersoup.vtodo.R

/**
 * Sign in: the vTodo mark, your server, and Google. An API token is still
 * there for servers without Google sign-in, folded away under a link.
 */
@Composable
fun SignInScreen(state: AppUiState, viewModel: AppViewModel) {
    var baseUrl by rememberSaveable { mutableStateOf("") }
    var token by rememberSaveable { mutableStateOf("") }
    var showToken by rememberSaveable { mutableStateOf(false) }
    var useToken by rememberSaveable { mutableStateOf(false) }
    var googleBusy by remember { mutableStateOf(false) }
    val activity = LocalContext.current.findActivity()
    LaunchedEffect(state.refreshing) {
        if (!state.refreshing) googleBusy = false
    }
    val colors = Vtodo.colors

    Box(
        modifier = Modifier
            .fillMaxSize()
            .statusBarsPadding()
            .navigationBarsPadding()
            .imePadding(),
        contentAlignment = Alignment.TopCenter,
    ) {
        Column(
            modifier = Modifier
                .widthIn(max = 440.dp)
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 24.dp, vertical = 40.dp),
            verticalArrangement = Arrangement.spacedBy(20.dp),
        ) {
            Column(
                modifier = Modifier.fillMaxWidth().padding(top = 24.dp, bottom = 8.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                BrandMark()
                Text(text = stringResource(R.string.app_name), style = MaterialTheme.typography.headlineLarge)
                Text(
                    text = stringResource(R.string.sign_in_help),
                    style = MaterialTheme.typography.bodyLarge,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center,
                )
            }

            Field(
                label = stringResource(R.string.server_url),
                value = baseUrl,
                onChange = { baseUrl = it },
                placeholder = "https://vtodo.example.com",
                keyboardType = KeyboardType.Uri,
            )

            (state.message ?: state.signedOutReason)?.let { note ->
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(14.dp))
                        .background(colors.dangerSoft)
                        .padding(horizontal = 14.dp, vertical = 12.dp),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Icon(
                        VIcons.Close,
                        contentDescription = null,
                        tint = MaterialTheme.colorScheme.error,
                        modifier = Modifier.size(18.dp).padding(top = 2.dp),
                    )
                    Text(text = note, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
                }
            }

            BigButton(
                label = stringResource(R.string.sign_in_with_google),
                filled = true,
                busy = googleBusy && state.refreshing,
                enabled = !state.refreshing && activity != null && baseUrl.isNotBlank(),
                onClick = {
                    val host = activity ?: return@BigButton
                    googleBusy = true
                    viewModel.signInWithGoogle(baseUrl, host)
                },
            )

            if (!useToken) {
                TextButton(
                    onClick = { useToken = true },
                    modifier = Modifier.align(Alignment.CenterHorizontally),
                ) {
                    Text(stringResource(R.string.use_token_instead))
                }
            }

            AnimatedVisibility(visible = useToken) {
                Column(verticalArrangement = Arrangement.spacedBy(16.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        HorizontalDivider(modifier = Modifier.weight(1f), color = colors.line)
                        Text(
                            stringResource(R.string.or_paste_token),
                            style = MaterialTheme.typography.labelMedium,
                            color = colors.inkSubtle,
                        )
                        HorizontalDivider(modifier = Modifier.weight(1f), color = colors.line)
                    }
                    Field(
                        label = stringResource(R.string.api_token),
                        value = token,
                        onChange = { token = it },
                        placeholder = "",
                        keyboardType = KeyboardType.Password,
                        hidden = !showToken,
                        trailing = {
                            TextButton(onClick = { showToken = !showToken }) {
                                Text(stringResource(if (showToken) R.string.hide_token else R.string.show_token))
                            }
                        },
                    )
                    Text(
                        text = stringResource(R.string.token_help),
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.inkSubtle,
                    )
                    BigButton(
                        label = stringResource(R.string.sign_in_with_token),
                        filled = false,
                        busy = state.refreshing && !googleBusy,
                        enabled = !state.refreshing && baseUrl.isNotBlank() && token.isNotBlank(),
                        onClick = { viewModel.signIn(baseUrl, token) },
                    )
                }
            }
        }
    }
}

/** The vTodo mark, as on the website: a teal square with a check and a marigold dot. */
@Composable
private fun BrandMark() {
    val colors = Vtodo.colors
    Box(modifier = Modifier.size(72.dp)) {
        Box(
            modifier = Modifier
                .size(64.dp)
                .align(Alignment.BottomStart)
                .clip(RoundedCornerShape(18.dp))
                .background(MaterialTheme.colorScheme.primary),
            contentAlignment = Alignment.Center,
        ) {
            Icon(VIcons.Check, contentDescription = null, tint = MaterialTheme.colorScheme.onPrimary, modifier = Modifier.size(36.dp))
        }
        Box(
            modifier = Modifier
                .size(20.dp)
                .align(Alignment.TopEnd)
                .offset(x = (-2).dp, y = 2.dp)
                .clip(CircleShape)
                .background(colors.marigold)
                .border(3.dp, MaterialTheme.colorScheme.background, CircleShape),
        )
    }
}

/** A labelled field in the app's style: card-coloured, rounded, quiet border. */
@Composable
private fun Field(
    label: String,
    value: String,
    onChange: (String) -> Unit,
    placeholder: String,
    keyboardType: KeyboardType,
    hidden: Boolean = false,
    trailing: (@Composable () -> Unit)? = null,
) {
    val colors = Vtodo.colors
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        SectionLabel(label)
        OutlinedTextField(
            value = value,
            onValueChange = onChange,
            modifier = Modifier.fillMaxWidth(),
            placeholder = if (placeholder.isNotEmpty()) ({ Text(placeholder, color = colors.inkSubtle) }) else null,
            singleLine = true,
            shape = RoundedCornerShape(16.dp),
            colors = OutlinedTextFieldDefaults.colors(
                unfocusedContainerColor = colors.card,
                focusedContainerColor = colors.card,
                unfocusedBorderColor = colors.line,
            ),
            visualTransformation = if (hidden) PasswordVisualTransformation() else VisualTransformation.None,
            keyboardOptions = KeyboardOptions(keyboardType = keyboardType, imeAction = ImeAction.Done),
            trailingIcon = trailing,
        )
    }
}

/** A full-width pill button: filled teal for the main action, outlined for the other. */
@Composable
private fun BigButton(
    label: String,
    filled: Boolean,
    busy: Boolean,
    enabled: Boolean,
    onClick: () -> Unit,
    icon: ImageVector? = null,
) {
    val colors = Vtodo.colors
    val active = enabled && !busy
    val bg = when {
        !filled -> Color.Transparent
        active || busy -> MaterialTheme.colorScheme.primary
        else -> colors.lineSoft
    }
    val fg = when {
        filled && (active || busy) -> MaterialTheme.colorScheme.onPrimary
        filled -> colors.inkSubtle
        active -> MaterialTheme.colorScheme.onSurface
        else -> colors.inkSubtle
    }
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 54.dp)
            .clip(CircleShape)
            .background(bg)
            .then(if (filled) Modifier else Modifier.border(1.dp, colors.boxLine, CircleShape))
            .clickable(enabled = active, role = Role.Button, onClick = onClick),
        horizontalArrangement = Arrangement.Center,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (busy) {
            CircularProgressIndicator(modifier = Modifier.size(20.dp), strokeWidth = 2.dp, color = fg)
        } else {
            if (icon != null) {
                Icon(icon, contentDescription = null, tint = fg, modifier = Modifier.size(18.dp).padding(end = 2.dp))
            }
            Text(label, style = MaterialTheme.typography.titleMedium, color = fg)
        }
    }
}

private tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}
