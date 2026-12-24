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

/** The same colours as the web page (web/style.css): grey ground, white surfaces, hairlines.
 * Colour says what can be pressed, and which side of life something belongs to. */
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
    val money: Color,
    val health: Color,
    val people: Color,
    /** For what the user made, in turn. */
    val own: List<Color>,
    /** Only in charts, where the two stand side by side: checked for eyes that see few colours. */
    val spent: Color,
    val earned: Color,
    val dark: Boolean,
)

private val Day = Palette(
    paper = Color(0xFFF3F4F2), ink = Color(0xFF1D2321), soft = Color(0xFF5C6662), line = Color(0xFFE1E5E1),
    bubble = Color(0xFFE0ECE7), field = Color.White, accent = Color(0xFF1F6B57), onAccent = Color.White,
    problem = Color(0xFFA83A24), money = Color(0xFF2468AB), health = Color(0xFFBF4163), people = Color(0xFF8F5209),
    own = listOf(Color(0xFF6F4FB3), Color(0xFF66690F), Color(0xFF97408F)),
    spent = Color(0xFF2468AB), earned = Color(0xFF0F8A63), dark = false,
)
private val Night = Palette(
    paper = Color(0xFF121514), ink = Color(0xFFE6E9E7), soft = Color(0xFF98A19C), line = Color(0xFF2A302E),
    bubble = Color(0xFF1F332C), field = Color(0xFF1C201F), accent = Color(0xFF6FC3A8), onAccent = Color(0xFF0D1F19),
    problem = Color(0xFFEF9279), money = Color(0xFF7DB4EA), health = Color(0xFFEF8EA6), people = Color(0xFFE0A45A),
    own = listOf(Color(0xFFB7A0F2), Color(0xFFBFC25A), Color(0xFFDD95D6)),
    spent = Color(0xFF4F93D6), earned = Color(0xFF3AA57C), dark = true,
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
