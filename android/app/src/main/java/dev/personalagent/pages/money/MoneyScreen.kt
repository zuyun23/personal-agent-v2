package dev.personalagent.pages.money

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.personalagent.core.json
import dev.personalagent.pages.Page
import dev.personalagent.ui.Days
import dev.personalagent.ui.Line
import dev.personalagent.ui.Nothing
import dev.personalagent.ui.Notice
import dev.personalagent.ui.Part
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Sheet
import dev.personalagent.ui.Small
import dev.personalagent.ui.Two
import dev.personalagent.ui.Wide
import dev.personalagent.ui.palette
import org.json.JSONObject
import java.time.LocalDate
import java.time.YearMonth

class MoneyActions(
    val month: (YearMonth) -> Unit = {},
    val change: (Entry, JSONObject) -> Unit = { _, _ -> },
    val remove: (Entry) -> Unit = {},
    val merge: (Entry, Entry) -> Unit = { _, _ -> },
)

@Composable
fun MoneyScreen(state: Page.State<Month>, month: YearMonth, today: LocalDate, actions: MoneyActions) {
    var opened by remember { mutableStateOf<Entry?>(null) }
    val book = state.value
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton({ actions.month(month.minusMonths(1)) }) { Icon(Icons.AutoMirrored.Filled.KeyboardArrowLeft, "上个月") }
            Text((if (month.year == today.year) "" else "${month.year}年") + "${month.monthValue}月", fontWeight = FontWeight.Medium)
            IconButton({ actions.month(month.plusMonths(1)) }, enabled = month < YearMonth.from(today)) {
                Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, "下个月")
            }
        }
        Box(Modifier.weight(1f).fillMaxWidth()) {
            if (book == null) {
                Nothing(state.problem ?: "正在读…")
            } else if (book.entries.isEmpty()) {
                Nothing("这个月还没有记账", "在对话里说“午饭 25”就行。设置里可以打开“付款自动记账”。")
            } else {
                Book(book, state.problem, today) { opened = it }
            }
        }
    }
    opened?.let { entry ->
        Sheet({ opened = null }) {
            EntrySheet(entry, book?.entries?.firstOrNull { it.id == entry.maybe }, book?.allCategories.orEmpty(), today, actions) { opened = null }
        }
    }
}

@Composable
private fun Book(book: Month, problem: String?, today: LocalDate, open: (Entry) -> Unit) {
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 72.dp)) {
        problem?.let { item { Notice(it) } }
        item {
            Column(Modifier.padding(horizontal = 20.dp, vertical = 6.dp)) {
                Text("${yuan(book.spent)} 元", fontSize = 30.sp, fontWeight = FontWeight.SemiBold)
                Text("花掉的" + if (book.earned > 0) " · 收入 ${yuan(book.earned)} 元" else "", style = Small, color = palette.soft)
                val open = listOfNotNull(
                    "收到 ${yuan(book.received)} 元，没说是什么钱".takeIf { book.received > 0 },
                    "有 ${yuan(book.waiting)} 元可能记重了，没有算进去".takeIf { book.waiting > 0 },
                )
                open.forEach { Text(it, style = Small, color = palette.soft) }
            }
        }
        if (book.categories.size > 1) item { Categories(book.categories) }
        book.entries.groupBy { it.day }.forEach { (day, entries) ->
            item(key = day.toString()) { Part(Days.day(day, today)) }
            items(entries, key = { it.id }) { entry ->
                Line({ open(entry) }) {
                    val more = when {
                        entry.maybe != null -> "可能和另一笔是同一笔，点开看看"
                        entry.kind.sorted && entry.kind == Kind.SPENT -> entry.category
                        else -> listOfNotNull(entry.kind.words, entry.category).joinToString("，")
                    }
                    Two(entry.name, more, if (entry.maybe == null) palette.ink else palette.soft)
                    Text((if (entry.kind.out) "" else "+") + yuan(entry.cents), color = if (entry.kind.out) palette.ink else palette.accent)
                }
            }
        }
    }
}

