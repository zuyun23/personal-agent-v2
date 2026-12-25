package dev.personalagent.pages

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Lines
import dev.personalagent.ui.Part
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.palette

/** What the assistant noticed by itself. Nobody said it, so it stands apart, and is off at first.
 * [what] it does when it is on, [none] while there is nothing yet. */
@Composable
fun <T> NoticedPart(title: String, on: Boolean, all: List<T>, what: String, none: String, turn: (Boolean) -> Unit, line: @Composable (T) -> Unit) = Column {
    Part(title)
    // What the user said themselves stays, also when it is off.
    Lines(all) { line(it) }
    if (!on || all.isEmpty()) Faint(if (on) none else what, Modifier.padding(horizontal = 20.dp, vertical = 6.dp))
    Quiet(if (on) "关掉" else "打开", if (on) palette.soft else palette.accent, modifier = Modifier.padding(start = 8.dp)) { turn(!on) }
}
