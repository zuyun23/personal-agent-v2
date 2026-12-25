package dev.personalagent.pages.money

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.personalagent.core.cents
import dev.personalagent.core.yuan
import dev.personalagent.pages.At
import dev.personalagent.pages.On
import dev.personalagent.pages.Ways
import dev.personalagent.pages.notes.NotesPart
import dev.personalagent.pages.plans.Example
import dev.personalagent.pages.plans.PlanLines
import dev.personalagent.pages.reminders.Reminder
import dev.personalagent.pages.reminders.RemindersPart
import dev.personalagent.pages.things.Things
import dev.personalagent.ui.Act
import dev.personalagent.ui.Big
import dev.personalagent.ui.Card
import dev.personalagent.ui.Days
import dev.personalagent.ui.Empty
import dev.personalagent.ui.Examples
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Field
import dev.personalagent.ui.Flush
import dev.personalagent.ui.Line
import dev.personalagent.ui.Lines
import dev.personalagent.ui.More
import dev.personalagent.ui.Palette
import dev.personalagent.ui.Part
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Scroll
import dev.personalagent.ui.Small
import dev.personalagent.ui.Two
import dev.personalagent.ui.Wide
import dev.personalagent.ui.bleed
import dev.personalagent.ui.palette
import kotlin.math.abs
import kotlin.math.roundToLong
import java.time.Instant
import java.time.LocalDate
import java.time.YearMonth
import java.time.ZoneId
import java.time.temporal.ChronoUnit

// After so many days a balance may well be another.
private const val OLD = 30L

// Fewer do not make a line.
private const val SOME_DAYS = 7

// So many of the months fit beside each other.
private const val FEW = 6

/** How money stands: what there is, this month, and the months side by side. [look] opens the
 * book at a month, and at one category. [findings] may come later, or not at all. */
@Composable
fun OverviewScreen(all: Overview, things: Things, now: Instant, zone: ZoneId, look: (Looking) -> Unit, tick: (Reminder) -> Unit, ways: Ways, findings: Findings? = null, turn: (Boolean) -> Unit = {}) = Scroll {
    val today = now.atZone(zone).toLocalDate()
    MoneyTabs(At.MONEY, ways)
    if (all.month == null && all.places.isEmpty()) {
        Empty(
            "还没有记过账", "说一句就行。以前的账单在网页上导入，以后的付款可以自动记，在设置里打开。",
            examples = listOf("午饭 25", "工资到账 9000", "招商卡里有 32000"), ask = ways.ask,
        )
    } else {
        Figures(all, today, ways)
    }
    Saving(things, ways)
    all.month?.let { ThisMonth(it, today, look) }
    SideBySide(all, today, look)
    findings?.let { FindingsPart(it, ways, turn) }
    RemindersPart(things.reminders("money"), now, zone, tick, ways)
    NotesPart(things.notes("money"), today, ways)
}

// ---- The figures ----

private class Figure(val name: String, val open: (() -> Unit)? = null, val content: @Composable ColumnScope.() -> Unit)

@Composable
private fun Figures(all: Overview, today: LocalDate, ways: Ways) {
    val figures = listOfNotNull(
        there("现在有", all.places.filter { !it.owed }, today, ways),
        there("欠着", all.places.filter { it.owed }, today, ways),
        Figure("现在有多少") {
            Faint("说一句就会记在这里")
            Examples(listOf("招商卡里有 32000"), Modifier.padding(top = 6.dp), ways.ask)
        }.takeIf { all.places.isEmpty() },
        all.month?.let { month ->
            Figure("${thisOr(month.month, today)}花掉") {
                Big(yuan(month.spent), size = 23)
                comparing(month, today).forEach { Faint(it) }
            }
        },
        all.usual?.let { left(it, today, ways) },
    )
    // Large letters need the whole width.
    val beside = if (LocalDensity.current.fontScale < 1.3f) 2 else 1
    Column(Modifier.padding(horizontal = 16.dp, vertical = 6.dp), Arrangement.spacedBy(12.dp)) {
        figures.chunked(beside).forEach { row ->
            Row(Modifier.height(IntrinsicSize.Min), Arrangement.spacedBy(12.dp)) {
                row.forEach { one ->
                    Column(
                        Modifier.weight(1f).fillMaxHeight().clip(RoundedCornerShape(16.dp)).background(palette.field)
                            .then(one.open?.let { Modifier.clickable(onClick = it) } ?: Modifier).padding(14.dp),
                    ) {
                        Faint(one.name)
                        one.content(this)
                    }
                }
                if (row.size < beside && figures.size > 1) Spacer(Modifier.weight(1f))
            }
        }
    }
}

