package dev.personalagent.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.LocalTextStyle
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.sp

/** The same colours as the web page (web/style.css). */
class Palette(
    val paper: Color,
    val ink: Color,
    val soft: Color,
    val line: Color,
    val bubble: Color,
    val field: Color,
    val accent: Color,
    val onAccent: Color,
    val problem: Color,
    val dark: Boolean,
)

private val Day = Palette(
    paper = Color(0xFFFBFAF7), ink = Color(0xFF23262A), soft = Color(0xFF6D7278), line = Color(0xFFE4E1D9),
    bubble = Color(0xFFE6EFE9), field = Color.White, accent = Color(0xFF2F6F5E), onAccent = Color.White,
    problem = Color(0xFFA2412C), dark = false,
)
private val Night = Palette(
    paper = Color(0xFF17191B), ink = Color(0xFFE5E4E0), soft = Color(0xFF9A9EA3), line = Color(0xFF303437),
    bubble = Color(0xFF25362F), field = Color(0xFF1F2224), accent = Color(0xFF7FC2AC), onAccent = Color(0xFF10201A),
    problem = Color(0xFFE59078), dark = true,
)

private val Current = staticCompositionLocalOf { Day }

val palette: Palette
    @Composable @ReadOnlyComposable
    get() = Current.current

/** What the pages are written in; smaller for what stands beside it. */
val Body = TextStyle(fontSize = 16.sp, lineHeight = 26.sp)
val Small = TextStyle(fontSize = 14.sp, lineHeight = 21.sp)
val Tiny = TextStyle(fontSize = 12.sp, lineHeight = 18.sp)

@Composable
fun Theme(dark: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    val colors = if (dark) Night else Day
    val scheme = with(colors) {
        (if (dark) darkColorScheme() else lightColorScheme()).copy(
            primary = accent, onPrimary = onAccent, primaryContainer = bubble, onPrimaryContainer = ink,
            secondary = accent, onSecondary = onAccent, secondaryContainer = bubble, onSecondaryContainer = ink,
            background = paper, onBackground = ink, surface = paper, onSurface = ink,
            surfaceVariant = bubble, onSurfaceVariant = soft, outline = line, outlineVariant = line,
            surfaceContainerLowest = paper, surfaceContainerLow = field, surfaceContainer = field,
            surfaceContainerHigh = field, surfaceContainerHighest = field, surfaceTint = Color.Transparent,
            error = problem, onError = onAccent, inverseSurface = ink, inverseOnSurface = paper, inversePrimary = accent,
        )
    }
    MaterialTheme(colorScheme = scheme) {
        CompositionLocalProvider(Current provides colors, LocalContentColor provides colors.ink, LocalTextStyle provides Body, content = content)
    }
}