@Composable
private fun Categories(categories: List<Pair<String, Long>>) {
    val most = categories.maxOf { it.second }.coerceAtLeast(1)
    Column(Modifier.padding(horizontal = 20.dp, vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
        categories.filter { it.second > 0 }.forEach { (name, cents) ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(name, Modifier.width(72.dp), style = Small, color = palette.soft)
                Box(Modifier.weight(1f)) {
                    Box(Modifier.fillMaxWidth(cents.toFloat() / most).height(8.dp).background(palette.accent, RoundedCornerShape(4.dp)))
                }
                Text(yuan(cents), Modifier.padding(start = 12.dp), style = Small)
            }
        }
    }
}

/** One payment opened: what it was, what it cost, what it counts as. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun EntrySheet(entry: Entry, other: Entry?, categories: List<String>, today: LocalDate, actions: MoneyActions, close: () -> Unit) {
    if (entry.maybe != null) {
        Text("${entry.name} ${yuan(entry.cents)} 元", fontWeight = FontWeight.SemiBold)
        Text(
            other?.let { "可能就是${Days.day(it.day, today)}的“${it.name}” ${yuan(it.cents)} 元。现在没有算进合计。" } ?: "可能和另一笔是同一笔。现在没有算进合计。",
            style = Small, color = palette.soft,
        )
        if (other != null) Wide("是同一笔，合起来") {
            actions.merge(entry, other)
            close()
        }
        Quiet("不是，是另外一笔") {
            actions.change(entry, json("separate" to true))
            close()
        }
        return
    }
    var text by rememberSaveable(entry.id) { mutableStateOf(entry.text.orEmpty()) }
    var amount by rememberSaveable(entry.id) { mutableStateOf(yuan(entry.cents).replace(",", "")) }
    var kind by rememberSaveable(entry.id) { mutableStateOf(entry.kind) }
    var category by rememberSaveable(entry.id) { mutableStateOf(entry.category) }
    val from = listOfNotNull(Days.day(entry.day, today) + (entry.at?.let { " " + Days.clock(it) } ?: ""), entry.payee)
    Text(from.joinToString("，"), style = Small, color = palette.soft)
    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        OutlinedTextField(text, { text = it.take(60) }, Modifier.weight(1f), label = { Text("是什么") }, singleLine = true, shape = RoundedCornerShape(12.dp))
        OutlinedTextField(
            amount, { amount = it.take(12) }, Modifier.width(120.dp), label = { Text("多少元") }, singleLine = true,
            // What was really paid stands in the notice of the payment.
            readOnly = entry.at != null, enabled = entry.at == null,
            isError = cents(amount) == null, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), shape = RoundedCornerShape(12.dp),
        )
    }
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Kind.entries.filter { it != Kind.RECEIVED || entry.kind == Kind.RECEIVED }.forEach { Choice(it.words, it == kind) { kind = it } }
    }
    if (kind.sorted) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            categories.forEach { Choice(it, it == category) { category = it } }
        }
    }
    val new = JSONObject()
    if (text.isNotBlank() && text.trim() != entry.text) new.put("text", text.trim())
    cents(amount)?.takeIf { it != entry.cents }?.let { new.put("cents", it) }
    if (kind != entry.kind) new.put("kind", kind.key)
    if (kind.sorted && category != null && category != entry.category) new.put("category", category)
    Wide("保存", enabled = new.length() > 0 && cents(amount) != null) {
        actions.change(entry, new)
        close()
    }
    Quiet("删掉这一笔", palette.problem) {
        actions.remove(entry)
        close()
    }
}

@Composable
private fun Choice(text: String, chosen: Boolean, choose: () -> Unit) = Box(
    Modifier.clip(RoundedCornerShape(10.dp)).background(if (chosen) palette.accent else palette.field)
        .border(1.dp, if (chosen) palette.accent else palette.line, RoundedCornerShape(10.dp))
        .clickable(role = Role.RadioButton, onClick = choose).semantics { selected = chosen }
        .heightIn(min = 38.dp).padding(horizontal = 13.dp),
    Alignment.Center,
) { Text(text, style = Small, color = if (chosen) palette.onAccent else palette.ink) }