private fun there(name: String, some: List<Balance>, today: LocalDate, ways: Ways): Figure? {
    val oldest = some.minOfOrNull { it.day } ?: return null
    val old = ChronoUnit.DAYS.between(oldest, today) > OLD
    return Figure(name, { ways.open(On.BALANCES) }) {
        Big(yuan(some.sumOf { it.cents }), size = 23)
        Faint(Days.day(oldest, today) + "说的" + if (old) "，可能变了" else "")
    }
}

private fun left(usual: Usual, today: LocalDate, ways: Ways): Figure {
    val only = usual.months.singleOrNull()?.let { nameOf(it, today) }
    val by = if (only == null) "按${range(usual.months, today)}的账" else null
    val (earned, left) = usual.earned to usual.left
    if (earned == null || left == null) {
        return Figure(if (only != null) "${only}花掉" else "平均每月花") {
            Big(yuan(usual.spent), size = 23)
            Faint(listOfNotNull(by, "说了收入，就能看到剩多少").joinToString("。"))
            Examples(listOf("工资到账 9000"), Modifier.padding(top = 6.dp), ways.ask)
        }
    }
    return Figure((only ?: "平均每月") + if (left < 0) "多花" else "剩下") {
        Big(yuan(abs(left)), size = 23)
        Faint("收入 ${yuan(earned)}，花掉 ${yuan(usual.spent)}")
        if (by != null) Faint(by)
    }
}

/** What is counted in money, wherever it belongs. How much is left in a month stands right
 * above: what all of them take together is to be seen beside it. */
@Composable
private fun Saving(things: Things, ways: Ways) {
    val own = things.plans.all.filter { things.sides.places[it.id] == "money" || it.unit == "元" }
    Part("计划")
    if (own.isEmpty()) return Examples(listOf(Example.MONEY), Modifier.padding(horizontal = 16.dp), ways.ask)
    PlanLines(own, things.plans, things.sides, ways, here = "money")
    things.plans.together?.let { Faint(it, Modifier.padding(horizontal = 20.dp, vertical = 8.dp)) }
}

// ---- This month ----

@Composable
private fun ThisMonth(month: Going, today: LocalDate, look: (Looking) -> Unit) = Column(Modifier.padding(top = 14.dp)) {
    Card {
        val name = nameOf(month.month, today)
        Title(name)
        val known = maxOf(month.line.size, month.before?.size ?: 0)
        val worth = (month.line + month.before.orEmpty()).any { it > 0 } && (month.before != null || month.line.size >= SOME_DAYS)
        if (worth) {
            // Until somebody chooses another, the last one that is known, also tomorrow.
            var chosen by rememberSaveable(month.month) { mutableIntStateOf(0) }
            val day = if (chosen == 0) month.line.size.coerceAtLeast(1) else chosen.coerceAtMost(known)
            // Two lines always, or everything below would jump as the finger goes.
            Text(readout(month, day, today, palette), style = Small, color = palette.soft, minLines = 2)
            Course(month, day, heard(month, day, today)) { chosen = it }
        }
        Bars(month.categories, Modifier.padding(top = 14.dp)) { look(Looking(month.month, it)) }
        if (month.received > 0) Faint("收到 ${yuan(month.received)} 元，没说是什么钱，没有算作收入", Modifier.padding(top = 8.dp))
        if (month.waiting > 0) Faint("有 ${yuan(month.waiting)} 元可能记重了，没有算进去", Modifier.padding(top = 8.dp))
        More("${name}的账目") { look(Looking(month.month)) }
    }
}

/** How far each month had come by that day, without the cents. */
private fun until(month: Going, day: Int, today: LocalDate): List<Pair<String, Long>> =
    listOfNotNull(month.month to month.line, month.before?.let { month.month.minusMonths(1) to it })
        .filter { (_, sums) -> day <= sums.size }.map { (which, sums) -> nameOf(which, today) to (sums[day - 1] / 100.0).roundToLong() * 100 }

private fun readout(month: Going, day: Int, today: LocalDate, colors: Palette): AnnotatedString = buildAnnotatedString {
    append("到 $day 日")
    until(month, day, today).forEach { (name, sum) ->
        val now = name == nameOf(month.month, today)
        append("   ")
        withStyle(SpanStyle(if (now) colors.spent else colors.soft)) { append(if (now) "━\u00A0" else "╍\u00A0") }
        // Not broken between the number and its 月, as the rules for Chinese would allow.
        append(name.toList().joinToString("\u2060") + "\u00A0")
        withStyle(SpanStyle(colors.ink, fontWeight = FontWeight.SemiBold)) { append(yuan(sum)) }
    }
}

private fun heard(month: Going, day: Int, today: LocalDate) =
    "到${day}日，" + until(month, day, today).joinToString("，") { (name, sum) -> "${name}花了${yuan(sum)}元" }

// ---- The months side by side ----

