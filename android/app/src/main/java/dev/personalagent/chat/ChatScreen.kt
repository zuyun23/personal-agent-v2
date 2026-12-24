package dev.personalagent.chat

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.animateScrollBy
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import dev.personalagent.R
import dev.personalagent.ui.Body
import dev.personalagent.ui.Days
import dev.personalagent.ui.Notice
import dev.personalagent.ui.Nothing
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Receipt
import dev.personalagent.ui.Small
import dev.personalagent.ui.Tiny
import dev.personalagent.ui.palette
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.ZoneId

/** What is being written: kept while the app turns to another page. */
data class Draft(
    val text: String = "",
    val pictures: List<Chosen> = emptyList(),
    /** Counts how often the text was changed by something else than typing. */
    val given: Int = 0,
) {
    val empty: Boolean get() = text.isEmpty() && pictures.isEmpty()

    /** With another text, not typed in the field. */
    fun with(text: String, pictures: List<Chosen> = this.pictures) = Draft(text, pictures, given + 1)
}

class ChatActions(
    val write: (String) -> Unit = {},
    val send: () -> Unit = {},
    val unpick: (Chosen) -> Unit = {},
    val choosePictures: () -> Unit = {},
    val takePicture: () -> Unit = {},
    val older: () -> Unit = {},
    val retry: (Turn) -> Unit = {},
    val again: (Unsent) -> Unit = {},
    /** Back into the field, to be changed. */
    val edit: (Unsent) -> Unit = {},
    val undo: suspend (Receipt) -> String? = { null },
    val picture: suspend (Picture) -> ImageBitmap? = { null },
    val chosen: suspend (Chosen) -> ImageBitmap? = { null },
    val clock: () -> Long = { 0 },
)

@Composable
fun ChatScreen(state: Chat.State, unsent: List<Unsent>, draft: Draft, actions: ChatActions, notice: Pair<String, () -> Unit>? = null) {
    Column(Modifier.fillMaxSize()) {
        if (notice != null) Notice(notice.first, "打开", notice.second)
        state.problem?.let { Notice(it) }
        Box(Modifier.weight(1f).fillMaxWidth()) { Said(state, unsent, actions) }
        Composer(draft, actions)
    }
}

/** What was said, the newest at the foot. Laid out from the foot up, so that the page opens
 * there, and older messages above do not move what is being read. */
@Composable
private fun Said(state: Chat.State, unsent: List<Unsent>, actions: ChatActions) {
    val list = rememberLazyListState()
    val scope = rememberCoroutineScope()
    // The server has it already and the phone is just putting it away.
    val arrived = remember(state.messages) { state.messages.mapNotNull { it.clientId }.toSet() }
    val waiting = unsent.filter { it.id !in arrived }
    val messages = state.messages
    if (messages.isEmpty() && waiting.isEmpty()) {
        Box(Modifier.fillMaxSize()) {
            if (state.loaded) Nothing("想到什么就说什么", "问事情、记一笔、设个提醒，或者只是聊聊。说过的要紧事我会记住。")
        }
        return
    }
    val newest = waiting.lastOrNull()?.id ?: messages.lastOrNull()?.let { it.clientId ?: it.id }
    LaunchedEffect(newest) {
        // What the user says goes to the foot. An answer that was read while it was written
        // stays where it is.
        if (waiting.isNotEmpty() || messages.lastOrNull()?.mine == true) list.animateScrollToItem(0)
    }
    val away by remember { derivedStateOf { list.firstVisibleItemIndex > 0 || list.firstVisibleItemScrollOffset > 400 } }
    val atTop by remember { derivedStateOf { list.layoutInfo.visibleItemsInfo.lastOrNull()?.key == OLDER } }
    LaunchedEffect(atTop, state.loadingOlder, messages.firstOrNull()?.id) { if (atTop && !state.loadingOlder) actions.older() }
    val now = remember(state.messages) { Instant.now() }
    val zone = remember { ZoneId.systemDefault() }
    LazyColumn(
        Modifier.fillMaxSize(),
        list,
        PaddingValues(horizontal = 20.dp, vertical = 16.dp),
        reverseLayout = true,
        verticalArrangement = Arrangement.spacedBy(20.dp, Alignment.Bottom),
    ) {
        items(waiting.asReversed(), key = { it.id }) { NotSent(it, actions) }
        itemsIndexed(messages.asReversed(), key = { _, message -> message.clientId ?: message.id }) { index, message ->
            Column(Modifier.fillMaxWidth()) {
                Days.between(messages.getOrNull(messages.size - 2 - index)?.at, message.at, now, zone)?.let {
                    Text(it, Modifier.fillMaxWidth().padding(bottom = 14.dp), color = palette.soft, style = Tiny, textAlign = TextAlign.Center)
                }
                if (message.mine) Question(message, state.live[message.turn?.id], now, zone, actions) else Answer(message, actions)
            }
        }
        if (state.more) {
            item(key = OLDER) { Text("正在读更早的…", Modifier.fillMaxWidth(), color = palette.soft, style = Tiny, textAlign = TextAlign.Center) }
        }
    }
    if (away) {
        Box(Modifier.fillMaxSize().padding(bottom = 10.dp), contentAlignment = Alignment.BottomCenter) {
            Box(
                Modifier.size(40.dp).clip(CircleShape).background(palette.field).border(1.dp, palette.line, CircleShape)
                    .clickable { scope.launch { list.animateScrollToItem(0) } },
                contentAlignment = Alignment.Center,
            ) { Icon(Icons.Default.KeyboardArrowDown, "回到最新") }
        }
    }
}

