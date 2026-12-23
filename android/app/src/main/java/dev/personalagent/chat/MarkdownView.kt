package dev.personalagent.chat

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.personalagent.ui.Body
import dev.personalagent.ui.Small
import dev.personalagent.ui.palette
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** Text that is there as a whole. */
@Composable
fun MarkdownText(text: String, modifier: Modifier = Modifier) {
    Blocks(remember(text) { Markdown.blocks(text) }, modifier)
}

/** Text that is still growing: read away from the screen's own thread, and only the block at
 * its end changes. */
@Composable
fun GrowingText(text: String, modifier: Modifier = Modifier) {
    val blocks by produceState(emptyList<Markdown.Block>(), text) {
        value = withContext(Dispatchers.Default) { Markdown.blocks(text) }
    }
    Blocks(blocks, modifier)
}

@Composable
private fun Blocks(blocks: List<Markdown.Block>, modifier: Modifier) {
    Column(modifier) {
        blocks.forEachIndexed { index, block ->
            val before = blocks.getOrNull(index - 1)
            val gap = when {
                before == null -> 0.dp
                block is Markdown.Block.Item && before is Markdown.Block.Item -> 4.dp
                block is Markdown.Block.Words && block.level > 0 -> 18.dp
                else -> 10.dp
            }
            Box(Modifier.padding(top = gap)) {
                when (block) {
                    is Markdown.Block.Words -> Words(block.text, block.level)
                    is Markdown.Block.Item -> Item(block.marker, block.text, block.depth)
                    is Markdown.Block.Quote -> Quote(block.text)
                    is Markdown.Block.Code -> Code(block.text)
                    is Markdown.Block.Table -> Table(block)
                    Markdown.Block.Line -> HorizontalDivider(Modifier.padding(vertical = 6.dp), color = palette.line)
                }
            }
        }
    }
}

// Each of these is left alone when its own text has not changed.

@Composable
private fun Words(text: AnnotatedString, level: Int) {
    val style = when (level) {
        0 -> Body
        1, 2 -> Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold)
        else -> Body.copy(fontWeight = FontWeight.SemiBold)
    }
    Text(text, style = style)
}

@Composable
private fun Item(marker: String, text: AnnotatedString, depth: Int) {
    Row(Modifier.padding(start = 16.dp * depth)) {
        Text(marker, style = Body, color = palette.soft, modifier = Modifier.widthIn(min = 18.dp).padding(end = 6.dp).alignByBaseline())
        Text(text, style = Body, modifier = Modifier.alignByBaseline())
    }
}

@Composable
private fun Quote(text: AnnotatedString) {
    Row(Modifier.height(IntrinsicSize.Min)) {
        Box(Modifier.width(2.dp).fillMaxHeight().background(palette.line))
        Text(text, style = Body, color = palette.soft, modifier = Modifier.padding(start = 12.dp))
    }
}

@Composable
private fun Code(text: String) {
    Box(
        Modifier.fillMaxWidth().border(1.dp, palette.line, RoundedCornerShape(10.dp))
            .horizontalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 10.dp),
    ) { Text(text, style = Small, fontFamily = FontFamily.Monospace) }
}

private val Head = Small.copy(fontWeight = FontWeight.SemiBold)
private val Gap = 14.dp
private val Narrowest = 64.dp

/** Widths for columns that would like [natural] widths, in [available] room: short columns keep
 * theirs and the long ones share the rest, none under [narrowest] unless it needs less. The sum
 * is more than [available] only when even that does not fit; the table then scrolls. */
fun columnWidths(natural: List<Int>, available: Int, narrowest: Int): List<Int> {
    val widths = natural.toMutableList()
    var open = natural.indices.toList()
    var room = available
    while (open.isNotEmpty()) {
        val share = room / open.size
        val short = open.filter { natural[it] <= share }
        if (short.isEmpty()) {
            open.forEach { widths[it] = minOf(natural[it], maxOf(share, narrowest)) }
            break
        }
        room -= short.sumOf { natural[it] }
        open = open - short.toSet()
    }
    return widths
}

@Composable
private fun Table(table: Markdown.Block.Table) {
    val measurer = rememberTextMeasurer()
    val density = LocalDensity.current
    BoxWithConstraints {
        val widths = remember(table, constraints.maxWidth, density) {
            with(density) {
                val natural = table.header.indices.map { column ->
                    val cells = table.rows.map { measurer.measure(it[column], Small).size.width }
                    // One more pixel, so that rounding never wraps a cell that fits.
                    (cells + measurer.measure(table.header[column], Head).size.width).max() + Gap.roundToPx() + 1
                }
                columnWidths(natural, constraints.maxWidth, Narrowest.roundToPx()).map { it.toDp() }
            }
        }
        val whole = widths.fold(0.dp) { sum, width -> sum + width }
        Column(Modifier.horizontalScroll(rememberScrollState()), verticalArrangement = Arrangement.Top) {
            (listOf(table.header) + table.rows).forEachIndexed { index, cells ->
                if (index > 0) HorizontalDivider(Modifier.width(whole), color = palette.line)
                Row(Modifier.padding(vertical = 7.dp)) {
                    cells.forEachIndexed { column, cell ->
                        Text(cell, style = if (index == 0) Head else Small, modifier = Modifier.width(widths[column]).padding(end = Gap).alignByBaseline())
                    }
                }
            }
        }
    }
}
