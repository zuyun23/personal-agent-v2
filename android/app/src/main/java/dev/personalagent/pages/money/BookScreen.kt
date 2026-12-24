package dev.personalagent.pages.money

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import dev.personalagent.core.cents
import dev.personalagent.core.json
import dev.personalagent.core.yuan
import dev.personalagent.pages.At
import dev.personalagent.pages.On
import dev.personalagent.pages.Ways
import dev.personalagent.ui.Act
import dev.personalagent.ui.Big
import dev.personalagent.ui.Card
import dev.personalagent.ui.Choice
import dev.personalagent.ui.Choices
import dev.personalagent.ui.Days
import dev.personalagent.ui.Empty
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Field
import dev.personalagent.ui.Flush
import dev.personalagent.ui.Line
import dev.personalagent.ui.Part
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Two
import dev.personalagent.ui.Wide
import dev.personalagent.ui.lines
import dev.personalagent.ui.palette
import dev.personalagent.ui.typed
import org.json.JSONObject
import java.time.LocalDate
import java.time.YearMonth

/** What the book shows: a month, and of that perhaps only one category. */
data class Looking(val month: YearMonth, val only: String? = null)

/** The two pages about money. */
@Composable
fun MoneyTabs(at: String, ways: Ways) = Choices(Modifier.padding(horizontal = 16.dp, vertical = 6.dp)) {
    Choice("总览", at == At.MONEY) { ways.go(At.MONEY) }
    Choice("账目", at == At.BOOK) { ways.go(At.BOOK) }
}

/** Which month it is, also while that one is still being read. */
@Composable
fun MonthRow(looking: Looking, today: LocalDate, look: (Looking) -> Unit) = Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
    val month = looking.month
    IconButton({ look(looking.copy(month = month.minusMonths(1))) }) { Icon(Icons.AutoMirrored.Filled.KeyboardArrowLeft, "上个月") }
    Text(nameOf(month, today), fontWeight = FontWeight.Medium)
    IconButton({ look(looking.copy(month = month.plusMonths(1))) }, enabled = month < YearMonth.from(today)) {
        Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, "下个月")
    }
}

@Composable
fun BookScreen(book: Month, only: String?, today: LocalDate, look: (Looking) -> Unit, ways: Ways) {
    if (book.entries.isEmpty()) {
        val now = book.month == YearMonth.from(today)
        return Box(Modifier.fillMaxSize()) {
            Empty(
                if (now) "这个月还没有记账" else "这个月没有账", "说一句就行。以前的账单在网页上导入，以后的付款可以自动记，在设置里打开。",
                Modifier.align(Alignment.Center), if (now) listOf("午饭 25", "工资到账 9000") else emptyList(), ways.ask,
            )
        }
    }
    val choose = { name: String? -> look(Looking(book.month, name.takeIf { it != only })) }
    val shown = book.entries.filter { only == null || it.countedAs == only }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 72.dp)) {
        item {
            Card {
                Big(yuan(book.spent))
                Faint("花掉的" + if (book.earned > 0) " · 收入 ${yuan(book.earned)} 元" else "")
                if (book.received > 0) Faint("收到 ${yuan(book.received)} 元，没说是什么钱")
                if (book.waiting > 0) Faint("有 ${yuan(book.waiting)} 元可能记重了，没有算进去")
                Bars(book.categories, Modifier.padding(top = 10.dp), only = only, look = choose)
            }
        }
        // Always with the way back to all of them, also when there is nothing in it this month.
        if (only != null) {
            item {
                Row(Modifier.padding(start = 20.dp, end = 8.dp, top = 10.dp), Arrangement.SpaceBetween, Alignment.CenterVertically) {
                    Text("只看$only", Modifier.weight(1f), fontWeight = FontWeight.Medium)
                    Quiet("看全部") { choose(only) }
                }
                if (shown.isEmpty()) Faint("这个月没有这一类的。", Modifier.padding(horizontal = 20.dp))
            }
        }
        shown.groupBy { it.day }.forEach { (day, entries) ->
            item(key = day.toString()) { Part(Days.day(day, today)) }
            lines(entries, { it.id }) { entry ->
                Line({ ways.open(On.ENTRY, entry.id) }) {
                    val more = when {
                        entry.maybe != null -> "可能和另一笔是同一笔，点开看看"
                        entry.kind == Kind.SPENT -> entry.category
                        else -> listOfNotNull(entry.kind.words, entry.category).joinToString("，")
                    }
                    Two(entry.name, more, if (entry.maybe == null) palette.ink else palette.soft)
                    Text((if (entry.kind.out) "" else "+") + yuan(entry.cents), color = if (entry.kind.out) palette.ink else palette.accent)
                }
            }
        }
    }
}