private const val OLDER = "older"

@Composable
private fun Bubble(text: String, faint: Boolean = false) = Box(
    Modifier.widthIn(max = 320.dp).alpha(if (faint) 0.6f else 1f)
        .background(palette.bubble, RoundedCornerShape(18.dp, 18.dp, 4.dp, 18.dp)).padding(horizontal = 15.dp, vertical = 9.dp),
) { SelectionContainer { Text(text) } }

@Composable
private fun Question(message: Message, live: Live?, now: Instant, zone: ZoneId, actions: ChatActions) {
    Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.End) {
        Pictures(message.pictures, message.text.isNotEmpty()) { actions.picture(it) }
        if (message.text.isNotEmpty()) Bubble(message.text)
        Column(Modifier.fillMaxWidth()) {
            Receipts(message.receipts, actions)
            val turn = message.turn ?: return@Column
            if (turn.status == "failed") {
                Row(Modifier.align(Alignment.End), verticalAlignment = Alignment.CenterVertically) {
                    Text("没有完成：${whyFailed(turn, now, zone)}", Modifier.weight(1f, fill = false), style = Small, color = palette.problem)
                    Quiet("重试") { actions.retry(turn) }
                }
            } else if (!turn.over) {
                Working(live ?: Live(), live != null, actions)
            }
        }
    }
}

private val FAILURES = mapOf("model" to "模型一直没有回应", "refused" to "模型没有接受这次请求")

private fun whyFailed(turn: Turn, now: Instant, zone: ZoneId): String =
    turn.until?.let { "模型额度用完了，${Days.moment(it, now, zone)} 恢复" } ?: FAILURES[turn.error] ?: "服务器出了错"

/** An answer on its way: what is happening, for how long, what was done, and the text so far. */
@Composable
private fun Working(live: Live, followed: Boolean, actions: ChatActions) {
    var seconds by remember { mutableIntStateOf(0) }
    LaunchedEffect(live.since) {
        while (true) {
            seconds = ((actions.clock() - live.since) / 1000).toInt()
            delay(500)
        }
    }
    val breath = rememberInfiniteTransition(label = "dot").animateFloat(
        1f, 0.25f, infiniteRepeatable(tween(700, easing = LinearEasing), RepeatMode.Reverse), label = "dot",
    )
    Column(Modifier.fillMaxWidth().padding(top = 18.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            // Read while drawing: nothing is laid out anew for it.
            Box(
                Modifier.size(9.dp).graphicsLayer { alpha = breath.value }
                    .background(if (live.lost) palette.problem else palette.accent, CircleShape),
            )
            // Read aloud when it changes. The seconds are not.
            Text(
                if (live.lost) "连接断开，正在重连" else live.label,
                Modifier.padding(start = 9.dp).semantics { liveRegion = LiveRegionMode.Polite }, color = palette.soft, style = Small,
            )
            if (!live.lost && followed && seconds > 0) Text(" · ${Days.length(seconds)}", color = palette.soft, style = Small)
        }
        live.steps.forEach { StepLine(it, links = false) }
        if (live.text.isNotEmpty()) GrowingText(live.text, Modifier.padding(top = 12.dp))
    }
}

