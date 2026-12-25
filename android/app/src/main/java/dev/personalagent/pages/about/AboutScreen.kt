package dev.personalagent.pages.about

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.personalagent.pages.At
import dev.personalagent.pages.On
import dev.personalagent.pages.Page
import dev.personalagent.pages.Ways
import dev.personalagent.pages.money.Overview
import dev.personalagent.pages.notes.NoteLine
import dev.personalagent.pages.notes.Sentence
import dev.personalagent.pages.plans.Example
import dev.personalagent.pages.plans.PlanLines
import dev.personalagent.pages.sides.toneOf
import dev.personalagent.pages.things.Things
import dev.personalagent.ui.Empty
import dev.personalagent.ui.Examples
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Lines
import dev.personalagent.ui.More
import dev.personalagent.ui.Part
import dev.personalagent.ui.Scroll
import dev.personalagent.ui.palette
import java.time.Instant
import java.time.ZoneId

// More of them are on their own page: the sides of life are to be in sight as well.
private const val PLANS = 2

/** Who the user is, as far as the assistant knows, and the sides of their life. [money] is read
 * by itself, so that nothing else waits for it. */
@Composable
fun AboutScreen(things: Things, money: Page.State<Overview>, now: Instant, zone: ZoneId, ways: Ways) = Scroll {
    val today = now.atZone(zone).toLocalDate()
    val (sides, known, plans) = things
    val many = known.all.size + known.days.size
    if (many == 0 && known.people.isEmpty()) {
        Empty("我还不太了解你", "聊天时说到的要紧事，我会记下来放到这里。可以从一句话开始：", examples = listOf("我妈妈的生日是3月8日", "最近想早点睡", "午饭 25"), ask = ways.ask)
    } else if (known.portrait.isNotEmpty()) {
        Portrait(known.portrait.map { it to toneOfAll(it, things) }) { ways.open(On.SENTENCES) }
    } else if (known.all.isNotEmpty()) {
        Part("刚记下的")
        Lines(known.all.take(3)) { NoteLine(it.note, today, ways, it.person?.name ?: sides.of(it.note.id)?.name) }
    }
    Part("计划")
    // The nearest first, as they come.
    PlanLines(plans.all.take(PLANS), plans, sides, ways)
    if (plans.all.isEmpty()) Examples(listOf(Example.MONEY, Example.HEALTH), Modifier.padding(horizontal = 16.dp), ways.ask)
    val more = Modifier.padding(start = 20.dp)
    if (plans.all.size > PLANS) More("全部计划 ${plans.all.size} 个", more) { ways.go(At.PLANS) }
    else if (plans.all.isNotEmpty() || plans.ended.isNotEmpty()) More(if (plans.all.isEmpty()) "结束的计划" else "全部计划", more) { ways.go(At.PLANS) }
    Column(Modifier.padding(top = 12.dp)) {
        // What the user made is what they are busy with.
        sides.all.filter { it.own }.forEach { SideCard(it, things, now, zone, ways) }
        MoneyCard(money, today, ways)
        PeopleCard(known, today, ways)
        sides.all.filter { !it.own && it.key != "money" }.forEach { SideCard(it, things, now, zone, ways) }
        Another { ways.open(On.NEW_SIDE) }
    }
    if (many > 0) More("全部记忆 $many 条", more) { ways.go(At.MEMORY) }
}

/** The colour of the side of life all its notes are about, if it is one. */
@Composable
private fun toneOfAll(sentence: Sentence, things: Things): Color? = sentence.notes.map { id ->
    toneOf(things.sides.of(id)) ?: palette.people.takeIf { things.known.find(id)?.person != null }
}.distinct().singleOrNull()

/** All of it is one thing to touch: single sentences would be too thin for a finger. */
@Composable
private fun Portrait(sentences: List<Pair<Sentence, Color?>>, open: () -> Unit) {
    val text = buildAnnotatedString {
        sentences.forEachIndexed { n, (sentence) ->
            if (n > 0) append(" ")
            append(sentence.text)
        }
    }
    // Where each begins and ends, and its colour.
    val soft = palette.soft
    val spans = sentences.runningFold(0 to -1) { (_, end), (sentence) -> (end + 1) to (end + 1 + sentence.text.length) }.drop(1)
        .zip(sentences.map { (it.second ?: soft).copy(alpha = 0.5f) })
    var laid by remember { mutableStateOf<TextLayoutResult?>(null) }
    Column(Modifier.padding(horizontal = 12.dp).fillMaxWidth().clip(RoundedCornerShape(12.dp)).clickable(onClickLabel = "看我是从哪里知道的", onClick = open).padding(8.dp)) {
        Text(
            text, fontSize = 19.sp, lineHeight = 34.sp, onTextLayout = { laid = it },
            modifier = Modifier.drawBehind {
                val at = laid?.takeIf { it.layoutInput.text == text } ?: return@drawBehind
                for ((span, color) in spans) {
                    val (start, end) = span
                    if (start >= end) continue
                    for (line in at.getLineForOffset(start)..at.getLineForOffset(end - 1)) {
                        val from = at.getHorizontalPosition(maxOf(start, at.getLineStart(line)), true)
                        val to = if (end >= at.getLineEnd(line)) at.getLineRight(line) else at.getHorizontalPosition(end, true)
                        val y = at.getLineBaseline(line) + 7.sp.toPx()
                        drawLine(color, Offset(from, y), Offset(to, y), 1.5.dp.toPx())
                    }
                }
            },
        )
        Faint("点一下，看我是从哪里知道的", Modifier.padding(top = 4.dp))
    }
}

@Composable
private fun Another(open: () -> Unit) {
    val line = palette.soft.copy(alpha = 0.45f)
    Column(
        Modifier.padding(horizontal = 16.dp, vertical = 6.dp).fillMaxWidth().clip(RoundedCornerShape(16.dp)).clickable(onClick = open)
            .drawBehind {
                val dashes = PathEffect.dashPathEffect(floatArrayOf(4.dp.toPx(), 4.dp.toPx()))
                drawRoundRect(line, cornerRadius = CornerRadius(16.dp.toPx()), style = Stroke(1.5.dp.toPx(), pathEffect = dashes))
            }.padding(horizontal = 18.dp, vertical = 14.dp),
    ) {
        Row {
            Text("+", Modifier.padding(end = 10.dp).clearAndSetSemantics {}, color = palette.accent, fontWeight = FontWeight.SemiBold)
            Text("新建一块", fontWeight = FontWeight.SemiBold)
        }
        Faint("比如装修、考驾照，有关的会自己放进来")
    }
}
