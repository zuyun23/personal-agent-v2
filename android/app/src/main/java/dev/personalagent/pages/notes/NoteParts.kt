package dev.personalagent.pages.notes

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.personalagent.pages.On
import dev.personalagent.pages.Ways
import dev.personalagent.pages.sides.PlaceRow
import dev.personalagent.pages.sides.Sides
import dev.personalagent.ui.Act
import dev.personalagent.ui.Days
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Flush
import dev.personalagent.ui.Line
import dev.personalagent.ui.Lines
import dev.personalagent.ui.More
import dev.personalagent.ui.Part
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Small
import dev.personalagent.ui.Two
import dev.personalagent.ui.palette
import java.time.LocalDate

fun source(note: Note, today: LocalDate): String = Days.day(note.said, today) + "说的" + (note.quote?.let { "：“$it”" } ?: "")

private fun stateOf(note: Note, today: LocalDate) = listOfNotNull(
    "随口说的，没定".takeIf { note.idea },
    "可能已经变了".takeIf { note.doubted },
    note.until?.let { if (it < today) "${Days.day(it, today)}已经过了" else "到${Days.day(it, today)}" },
).joinToString("，")

/** [end] says whom it is about, or where it is. */
@Composable
fun NoteLine(note: Note, today: LocalDate, ways: Ways, end: String? = null) = Line({ ways.open(On.NOTE, note.id) }) {
    Two(note.text, stateOf(note, today))
    if (end != null) Text(end, Modifier.widthIn(max = 110.dp), style = Small, color = palette.soft, maxLines = 1, overflow = TextOverflow.Ellipsis)
}

private const val MANY = 12

/** The part of a page that has some of them, first only so many. Nothing where there is none. */
@Composable
fun NotesPart(all: List<Noted>, today: LocalDate, ways: Ways, title: String = "记着的事") {
    if (all.isEmpty()) return
    var wide by rememberSaveable { mutableStateOf(false) }
    Column {
        Part(title)
        Lines(if (wide || all.size <= MANY) all else all.take(MANY)) { NoteLine(it.note, today, ways, it.person?.name) }
        if (!wide && all.size > MANY) More("全部 ${all.size} 条", Modifier.padding(start = 20.dp)) { wide = true }
    }
}

@Composable
fun ColumnScope.NoteSheet(noted: Noted, sides: Sides, today: LocalDate, act: Act, ways: Ways, still: suspend () -> String?, forget: suspend () -> String?) {
    Faint(source(noted.note, today))
    PlaceRow(sides, noted.note.id, others = noted.person != null) { ways.open(On.PLACE, noted.note.id) }
    if (noted.note.doubted) Quiet("还是这样", enabled = !act.busy, modifier = Flush) { act(still) }
    Quiet("不用记着这条", palette.problem, !act.busy, Flush) { act(forget) }
}

/** The sentences about the user, each with what it comes from. */
@Composable
fun ColumnScope.SentencesSheet(known: Known, today: LocalDate) {
    known.portrait.forEach { sentence ->
        Column {
            Text(sentence.text)
            sentence.notes.mapNotNull(known::find).forEach { (note) ->
                Faint("· ${note.text}（${Days.day(note.said, today)}说的）", Modifier.padding(start = 4.dp, top = 2.dp))
            }
        }
    }
    Faint("哪里不对，在对话里说一声就会改。")
}
