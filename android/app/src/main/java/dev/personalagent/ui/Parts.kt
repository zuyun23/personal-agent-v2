package dev.personalagent.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.layout.displayCutout
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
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
    LaunchedEffect(said) {
        delay(if (said.receipt != null) 8_000 else 5_000)
        heard()
    }
    Row(
        modifier.padding(12.dp).fillMaxWidth().background(palette.ink, RoundedCornerShape(12.dp))
            .padding(start = 16.dp, end = 6.dp).heightIn(min = 48.dp),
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
fun Line(onClick: (() -> Unit)? = null, modifier: Modifier = Modifier, content: @Composable RowScope.() -> Unit) {
    Column(modifier.then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)) {
        Row(
            Modifier.fillMaxWidth().heightIn(min = 52.dp).padding(horizontal = 20.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            content = content,
        )
        HorizontalDivider(Modifier.padding(start = 20.dp), color = palette.line)
    }
}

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
fun BoxScope.Nothing(text: String, more: String? = null) {
    Column(
        Modifier.align(Alignment.Center).padding(horizontal = 36.dp).widthIn(max = 420.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Text(text, fontWeight = FontWeight.Medium)
        if (more != null) Text(more, style = Small, color = palette.soft, textAlign = androidx.compose.ui.text.style.TextAlign.Center)
    }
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

/** One thing opened up from the foot of the page. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun Sheet(close: () -> Unit, content: @Composable ColumnScope.() -> Unit) {
    ModalBottomSheet(onDismissRequest = close, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true), containerColor = palette.field) {
        SheetBody(content)
    }
}

@Composable
fun SheetBody(content: @Composable ColumnScope.() -> Unit) = Column(
    Modifier.fillMaxWidth().navigationBarsPadding().padding(start = 20.dp, end = 20.dp, bottom = 16.dp),
    verticalArrangement = Arrangement.spacedBy(12.dp),
    content = content,
)

@Composable
fun Wide(text: String, enabled: Boolean = true, onClick: () -> Unit) =
    Button(onClick, Modifier.fillMaxWidth().heightIn(min = 48.dp), enabled, shape = RoundedCornerShape(12.dp)) { Text(text) }

@Composable
fun Quiet(text: String, color: Color = palette.accent, enabled: Boolean = true, onClick: () -> Unit) =
    TextButton(onClick, enabled = enabled) { Text(text, color = if (enabled) color else palette.soft, maxLines = 1, overflow = TextOverflow.Ellipsis) }
