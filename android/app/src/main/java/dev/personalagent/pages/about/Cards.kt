package dev.personalagent.pages.about

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import dev.personalagent.R
import dev.personalagent.core.yuan
import dev.personalagent.pages.At
import dev.personalagent.pages.Page
import dev.personalagent.pages.Ways
import dev.personalagent.pages.money.Bars
import dev.personalagent.pages.money.Overview
import dev.personalagent.pages.money.comparing
import dev.personalagent.pages.money.thisOr
import dev.personalagent.pages.notes.Known
import dev.personalagent.pages.sides.Side
import dev.personalagent.pages.sides.Sign
import dev.personalagent.pages.sides.toneOf
import dev.personalagent.pages.things.Things
import dev.personalagent.ui.Big
import dev.personalagent.ui.Card
import dev.personalagent.ui.Days
import dev.personalagent.ui.Faint
import dev.personalagent.ui.More
import dev.personalagent.ui.palette
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.temporal.ChronoUnit

private const val FEW = 3

/** One side of the user's life in short. All of it leads to its page. */
@Composable
private fun Area(name: String, tone: Color, sign: @Composable () -> Unit, open: () -> Unit, content: @Composable () -> Unit) = Card(open) {
    Row(Modifier.fillMaxWidth().padding(bottom = 10.dp), Arrangement.spacedBy(9.dp), Alignment.CenterVertically) {
        sign()
        Text(name, Modifier.weight(1f).semantics { heading() }, color = tone, fontWeight = FontWeight.SemiBold)
        Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, Modifier.size(20.dp), palette.soft)
    }
    content()
}

@Composable
private fun <T> Facts(all: List<T>, fact: @Composable (T) -> Unit) = all.forEachIndexed { n, one ->
    if (n > 0) HorizontalDivider(Modifier.padding(vertical = 8.dp), color = palette.line)
    fact(one)
}

@Composable
private fun Fact(text: String, more: String? = null) = Column {
    Text(text, maxLines = 2, overflow = TextOverflow.Ellipsis)
    if (!more.isNullOrBlank()) Faint(more)
}

@Composable
fun SideCard(side: Side, things: Things, now: Instant, zone: ZoneId, ways: Ways) =
    Area(side.name, toneOf(side) ?: palette.ink, { Sign(side) }, { ways.go(At.side(side.key)) }) {
        val notes = things.notes(side.key)
        val plans = things.plans(side.key)
        val due = things.reminders(side.key)
        // What is next, what is known, and where that leaves room, what is planned.
        val next = due.filter { it.next != null }.minByOrNull { it.next!! }?.let { it.text to Days.moment(it.next!!, now, zone) }
        val facts = notes.filter { it.note.holds(now.atZone(zone).toLocalDate()) }.take(FEW - listOfNotNull(next).size).map { it.note.text to null }
        val room = plans.take(FEW - listOfNotNull(next).size - facts.size).map { it.name to it.figure.ifEmpty { it.says } }
        val shown = listOfNotNull(next) + facts + room
        Facts(shown) { (text, more) -> Fact(text, more) }
        fun count(all: Int, some: Int, unit: String) = if (all > some) (if (some > 0) "还有 " else "") + "${all - some} $unit" else null
        val more = listOfNotNull(
            count(plans.size, room.size, "个计划"), count(due.size, listOfNotNull(next).size, "个提醒"),
            count(notes.size, facts.size, if (facts.isEmpty()) "条记着的事" else "条"),
        )
        when {
            more.isNotEmpty() -> Faint(more.joinToString(" · "), if (shown.isEmpty()) Modifier else Modifier.padding(top = 8.dp))
            shown.isNotEmpty() -> Unit
            side.looking -> Faint("正在找有关的事…")
            side.own -> Faint("还没有东西")
            else -> Fact("还没有记下什么", if (side.key == "health") "说到睡眠、运动、过敏这些，会自己放到这里" else "聊天时说到有关的事，会自己放到这里")
        }
    }

@Composable
fun MoneyCard(state: Page.State<Overview>, today: LocalDate, ways: Ways) =
    Area("财务", palette.money, { Icon(painterResource(R.drawable.ic_money), null, Modifier.size(24.dp), palette.money) }, { ways.go(At.MONEY) }) {
        val all = state.value
        val month = all?.month
        when {
            // Not to be taken for an empty book.
            all == null -> Faint(state.problem ?: "正在读…")
            month == null -> Fact("还没有记过账", "在对话里说“午饭 25”就行")
            else -> {
                Big(yuan(month.spent))
                Faint("${thisOr(month.month, today)}花掉的")
                comparing(month, today).firstOrNull()?.let { Faint(it) }
                Bars(month.categories, Modifier.padding(top = 10.dp), few = FEW)
            }
        }
        val (owed, had) = all?.places.orEmpty().partition { it.owed }.let { (owed, had) -> owed.sumOf { it.cents } to had.sumOf { it.cents } }
        if (!all?.places.isNullOrEmpty()) {
            Faint("现在有 ${yuan(had)} 元" + if (owed > 0) " · 欠 ${yuan(owed)} 元" else "", Modifier.padding(top = 8.dp))
        }
        if (all != null) state.problem?.let { Faint("可能不是最新的：$it") }
        if (month != null) More("账目") { ways.go(At.BOOK) }
    }

@Composable
fun PeopleCard(known: Known, today: LocalDate, ways: Ways) {
    val first = known.inOrder.firstOrNull()
    Area("身边的人", palette.people, { Icon(painterResource(R.drawable.ic_people), null, Modifier.size(24.dp), palette.people) }, { ways.go(At.PEOPLE) }) {
        if (first == null) return@Area Fact("还没有记下谁", "说到家人朋友、谁的生日，会记到这里，到了那天提醒你")
        val day = first.days.firstOrNull()
        if (day != null) {
            val left = ChronoUnit.DAYS.between(today, day.next)
            val near = mapOf(0L to "今天", 1L to "明天", 2L to "后天")[left]
            Big(near ?: "$left", (if (near == null) "天后" else "") + "是${first.name}的${day.what}")
            Faint(day.date, Modifier.padding(bottom = 10.dp))
        }
        val facts = known.inOrder.mapNotNull { person ->
            (person.notes.firstOrNull { it.holds(today) }?.text ?: person.relation)?.let { person.name to it }
        }
        Facts(facts.take(if (day == null) FEW else 2)) { (name, text) ->
            Text(
                buildAnnotatedString {
                    withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { append(name) }
                    append("  $text")
                },
                maxLines = 2, overflow = TextOverflow.Ellipsis,
            )
        }
    }
}
