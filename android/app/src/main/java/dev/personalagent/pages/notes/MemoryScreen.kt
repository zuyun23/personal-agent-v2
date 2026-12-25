package dev.personalagent.pages.notes

import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import dev.personalagent.pages.Ways
import dev.personalagent.pages.sides.Sides
import dev.personalagent.ui.Choice
import dev.personalagent.ui.Choices
import dev.personalagent.ui.Empty
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Part
import dev.personalagent.ui.Scroll
import dev.personalagent.ui.lines
import java.time.LocalDate

private const val PEOPLE = "people"
private const val REST = "rest"

/** Everything that was noted, or only what is about one side of the user's life. */
@Composable
fun MemoryScreen(known: Known, sides: Sides, today: LocalDate, ways: Ways, interests: Interests? = null, turn: (Boolean) -> Unit = {}) {
    if (known.all.isEmpty() && known.days.isEmpty()) {
        return Scroll {
            Empty("还没有记下什么", "聊天时说到的要紧事，比如习惯、正在忙的事，会自己记到这里。", examples = listOf("我不吃香菜", "最近在学游泳"), ask = ways.ask)
            interests?.let { InterestsPart(it, ways, turn) }
        }
    }
    var only by rememberSaveable { mutableStateOf<String?>(null) }
    // What is about someone can be in one the user made as well.
    val placed = known.all.map { one -> one to setOfNotNull(sides.of(one.note.id)?.key, PEOPLE.takeIf { one.person != null }).ifEmpty { setOf(REST) } }
    val filled = (sides.all.map { it.key to it.name } + listOf(PEOPLE to "身边的人", REST to "其他")).filter { (key) -> placed.any { key in it.second } }
    // What it showed may have been taken away.
    val chosen = only?.takeIf { key -> filled.any { it.first == key } }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 72.dp)) {
        if (known.all.isNotEmpty()) item {
            Faint("聊天时说到的要紧事都在这里，财务、健康这些页面里看到的也是它们。哪里不对，在对话里说一声就会改。", Modifier.padding(horizontal = 20.dp, vertical = 6.dp))
        }
        if (known.days.isNotEmpty()) {
            item { Part("你的日子") }
            lines(known.days, { "day ${it.id}" }) { DayLine(it, ways) }
        }
        interests?.let { item { InterestsPart(it, ways, turn) } }
        if (known.all.isNotEmpty() && (known.days.isNotEmpty() || interests != null)) item { Part("记着的事") }
        if (filled.size > 1) item {
            Choices(Modifier.padding(horizontal = 16.dp, vertical = 10.dp)) {
                Choice("全部", chosen == null) { only = null }
                filled.forEach { (key, name) -> Choice(name, chosen == key) { only = key } }
            }
        }
        lines(placed.filter { chosen == null || chosen in it.second }.map { it.first }, { it.note.id }) {
            NoteLine(it.note, today, ways, it.person?.name ?: sides.of(it.note.id)?.name?.takeIf { chosen == null })
        }
    }
}