@Composable
private fun SideBySide(all: Overview, today: LocalDate, look: (Looking) -> Unit) {
    if (all.months.count { it.entries > 0 } < 2) return
    val months = all.months.takeLast(FEW)
    val some = months.filter { it.entries > 0 }.ifEmpty { return }
    var chosen by rememberSaveable { mutableStateOf<String?>(null) }
    // What the one that is looked at has to say stands above.
    val at = some.firstOrNull { it.month.toString() == chosen } ?: some.lastOrNull { it.month != all.month?.month } ?: some.last()
    Column(Modifier.padding(top = 6.dp)) {
        Card {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Title("每月收支", Modifier.weight(1f))
                listOf(palette.spent to "支出", palette.earned to "收入").forEach { (color, words) ->
                    Box(Modifier.padding(start = 12.dp, end = 5.dp).width(10.dp).height(10.dp).background(color, RoundedCornerShape(2.dp)))
                    Faint(words)
                }
            }
            Columns(months, at.month, { aloud(it, today) }) { chosen = it.toString() }
            Text(
                buildAnnotatedString {
                    append(nameOf(at.month, today))
                    inFull(at).forEach { (words, sum) ->
                        append("   $words\u00A0")
                        withStyle(SpanStyle(palette.ink, fontWeight = FontWeight.SemiBold)) { append(yuan(sum)) }
                    }
                },
                Modifier.padding(top = 8.dp), style = Small, color = palette.soft,
            )
            at.reason?.let { Faint("$it，所以没有算进平均。" + if (at.fair) "" else "可以在网页上导入账单补上。") }
            More("${nameOf(at.month, today)}的账目") { look(Looking(at.month)) }
        }
    }
}

@Composable
private fun Title(text: String, modifier: Modifier = Modifier) = Text(text, modifier.semantics { heading() }, fontWeight = FontWeight.SemiBold)

fun thisOr(month: YearMonth, today: LocalDate): String = if (month == YearMonth.from(today)) "这个月" else nameOf(month, today)

/** What it went to, the most first. [look] hears of the one that is touched, [only] is chosen. */
@Composable
fun Bars(categories: List<Pair<String, Long>>, modifier: Modifier = Modifier, few: Int = Int.MAX_VALUE, only: String? = null, look: ((String) -> Unit)? = null) {
    val some = categories.filter { it.second > 0 }
    if (categories.size < 2 || some.isEmpty()) return
    val most = some.maxOf { it.second }
    // Four signs, however large the letters are.
    val names = with(LocalDensity.current) { 62.sp.toDp() }
    Column(modifier.bleed(8.dp)) {
        some.take(few).forEach { (name, cents) ->
            Row(
                Modifier.fillMaxWidth().clip(RoundedCornerShape(8.dp)).background(if (name == only) palette.line.copy(alpha = 0.45f) else Color.Transparent)
                    .then(if (look != null) Modifier.selectable(name == only, role = Role.Button) { look(name) }.heightIn(min = 40.dp) else Modifier)
                    .padding(horizontal = 8.dp, vertical = 3.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(name, Modifier.width(names), style = Small, color = palette.soft)
                Box(Modifier.weight(1f)) {
                    Box(Modifier.fillMaxWidth((cents.toFloat() / most).coerceAtLeast(0.01f)).height(8.dp).background(palette.spent, RoundedCornerShape(topEnd = 4.dp, bottomEnd = 4.dp)))
                }
                Text(yuan(cents), Modifier.padding(start = 12.dp), style = Small)
            }
        }
    }
}

// ---- What is where ----

/** Every place there is, each to be put right. New ones are told in the chat. */
@Composable
fun ColumnScope.BalancesSheet(all: Overview, today: LocalDate, ways: Ways) {
    Box(Modifier.bleed(16.dp)) {
        Lines(all.places) { place ->
            Line({ ways.open(On.BALANCE, place.id) }) {
                Two(place.name, Days.day(place.day, today) + "说的")
                Text((if (place.owed) "欠 " else "") + yuan(place.cents))
            }
        }
    }
    Faint("这些数是你说过的，花钱不会让它们自己变。多了一处，在对话里说一声。")
}

@Composable
fun ColumnScope.BalanceSheet(place: Balance, today: LocalDate, act: Act, change: suspend (Long) -> String?, drop: suspend () -> String?) {
    var typed by rememberSaveable { mutableStateOf(yuan(place.cents).replace(",", "")) }
    val now = cents(typed, least = 0)
    Faint(Days.day(place.day, today) + "说的")
    Field(typed, { typed = it }, if (place.owed) "现在欠多少元" else "现在有多少元", most = 12, wrong = now == null, number = true)
    Wide("保存", now != null && !act.busy) { act { change(now!!) } }
    Quiet("不用再记", palette.problem, !act.busy, Flush) { act(drop) }
}