@Composable
private fun StepLine(step: Step, links: Boolean) {
    val uri = LocalUriHandler.current
    Row(Modifier.padding(top = 4.dp)) {
        Text(if (step.ok) "✓" else "✕", style = Small, color = if (step.ok) palette.accent else palette.problem, modifier = Modifier.widthIn(min = 18.dp))
        Column {
            val what = (if (step.ok) step.did else step.verb) + (step.about?.let { "：$it" } ?: "")
            Text(what + (step.note?.let { "（$it）" } ?: ""), style = Small, color = palette.soft)
            if (links) step.links.forEach { link ->
                Text(
                    link.title, maxLines = 1, overflow = TextOverflow.Ellipsis, style = Small, color = palette.accent,
                    modifier = Modifier.clickable { runCatching { uri.openUri(link.url) } }.padding(vertical = 5.dp),
                )
            }
        }
    }
}

@Composable
private fun Answer(message: Message, actions: ChatActions) {
    Column(Modifier.fillMaxWidth()) {
        message.title?.let { Text(it, Modifier.padding(bottom = 4.dp), color = palette.soft, style = Small) }
        if (message.steps.isNotEmpty()) Trail(message)
        SelectionContainer { MarkdownText(message.text) }
        Receipts(message.receipts, actions)
    }
}

/** The steps of an answer, folded into one line until it is touched. */
@Composable
private fun Trail(message: Message) {
    var open by rememberSaveable(message.id) { mutableStateOf(false) }
    val counts = message.steps.filter { it.ok }.groupingBy { it.did }.eachCount()
    val failed = message.steps.count { !it.ok }
    val parts = listOf("用时 ${Days.length(message.seconds)}") +
        counts.map { (did, n) -> if (n > 1) "$did $n 次" else did } + listOfNotNull("$failed 步没有成功".takeIf { failed > 0 })
    Column(Modifier.fillMaxWidth().padding(bottom = 6.dp)) {
        Text(
            parts.joinToString(" · ") + if (open) "  ▴" else "  ▾", style = Small, color = palette.soft,
            modifier = Modifier.clickable(onClickLabel = if (open) "收起" else "看过程") { open = !open }.padding(vertical = 6.dp),
        )
        if (open) message.steps.forEach { StepLine(it, links = true) }
    }
}

/** What was stored for the user, each with a way back. Written by the server, not the model. */
@Composable
private fun Receipts(receipts: List<Receipt>, actions: ChatActions) {
    if (receipts.isEmpty()) return
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxWidth().padding(top = 8.dp)) {
        receipts.forEach { receipt ->
            var problem by remember(receipt) { mutableStateOf<String?>(null) }
            var asking by remember(receipt) { mutableStateOf(false) }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    receipt.text + (problem?.let { "（$it）" } ?: ""), Modifier.weight(1f, fill = false), style = Small,
                    color = if (problem == null) palette.soft else palette.problem,
                    textDecoration = if (receipt.undone) TextDecoration.LineThrough else null,
                )
                if (receipt.undone) Text("已撤销", Modifier.padding(start = 8.dp), color = palette.soft, style = Small)
                if (receipt.canUndo) Quiet("撤销", enabled = !asking) {
                    asking = true
                    scope.launch {
                        problem = actions.undo(receipt)
                        asking = false
                    }
                }
            }
        }
    }
}

@Composable
private fun NotSent(one: Unsent, actions: ChatActions) {
    Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.End) {
        Pictures(one.pictures, one.text.isNotEmpty()) { actions.chosen(it) }
        if (one.text.isNotEmpty()) Bubble(one.text, faint = true)
        if (one.problem == null) {
            // Usually it is gone before anybody could read this.
            val slow by produceState(false, one.id) { delay(1500); value = true }
            if (slow) Text("还没发出去，连上后会自动发送", Modifier.padding(top = 4.dp), color = palette.soft, style = Small)
        } else {
            Text("没有发出去：${one.problem}", Modifier.padding(top = 4.dp), color = palette.problem, style = Small)
            Row {
                Quiet("修改") { actions.edit(one) }
                Quiet("再发一次") { actions.again(one) }
            }
        }
    }
}

// --- pictures ---

