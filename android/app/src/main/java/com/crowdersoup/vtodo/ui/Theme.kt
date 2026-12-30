package com.crowdersoup.vtodo.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontVariation
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import com.crowdersoup.vtodo.R
import com.crowdersoup.vtodo.brand.Brand

// The website's palette and type (worker/static/app.css, which takes them from
// vJournal): paper, slate and teal, with marigold as vTodo's own note.

/** The colours Material's scheme has no slot for. */
@Immutable
data class VtodoColors(
    val paper2: Color,
    val card: Color,
    val inkSubtle: Color,
    val line: Color,
    val lineSoft: Color,
    val boxLine: Color,
    val tealSoft: Color,
    val tealStrong: Color,
    val copper: Color,
    val marigold: Color,
    val marigoldSoft: Color,
    val marigoldInk: Color,
    val success: Color,
    val successSoft: Color,
    val dangerSoft: Color,
)

private val LightExtras = VtodoColors(
    paper2 = Color(Brand.BG_ELEVATED),
    card = Color(Brand.CARD),
    inkSubtle = Color(Brand.TEXT_SUBTLE),
    line = Color(Brand.LINE),
    lineSoft = Color(Brand.LINE_SOFT),
    boxLine = Color(Brand.BOX_LINE),
    tealSoft = Color(Brand.ACCENT_SOFT),
    tealStrong = Color(Brand.ACCENT_STRONG),
    copper = Color(Brand.COPPER),
    marigold = Color(Brand.MARIGOLD),
    marigoldSoft = Color(Brand.MARIGOLD_SOFT),
    marigoldInk = Color(Brand.MARIGOLD_INK),
    success = Color(Brand.SUCCESS),
    successSoft = Color(Brand.SUCCESS_SOFT),
    dangerSoft = Color(Brand.DANGER_SOFT),
)

private val DarkExtras = VtodoColors(
    paper2 = Color(Brand.DARK_BG_ELEVATED),
    card = Color(Brand.DARK_CARD),
    inkSubtle = Color(Brand.DARK_TEXT_SUBTLE),
    line = Color(Brand.DARK_LINE),
    lineSoft = Color(Brand.DARK_LINE_SOFT),
    boxLine = Color(Brand.DARK_BOX_LINE),
    tealSoft = Color(Brand.DARK_ACCENT_SOFT),
    tealStrong = Color(Brand.DARK_ACCENT_STRONG),
    copper = Color(Brand.DARK_COPPER),
    marigold = Color(Brand.DARK_MARIGOLD),
    marigoldSoft = Color(Brand.DARK_MARIGOLD_SOFT),
    marigoldInk = Color(Brand.DARK_MARIGOLD_INK),
    success = Color(Brand.DARK_SUCCESS),
    successSoft = Color(Brand.DARK_SUCCESS_SOFT),
    dangerSoft = Color(Brand.DARK_DANGER_SOFT),
)

private val LightColors = lightColorScheme(
    primary = Color(Brand.ACCENT),
    onPrimary = Color(Brand.ON_ACCENT),
    primaryContainer = Color(Brand.ACCENT_SOFT),
    onPrimaryContainer = Color(Brand.ACCENT_STRONG),
    secondary = Color(Brand.ACCENT),
    onSecondary = Color(Brand.ON_ACCENT),
    secondaryContainer = Color(Brand.ACCENT_SOFT),
    onSecondaryContainer = Color(Brand.ACCENT_STRONG),
    tertiary = Color(Brand.MARIGOLD),
    tertiaryContainer = Color(Brand.MARIGOLD_SOFT),
    onTertiaryContainer = Color(Brand.MARIGOLD_INK),
    background = Color(Brand.BG),
    onBackground = Color(Brand.TEXT),
    surface = Color(Brand.BG),
    onSurface = Color(Brand.TEXT),
    surfaceVariant = Color(Brand.LINE_SOFT),
    onSurfaceVariant = Color(Brand.TEXT_SOFT),
    surfaceContainerLowest = Color(Brand.CARD),
    surfaceContainerLow = Color(Brand.BG_ELEVATED),
    surfaceContainer = Color(Brand.BG_ELEVATED),
    surfaceContainerHigh = Color(Brand.CARD),
    surfaceContainerHighest = Color(Brand.LINE_SOFT),
    outline = Color(Brand.BOX_LINE),
    outlineVariant = Color(Brand.LINE),
    error = Color(Brand.DANGER),
    errorContainer = Color(Brand.DANGER_SOFT),
    onErrorContainer = Color(Brand.DANGER),
)

