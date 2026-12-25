package dev.personalagent.pages.notes

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import dev.personalagent.pages.On
import dev.personalagent.pages.Ways
import dev.personalagent.ui.Act
import dev.personalagent.ui.Empty
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Flush
import dev.personalagent.ui.Line
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Scroll
import dev.personalagent.ui.Small
import dev.personalagent.ui.Two
import dev.personalagent.ui.lines
import dev.personalagent.ui.palette
import java.time.LocalDate

/** The people around the user: their days, and what is known of them. */
@Composable
fun PeopleScreen(known: Known, today: LocalDate, ways: Ways) {
    if (known.people.isEmpty()) {
        return Scroll { Empty("还没有记下谁", "说到谁是谁、生日是哪天，会记到这里，到了那天提醒你。", examples = listOf("我妈妈的生日是3月8日"), ask = ways.ask) }
    }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 72.dp)) {
        known.inOrder.forEach { person ->
            item(key = person.id) { Heading(person) }
            // One list for the eye: first the days, then what is known.
            lines(person.days + person.notes, { if (it is PersonDay) "day ${it.id}" else (it as Note).id }) {
                when (it) {
                    is PersonDay -> DayLine(it, ways)
                    is Note -> NoteLine(it, today, ways)
                }
            }
        }
    }
}

/** A day that comes back every year. */
@Composable
fun DayLine(day: PersonDay, ways: Ways) = Line({ ways.open(On.DAY, day.id) }) {
    Two("${day.what} ${day.date}", null)
    Text(day.away, style = Small, color = palette.soft)
}

@Composable
private fun Heading(person: Person) = Row(
    Modifier.padding(start = 20.dp, end = 20.dp, top = 22.dp, bottom = 8.dp).semantics(mergeDescendants = true) { heading() },
    Arrangement.spacedBy(10.dp), Alignment.CenterVertically,
) {
    Box(Modifier.size(30.dp).background(palette.people.copy(alpha = 0.16f), CircleShape).clearAndSetSemantics {}, Alignment.Center) {
        Text(String(Character.toChars(person.name.codePointAt(0))), style = Small, color = palette.people)
    }
    Text(person.name, fontWeight = FontWeight.SemiBold)
    Faint(listOfNotNull(person.relation, person.otherNames.takeIf { it.isNotEmpty() }?.joinToString("、", "也叫")).joinToString("，"))
}

@Composable
fun ColumnScope.DaySheet(act: Act, drop: suspend () -> String?) {
    Faint("到了那天会提醒你。")
    Quiet("删掉这个日子", palette.problem, !act.busy, Flush) { act(drop) }
}
