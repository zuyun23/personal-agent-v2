package dev.personalagent.pages.money

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.ProgressBarRangeInfo
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.setProgress
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.TextMeasurer
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.personalagent.ui.Palette
import dev.personalagent.ui.Tiny
import dev.personalagent.ui.palette
import java.time.YearMonth
import java.util.Locale
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.pow
import kotlin.math.roundToInt

private val HEIGHT = 144.dp
private val LEFT = 44.dp

/** Up to where a picture goes: two even steps. */
class Scale(most: Long) {
    private val half = maxOf(most, 100) / 2.0
    private val ten = 10.0.pow(floor(log10(half)))
    val step: Double = ten * listOf(1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0).first { it * ten >= half }

    /** How high up, from 0 to 1. */
    fun share(cents: Long): Float = (maxOf(0, cents) / (2 * step)).toFloat()

    /** 500, 5,000, 1.5万: for the eye, not for the books. */
    fun words(steps: Int): String {
        val yuan = steps * step / 100
        fun short(number: Double, most: Int) = String.format(Locale.US, "%,.${most}f", number).let { if ('.' in it) it.trimEnd('0').trimEnd('.') else it }
        return if (yuan >= 10_000) short(yuan / 10_000, 2) + "万" else short(yuan, 1)
    }
}

/** The ground both pictures stand on. */
private fun DrawScope.lines(scale: Scale, words: TextMeasurer, colors: Palette) {
    val style = Tiny.copy(color = colors.soft, fontSize = 11.sp, lineHeight = 13.sp)
    for (n in 1..2) {
        val y = size.height * (1 - n / 2f)
        drawLine(colors.line, Offset(0f, y), Offset(size.width, y), 1.dp.toPx())
        val text = words.measure(scale.words(n), style)
        // Above its line; the topmost has no room there.
        drawText(text, topLeft = Offset(0f, if (n == 2) y + 2.dp.toPx() else y - text.size.height - 1.dp.toPx()))
    }
    drawLine(colors.soft, Offset(0f, size.height), Offset(size.width, size.height), 1.dp.toPx())
}

/** How two sums grew from day to day: this month's up to where it is known, and all of the one
 * before. A finger along it, or a touch, shows a [day]; up and down it still moves the page. */
@Composable
fun Course(going: Going, day: Int, heard: String, pick: (Int) -> Unit) {
    val colors = palette
    val words = rememberTextMeasurer()
    val before = going.before
    val last = maxOf(going.days, before?.size ?: 0)
    // Nobody can go where neither of them goes yet.
    val known = maxOf(going.line.size, before?.size ?: 0)
    val scale = Scale((going.line + before.orEmpty()).maxOrNull() ?: 0)
    val choose by rememberUpdatedState { n: Int -> pick(n.coerceIn(1, known)) }
    Column(Modifier.padding(top = 10.dp)) {
        Box(Modifier.fillMaxWidth().height(HEIGHT)) {
            Canvas(Modifier.matchParentSize()) { lines(scale, words, colors) }
            Canvas(
                Modifier.matchParentSize().padding(start = LEFT, end = 6.dp)
                    .pointerInput(last) {
                        fun at(x: Float) = (1 + x / size.width * (last - 1)).roundToInt()
                        detectHorizontalDragGestures({ choose(at(it.x)) }) { change, _ ->
                            change.consume()
                            choose(at(change.position.x))
                        }
                    }
                    .pointerInput(last) { detectTapGestures { choose((1 + it.x / size.width * (last - 1)).roundToInt()) } }
                    .semantics {
                        contentDescription = "每天花到多少"
                        stateDescription = heard
                        progressBarRangeInfo = ProgressBarRangeInfo(day.toFloat(), 1f..known.toFloat(), maxOf(0, known - 2))
                        setProgress { choose(it.roundToInt()); true }
                    },
            ) {
                fun x(n: Int) = size.width * (n - 1) / (last - 1)
                fun y(cents: Long) = size.height * (1 - scale.share(cents))
                fun line(sums: List<Long>, color: Color, dashed: Boolean) {
                    val path = Path()
                    sums.forEachIndexed { n, cents -> if (n == 0) path.moveTo(x(1), y(cents)) else path.lineTo(x(n + 1), y(cents)) }
                    val gaps = if (dashed) PathEffect.dashPathEffect(floatArrayOf(5.dp.toPx(), 4.dp.toPx())) else null
                    drawPath(path, color, style = Stroke(2.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round, pathEffect = gaps))
                }
                drawLine(colors.soft.copy(alpha = 0.5f), Offset(x(day), 0f), Offset(x(day), size.height), 1.dp.toPx())
                val both = listOfNotNull(before?.let { it to colors.soft.copy(alpha = 0.7f) }, going.line to colors.spent)
                both.forEach { (sums, color) -> line(sums, color, dashed = sums === before) }
                both.forEach { (sums, color) ->
                    sums.getOrNull(day - 1)?.let {
                        drawCircle(colors.field, 6.dp.toPx(), Offset(x(day), y(it)))
                        drawCircle(color.copy(alpha = 1f), 4.dp.toPx(), Offset(x(day), y(it)))
                    }
                }
            }
        }
        Row(Modifier.fillMaxWidth().padding(start = LEFT, top = 4.dp).clearAndSetSemantics {}, Arrangement.SpaceBetween) {
            listOf(1, ((1 + last) / 2.0).roundToInt(), last).forEach { Text("${it}日", style = Tiny, color = colors.soft) }
        }
    }
}

/** What was spent and earned, month by month. Each is as high as the whole picture to touch. */
@Composable
fun Columns(months: List<Sum>, chosen: YearMonth, said: (Sum) -> String, pick: (YearMonth) -> Unit) {
    val colors = palette
    val words = rememberTextMeasurer()
    val scale = Scale(months.maxOf { maxOf(it.spent, it.earned) })
    Box(Modifier.padding(top = 10.dp).fillMaxWidth()) {
        Canvas(Modifier.fillMaxWidth().height(HEIGHT)) { lines(scale, words, colors) }
        Row(Modifier.padding(start = LEFT)) {
            months.forEach { one ->
                Column(
                    Modifier.weight(1f).clip(RoundedCornerShape(8.dp)).background(if (one.month == chosen) colors.line.copy(alpha = 0.45f) else Color.Transparent)
                        .selectable(one.month == chosen, role = Role.RadioButton) { pick(one.month) }
                        .semantics { contentDescription = said(one) },
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    // Those that are not whole are pale.
                    Row(Modifier.height(HEIGHT).alpha(if (one.reason != null && !one.fair) 0.4f else 1f), Arrangement.spacedBy(2.dp), Alignment.Bottom) {
                        if (one.entries > 0) {
                            Rod(scale.share(one.spent), colors.spent)
                            Rod(scale.share(one.earned), colors.earned)
                        }
                    }
                    Text(
                        "${one.month.monthValue}月", Modifier.padding(vertical = 4.dp).clearAndSetSemantics {}, maxLines = 1, softWrap = false,
                        style = Tiny, color = if (one.month == chosen) colors.ink else colors.soft,
                    )
                }
            }
        }
    }
}

@Composable
private fun Rod(share: Float, color: Color) =
    Box(Modifier.width(12.dp).fillMaxHeight(share.coerceIn(0f, 1f)).background(color, RoundedCornerShape(topStart = 4.dp, topEnd = 4.dp)))