class EntryActions(
    val change: suspend (Entry, JSONObject) -> String? = { _, _ -> null },
    val sort: suspend (Entry, String) -> String? = { _, _ -> null },
    val remove: suspend (Entry) -> String? = { null },
    val merge: suspend (Entry, Entry) -> String? = { _, _ -> null },
)

/** One payment opened: what it was, what it cost, what it counts as. */
@Composable
fun ColumnScope.EntrySheet(entry: Entry, book: Month, today: LocalDate, act: Act, actions: EntryActions) {
    if (entry.maybe != null) {
        val other = book.find(entry.maybe)
        Faint(other?.let { "可能就是${Days.day(it.day, today)}的“${it.name}” ${yuan(it.cents)} 元。现在没有算进合计。" } ?: "可能和另一笔是同一笔。现在没有算进合计。")
        if (other != null) Wide("是同一笔，合起来", !act.busy) { act { actions.merge(entry, other) } }
        Quiet("不是，是另外一笔", enabled = !act.busy, modifier = Flush) { act { actions.change(entry, json("separate" to true)) } }
        return
    }
    val text = typed(entry.text.orEmpty())
    val amount = typed(yuan(entry.cents).replace(",", ""))
    val sort = typed(entry.kind.name)
    val category = typed(entry.category.orEmpty())
    val kind = Kind.valueOf(sort.now)
    val cents = cents(amount.now)
    Faint(listOfNotNull(Days.day(entry.day, today) + (entry.at?.let { " " + Days.clock(it) } ?: ""), entry.payee).joinToString("，"))
    entry.item?.let { Faint("账单上写着：$it") }
    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Field(text.now, { text.now = it }, "是什么", Modifier.weight(3f))
        // What was really paid stands in the notice of the payment.
        Field(amount.now, { amount.now = it }, "多少元", Modifier.weight(2f), most = 12, wrong = cents == null, number = true, enabled = entry.at == null)
    }
    Choices {
        Kind.entries.filter { it != Kind.RECEIVED || entry.kind == Kind.RECEIVED }.forEach { Choice(it.words, it == kind) { sort.now = it.name } }
    }
    if (kind.sorted) Choices { book.allCategories.forEach { Choice(it, it == category.now) { category.now = it } } }
    val new = JSONObject()
    if (text.now.isNotBlank() && text.changed) new.put("text", text.now.trim())
    cents?.takeIf { it != cents(amount.first) }?.let { new.put("cents", it) }
    if (sort.changed) new.put("kind", kind.key)
    val other = category.now.takeIf { kind.sorted && category.changed }
    if (other != null) new.put("category", other)
    Column {
        Wide("保存", new.length() > 0 && cents != null && !act.busy) { act { actions.change(entry, new) } }
        // One shop in the wrong place is often there forty times.
        if (entry.payee != null && other != null && new.length() == 1) {
            Quiet("付给${entry.payee}的都算$other", enabled = !act.busy, modifier = Flush) { act { actions.sort(entry, other) } }
        }
        Quiet("删掉这一笔", palette.problem, !act.busy, Flush) { act { actions.remove(entry) } }
    }
    if (entry.from.isNotEmpty()) Faint("来自" + entry.from.joinToString("、"))
}
