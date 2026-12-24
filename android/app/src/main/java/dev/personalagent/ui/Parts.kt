package dev.personalagent.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.displayCutout
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalAccessibilityManager
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay

/** What a page says at its foot for a while: a receipt that can be taken back, or what went
 * wrong. */
data class Said(val text: String, val receipt: Receipt? = null, val problem: Boolean = false)

/** The frame of every page: its name, how the connection is when that is worth saying, and what
 * was just done. */
@Composable
fun Frame(
    title: String,
    connection: String? = null,
    back: (() -> Unit)? = null,
    actions: @Composable RowScope.() -> Unit = {},
    said: Said? = null,
    undo: (Receipt) -> Unit = {},
    heard: () -> Unit = {},
    content: @Composable BoxScope.() -> Unit,
) {
    Column(
        Modifier.fillMaxSize().background(palette.paper).statusBarsPadding()
            .windowInsetsPadding(WindowInsets.displayCutout.only(WindowInsetsSides.Horizontal)),
    ) {
        Row(
            Modifier.fillMaxWidth().heightIn(min = 56.dp).padding(start = if (back == null) 20.dp else 4.dp, end = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (back != null) IconButton(onClick = back) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回") }
            Column(Modifier.weight(1f)) {
                Text(title, fontSize = 20.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.semantics { heading() })
                if (connection != null) Text(connection, style = Tiny, color = palette.soft)
            }
            actions()
        }
        Box(Modifier.weight(1f).fillMaxWidth()) {
            content()
            if (said != null) Foot(said, undo, heard, Modifier.align(Alignment.BottomCenter))
        }
    }
}

@Composable
private fun Foot(said: Said, undo: (Receipt) -> Unit, heard: () -> Unit, modifier: Modifier) {
    val access = LocalAccessibilityManager.current
    LaunchedEffect(said) {
        val usual = if (said.receipt != null) 8_000L else 5_000L
        // Longer for those who hear it, or need time to reach it.
        delay(access?.calculateRecommendedTimeoutMillis(usual, containsText = true, containsControls = said.receipt != null) ?: usual)
        heard()
    }
    Row(
        modifier.padding(12.dp).fillMaxWidth().background(palette.ink, RoundedCornerShape(12.dp))
            .padding(start = 16.dp, end = 6.dp).heightIn(min = 48.dp).semantics { liveRegion = LiveRegionMode.Polite },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(said.text, style = Small, color = palette.paper, modifier = Modifier.weight(1f).padding(vertical = 10.dp))
        said.receipt?.takeIf { it.canUndo }?.let { receipt ->
            TextButton(onClick = { undo(receipt) }) { Text("撤销", color = palette.bubble.takeIf { !palette.dark } ?: palette.paper) }
        }
    }
}

/** The name of a part of a page. */
@Composable
fun Part(text: String, modifier: Modifier = Modifier) = Text(
    text,
    style = Small,
    color = palette.soft,
    modifier = modifier.padding(start = 20.dp, end = 20.dp, top = 22.dp, bottom = 6.dp).semantics { heading() },
)

/** One line of a list, as high as a finger needs. */
@Composable
fun Line(onClick: (() -> Unit)? = null, modifier: Modifier = Modifier, content: @Composable RowScope.() -> Unit) = Row(
    modifier.then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)
        .fillMaxWidth().heightIn(min = 52.dp).padding(horizontal = 16.dp, vertical = 10.dp),
    verticalAlignment = Alignment.CenterVertically,
    horizontalArrangement = Arrangement.spacedBy(12.dp),
    content = content,
)

/** One of the lines that make a list: white, round at the ends, with a hairline between. */
@Composable
fun Nth(n: Int, of: Int, content: @Composable () -> Unit) {
    val (top, foot) = listOf(n == 0, n == of - 1).map { if (it) 14.dp else 0.dp }
    Column(Modifier.padding(horizontal = 16.dp).clip(RoundedCornerShape(top, top, foot, foot)).background(palette.field)) {
        if (n > 0) HorizontalDivider(Modifier.padding(start = 16.dp), color = palette.line)
        content()
    }
}

@Composable
fun <T> Lines(all: List<T>, line: @Composable (T) -> Unit) = Column {
    all.forEachIndexed { n, one -> Nth(n, all.size) { line(one) } }
}

fun <T> LazyListScope.lines(all: List<T>, key: (T) -> Any, line: @Composable (T) -> Unit) =
    itemsIndexed(all, key = { _, one -> key(one) }) { n, one -> Nth(n, all.size) { line(one) } }

/** A page that is read from the top to the end. The last of it is not hidden by what is said at
 * the foot. */
@Composable
fun Scroll(content: @Composable ColumnScope.() -> Unit) =
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(top = 4.dp, bottom = 72.dp), content = content)

/** A white surface with something on it. */
@Composable
fun Card(onClick: (() -> Unit)? = null, content: @Composable ColumnScope.() -> Unit) = Column(
    Modifier.padding(horizontal = 16.dp, vertical = 6.dp).fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(palette.field)
        .then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)
        .padding(horizontal = 18.dp, vertical = 16.dp),
    content = content,
)

/** As wide as if there were so much less room kept free on both sides. */
fun Modifier.bleed(by: Dp) = layout { inner, room ->
    val more = by.roundToPx()
    val placed = inner.measure(room.copy(minWidth = if (room.minWidth > 0) room.minWidth + 2 * more else 0, maxWidth = room.maxWidth + 2 * more))
    layout(placed.width - 2 * more, placed.height) { placed.place(-more, 0) }
}

