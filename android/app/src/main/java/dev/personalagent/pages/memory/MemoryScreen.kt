package dev.personalagent.pages.memory

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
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
import java.time.LocalDate

class MemoryActions(val forget: (Note) -> Unit = {}, val drop: (PersonDay) -> Unit = {})

private sealed interface Opened {
    data class OfNote(val note: Note) : Opened
    data class OfDay(val person: Person, val day: PersonDay) : Opened
}

@Composable
fun MemoryScreen(state: Page.State<Memory>, today: LocalDate, actions: MemoryActions) {
    val memory = state.value
    var opened by remember { mutableStateOf<Opened?>(null) }
    Box(Modifier.fillMaxSize()) {
        if (memory == null) {
            Nothing(state.problem ?: "正在读…")
        } else if (memory.people.isEmpty() && memory.notes.isEmpty()) {
            Nothing("还没有记下什么", "聊天时说到的要紧事，比如身边的人、习惯、正在忙的事，会自己记到这里。")
        } else {
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 72.dp)) {
                state.problem?.let { item { Notice(it) } }
                memory.people.forEach { person ->
                    item(key = person.id) {
                        Part(listOfNotNull(person.name, person.relation).joinToString("，") + person.otherNames.joinToString("") { "，也叫$it" })
                    }
                    items(person.days, key = { it.id }) { day ->
                        Line({ opened = Opened.OfDay(person, day) }) {
                            Two("${day.what} ${day.date}", null)
                            Text(day.away, style = Small, color = palette.soft)
                        }
                    }
                    items(person.notes, key = { it.id }) { NoteLine(it, today) { opened = Opened.OfNote(it) } }
                }
                if (memory.notes.isNotEmpty()) item { Part("关于你") }
                items(memory.notes, key = { it.id }) { NoteLine(it, today) { opened = Opened.OfNote(it) } }
                item { Text("哪里不对，在对话里说一声就会改。", Modifier.padding(20.dp), color = palette.soft, style = Small) }
            }
        }
    }
    when (val it = opened) {
        null -> Unit
        is Opened.OfNote -> Sheet({ opened = null }) {
            NoteSheet(it.note, today) {
                actions.forget(it.note)
                opened = null
            }
        }
        is Opened.OfDay -> Sheet({ opened = null }) {
            Text("${it.person.name}的${it.day.what}：${it.day.date}", fontWeight = FontWeight.SemiBold)
            Text("到了那天会提醒你。", style = Small, color = palette.soft)
            Wide("删掉这个日子") {
                actions.drop(it.day)
                opened = null
            }
        }
    }
}

@Composable
private fun NoteLine(note: Note, today: LocalDate, open: () -> Unit) = Line(open) {
    Two(
        note.text,
        when {
            note.doubted -> "可能已经变了"
            note.until != null && note.until < today -> "${Days.day(note.until, today)}已经过了"
            else -> null
        },
    )
}

@Composable
fun NoteSheet(note: Note, today: LocalDate, forget: () -> Unit) {
    Text(note.text, fontWeight = FontWeight.SemiBold)
    Text(Days.day(note.said, today) + "说的" + (note.quote?.let { "：“$it”" } ?: ""), style = Small, color = palette.soft)
    Wide("不用记着这条", onClick = forget)
}