private val DarkColors = darkColorScheme(
    primary = Color(Brand.DARK_ACCENT),
    onPrimary = Color(Brand.DARK_ON_ACCENT),
    primaryContainer = Color(Brand.DARK_ACCENT_SOFT),
    onPrimaryContainer = Color(Brand.DARK_ACCENT_STRONG),
    secondary = Color(Brand.DARK_ACCENT),
    onSecondary = Color(Brand.DARK_ON_ACCENT),
    secondaryContainer = Color(Brand.DARK_ACCENT_SOFT),
    onSecondaryContainer = Color(Brand.DARK_ACCENT_STRONG),
    tertiary = Color(Brand.DARK_MARIGOLD),
    tertiaryContainer = Color(Brand.DARK_MARIGOLD_SOFT),
    onTertiaryContainer = Color(Brand.DARK_MARIGOLD_INK),
    background = Color(Brand.DARK_BG),
    onBackground = Color(Brand.DARK_TEXT),
    surface = Color(Brand.DARK_BG),
    onSurface = Color(Brand.DARK_TEXT),
    surfaceVariant = Color(Brand.DARK_LINE_SOFT),
    onSurfaceVariant = Color(Brand.DARK_TEXT_SOFT),
    surfaceContainerLowest = Color(Brand.DARK_BG),
    surfaceContainerLow = Color(Brand.DARK_BG_ELEVATED),
    surfaceContainer = Color(Brand.DARK_BG_ELEVATED),
    surfaceContainerHigh = Color(Brand.DARK_CARD),
    surfaceContainerHighest = Color(Brand.DARK_CARD),
    outline = Color(Brand.DARK_BOX_LINE),
    outlineVariant = Color(Brand.DARK_LINE),
    error = Color(Brand.DARK_DANGER),
    errorContainer = Color(Brand.DARK_DANGER_SOFT),
    onErrorContainer = Color(Brand.DARK_DANGER),
)

private fun jakarta(weight: Int) = Font(
    R.font.plus_jakarta_sans,
    weight = FontWeight(weight),
    variationSettings = FontVariation.Settings(FontVariation.weight(weight)),
)

private fun literata(weight: Int) = Font(
    R.font.literata,
    weight = FontWeight(weight),
    variationSettings = FontVariation.Settings(FontVariation.weight(weight)),
)

/** Plus Jakarta Sans: the interface. */
val Jakarta = FontFamily(jakarta(400), jakarta(500), jakarta(600), jakarta(700), jakarta(800))

/** Literata: notes, for reading. */
val Literata = FontFamily(literata(400), literata(600), literata(700))

private val Base = Typography()

private fun TextStyle.ui(weight: Int, size: Int? = null, tracking: Double? = null) = copy(
    fontFamily = Jakarta,
    fontWeight = FontWeight(weight),
    fontSize = size?.sp ?: fontSize,
    letterSpacing = tracking?.em ?: letterSpacing,
)

private val VtodoTypography = Typography(
    displayLarge = Base.displayLarge.ui(800, tracking = -0.03),
    displayMedium = Base.displayMedium.ui(800, tracking = -0.03),
    displaySmall = Base.displaySmall.ui(800, tracking = -0.03),
    headlineLarge = Base.headlineLarge.ui(800, 34, -0.035),
    headlineMedium = Base.headlineMedium.ui(800, 28, -0.03),
    headlineSmall = Base.headlineSmall.ui(800, 24, -0.025),
    titleLarge = Base.titleLarge.ui(750, 20, -0.015),
    titleMedium = Base.titleMedium.ui(650, 16, 0.0),
    titleSmall = Base.titleSmall.ui(650, 14, 0.0),
    bodyLarge = Base.bodyLarge.ui(500, 16, 0.0),
    bodyMedium = Base.bodyMedium.ui(500, 14, 0.0),
    bodySmall = Base.bodySmall.ui(500, 12, 0.0),
    labelLarge = Base.labelLarge.ui(650, 14, 0.0),
    labelMedium = Base.labelMedium.ui(650, 12, 0.0),
    labelSmall = Base.labelSmall.ui(700, 11, 0.07),
)

/** Reading text: notes and comments. */
val NoteText = TextStyle(fontFamily = Literata, fontWeight = FontWeight(400), fontSize = 16.5.sp, lineHeight = 27.sp)

private val LocalVtodoColors = staticCompositionLocalOf { LightExtras }

object Vtodo {
    val colors: VtodoColors
        @Composable
        @ReadOnlyComposable
        get() = LocalVtodoColors.current
}

@Composable
fun VtodoTheme(content: @Composable () -> Unit) {
    val dark = isSystemInDarkTheme()
    CompositionLocalProvider(LocalVtodoColors provides if (dark) DarkExtras else LightExtras) {
        MaterialTheme(
            colorScheme = if (dark) DarkColors else LightColors,
            typography = VtodoTypography,
            content = content,
        )
    }
}