/** The pictures of a message; a touch shows one whole. */
@Composable
private fun <T : Any> Pictures(pictures: List<T>, wordsBelow: Boolean, draw: suspend (T) -> ImageBitmap?) {
    if (pictures.isEmpty()) return
    var whole by remember { mutableStateOf<ImageBitmap?>(null) }
    Column(Modifier.padding(bottom = if (wordsBelow) 6.dp else 0.dp), Arrangement.spacedBy(6.dp), Alignment.End) {
        pictures.chunked(2).forEach { row ->
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                row.forEach { picture ->
                    val bitmap by produceState<ImageBitmap?>(null, picture) { value = draw(picture) }
                    Box(
                        Modifier.size(if (pictures.size == 1) 200.dp else 130.dp).clip(RoundedCornerShape(14.dp)).background(palette.line)
                            .clickable(enabled = bitmap != null, onClickLabel = "看大图") { whole = bitmap },
                    ) {
                        // Of a long screenshot its top, where the title is.
                        bitmap?.let { Image(it, "发出的图片", Modifier.fillMaxSize(), Alignment.TopCenter, ContentScale.Crop) }
                    }
                }
            }
        }
    }
    whole?.let { bitmap ->
        Dialog({ whole = null }, DialogProperties(usePlatformDefaultWidth = false)) {
            Box(
                Modifier.fillMaxSize().background(Color.Black).clickable(onClickLabel = "关闭") { whole = null }.verticalScroll(rememberScrollState()),
                Alignment.Center,
            ) { Image(bitmap, "图片", Modifier.fillMaxWidth(), contentScale = ContentScale.FillWidth) }
        }
    }
}

// --- writing ---

const val MOST_PICTURES = 4
const val MOST_LETTERS = 8000

@Composable
private fun Composer(draft: Draft, actions: ChatActions) {
    // What is typed has to be back in the field before the next letter, so it is kept here too.
    var text by remember(draft.given) { mutableStateOf(draft.text) }
    val ready = text.isNotBlank() || draft.pictures.isNotEmpty()
    Column(Modifier.fillMaxWidth().padding(start = 6.dp, end = 12.dp, top = 6.dp, bottom = 10.dp)) {
        if (draft.pictures.isNotEmpty()) {
            Row(Modifier.padding(start = 8.dp, bottom = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                draft.pictures.forEach { chosen ->
                    val bitmap by produceState<ImageBitmap?>(null, chosen.id) { value = actions.chosen(chosen) }
                    Box(Modifier.size(72.dp).clip(RoundedCornerShape(12.dp)).background(palette.line)) {
                        bitmap?.let { Image(it, "要发的图片", Modifier.fillMaxSize(), Alignment.TopCenter, ContentScale.Crop) }
                        Box(Modifier.align(Alignment.TopEnd).size(36.dp).clickable { actions.unpick(chosen) }, Alignment.Center) {
                            Icon(Icons.Default.Close, "去掉这张", Modifier.size(20.dp).background(Color(0x99000000), CircleShape).padding(3.dp), Color.White)
                        }
                    }
                }
            }
        }
        Row(verticalAlignment = Alignment.Bottom) {
            AddPicture(draft.pictures.size < MOST_PICTURES, actions)
            Box(
                Modifier.weight(1f).heightIn(min = 46.dp).background(palette.field, RoundedCornerShape(16.dp))
                    .border(1.dp, palette.line, RoundedCornerShape(16.dp)).padding(horizontal = 14.dp, vertical = 10.dp),
                Alignment.CenterStart,
            ) {
                if (text.isEmpty()) Text("说点什么", color = palette.soft)
                BasicTextField(
                    text,
                    {
                        text = it.take(MOST_LETTERS)
                        actions.write(text)
                    },
                    Modifier.fillMaxWidth(),
                    textStyle = Body.copy(color = palette.ink), cursorBrush = SolidColor(palette.accent), maxLines = 7,
                )
            }
            Box(
                Modifier.padding(start = 8.dp).size(46.dp).clip(CircleShape).background(if (ready) palette.accent else palette.line)
                    .clickable(ready, onClick = actions.send),
                Alignment.Center,
            ) { Icon(painterResource(R.drawable.ic_send), "发送", Modifier.size(22.dp), if (ready) palette.onAccent else palette.soft) }
        }
    }
}

@Composable
private fun AddPicture(enabled: Boolean, actions: ChatActions) {
    var open by remember { mutableStateOf(false) }
    Box {
        IconButton({ open = true }, enabled = enabled) { Icon(Icons.Default.Add, "发图片", tint = if (enabled) palette.ink else palette.soft) }
        DropdownMenu(open, { open = false }) {
            DropdownMenuItem({ Text("从相册选") }, { open = false; actions.choosePictures() })
            DropdownMenuItem({ Text("拍照") }, { open = false; actions.takePicture() })
        }
    }
}