/** For a quiet button that stands below words and is to begin where they do. */
val Flush = Modifier.offset(x = (-12).dp)

@Composable
fun Faint(text: String, modifier: Modifier = Modifier) = Text(text, modifier, style = Small, color = palette.soft)

/** Leads to where there is more. */
@Composable
fun More(text: String, modifier: Modifier = Modifier, onClick: () -> Unit) = Row(
    modifier.clip(RoundedCornerShape(8.dp)).clickable(onClick = onClick).heightIn(min = 44.dp),
    verticalAlignment = Alignment.CenterVertically,
) {
    Text(text, color = palette.accent)
    Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, Modifier.size(20.dp), palette.accent)
}

/** The number a part of a page is about, and what it counts. */
@Composable
fun Big(number: String, unit: String = "元", size: Int = 28, modifier: Modifier = Modifier) = Text(
    buildAnnotatedString {
        append(number)
        withStyle(SpanStyle(fontSize = 15.sp, fontWeight = FontWeight.Normal)) { append(" $unit") }
    },
    modifier, fontSize = size.sp, lineHeight = (size * 1.3).sp, fontWeight = FontWeight.SemiBold,
)

/** One of several that can be chosen. */
@Composable
fun Choice(text: String, chosen: Boolean, choose: () -> Unit) = Box(
    Modifier.clip(RoundedCornerShape(10.dp)).background(if (chosen) palette.accent else palette.field)
        .border(1.dp, if (chosen) palette.accent else palette.line, RoundedCornerShape(10.dp))
        .selectable(chosen, role = Role.RadioButton, onClick = choose)
        .heightIn(min = 40.dp).padding(horizontal = 13.dp),
    Alignment.Center,
) { Text(text, style = Small, color = if (chosen) palette.onAccent else palette.ink) }

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun Choices(modifier: Modifier = Modifier, content: @Composable () -> Unit) =
    FlowRow(modifier, Arrangement.spacedBy(8.dp), Arrangement.spacedBy(8.dp)) { content() }

/** What one could say: a touch puts it into the message box. */
@Composable
fun Examples(all: List<String>, modifier: Modifier = Modifier, ask: (String) -> Unit) = Choices(modifier) {
    all.forEach { one ->
        Box(
            Modifier.clip(RoundedCornerShape(20.dp)).background(palette.bubble).clickable { ask(one) }
                .heightIn(min = 40.dp).padding(horizontal = 14.dp),
            Alignment.Center,
        ) { Text(one, style = Small) }
    }
}

@Composable
fun Field(value: String, set: (String) -> Unit, label: String, modifier: Modifier = Modifier, most: Int = 60, wrong: Boolean = false, number: Boolean = false, enabled: Boolean = true) =
    OutlinedTextField(
        value, { set(it.take(most)) }, modifier.fillMaxWidth(), label = { Text(label) }, singleLine = true, isError = wrong, enabled = enabled,
        keyboardOptions = if (number) KeyboardOptions(keyboardType = KeyboardType.Decimal) else KeyboardOptions.Default,
        shape = RoundedCornerShape(12.dp),
    )

/** What it is, and under it what else there is to say of it. */
@Composable
fun RowScope.Two(text: String, more: String?, color: Color = palette.ink) {
    Column(Modifier.weight(1f)) {
        Text(text, color = color)
        if (!more.isNullOrBlank()) Text(more, style = Small, color = palette.soft)
    }
}

/** In the middle of a page with nothing on it. */
@Composable
fun BoxScope.Nothing(text: String, more: String? = null) = Empty(text, more, Modifier.align(Alignment.Center))

/** Nothing there yet: how it comes to be there. */
@Composable
fun Empty(text: String, more: String? = null, modifier: Modifier = Modifier, examples: List<String> = emptyList(), ask: (String) -> Unit = {}) = Column(
    modifier.padding(horizontal = 36.dp, vertical = 24.dp).widthIn(max = 420.dp).fillMaxWidth(),
    horizontalAlignment = Alignment.CenterHorizontally,
    verticalArrangement = Arrangement.spacedBy(6.dp),
) {
    Text(text, fontWeight = FontWeight.Medium, textAlign = TextAlign.Center)
    if (more != null) Text(more, style = Small, color = palette.soft, textAlign = TextAlign.Center)
    if (examples.isNotEmpty()) Examples(examples, Modifier.padding(top = 8.dp), ask)
}

/** Something across the page that asks to be looked at. */
@Composable
fun Notice(text: String, action: String? = null, onClick: () -> Unit = {}) {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp).background(palette.bubble, RoundedCornerShape(12.dp))
            .padding(start = 14.dp, end = 4.dp).heightIn(min = 44.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(text, style = Small, modifier = Modifier.weight(1f).padding(vertical = 8.dp))
        if (action != null) TextButton(onClick = onClick) { Text(action) }
    }
}

@Composable
fun Wide(text: String, enabled: Boolean = true, onClick: () -> Unit) =
    Button(onClick, Modifier.fillMaxWidth().heightIn(min = 48.dp), enabled, shape = RoundedCornerShape(12.dp)) { Text(text) }

@Composable
fun Quiet(text: String, color: Color = palette.accent, enabled: Boolean = true, modifier: Modifier = Modifier, onClick: () -> Unit) =
    TextButton(onClick, modifier, enabled) { Text(text, color = if (enabled) color else palette.soft, maxLines = 1, overflow = TextOverflow.Ellipsis) }
