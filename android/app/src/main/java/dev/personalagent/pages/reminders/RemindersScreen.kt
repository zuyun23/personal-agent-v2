package dev.personalagent.pages.reminders

import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import dev.personalagent.pages.On
import dev.personalagent.pages.Ways
import dev.personalagent.pages.sides.PlaceRow
import dev.personalagent.pages.sides.Sides
import dev.personalagent.ui.Act
import dev.personalagent.ui.Days
import dev.personalagent.ui.Empty
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Flush
import dev.personalagent.ui.Line
import dev.personalagent.ui.Lines
import dev.personalagent.ui.Part
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Scroll
import dev.personalagent.ui.Two
import dev.personalagent.ui.Wide
import dev.personalagent.ui.lines
import dev.personalagent.ui.palette
import java.time.Instant
import java.time.ZoneId

class ReminderActions(
    val done: suspend (Reminder) -> String? = { null },
    val cancel: suspend (Reminder) -> String? = { null },
    val later: suspend (Reminder) -> String? = { null },
)

@Composable
fun RemindersScreen(all: List<Reminder>, now: Instant, zone: ZoneId, tick: (Reminder) -> Unit, ways: Ways) {
    if (all.isEmpty()) {
        return Scroll {
            Empty("没有要提醒的事", "一次的、每天每周的都行，也可以让我到时候自己去查点什么。", examples = listOf("明天下午三点提醒我交房租", "每周日晚上帮我看看下周天气"), ask = ways.ask)
        }
    }
    val today = now.atZone(zone).toLocalDate()
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 72.dp)) {
        Reminder.sorted(all, zone) { Days.day(it, today) }.forEach { (part, rows) ->
            item(key = part) { Part(part) }
            lines(rows, { it.id }) { ReminderLine(it, now, zone, tick, ways) }
        }
    }
}

/** The part of a page that has some of them: what waits to be ticked off, then as they come,
 * then what has no time. Nothing where there is none. */
@Composable
fun RemindersPart(some: List<Reminder>, now: Instant, zone: ZoneId, tick: (Reminder) -> Unit, ways: Ways) {
    if (some.isEmpty()) return
    Part("提醒")
    Lines(some.sortedWith(compareBy<Reminder> { if (it.waits) 0 else if (it.next != null) 1 else 2 }.thenBy { it.next })) {
        ReminderLine(it, now, zone, tick, ways, dated = true)
    }
}

/** [dated]: the day is not said above it. */
@Composable
private fun ReminderLine(reminder: Reminder, now: Instant, zone: ZoneId, tick: (Reminder) -> Unit, ways: Ways, dated: Boolean = false) =
    Line({ ways.open(On.REMINDER, reminder.id) }) {
        if (reminder.canBeDone) {
            Box(
                Modifier.size(24.dp).clip(CircleShape).border(1.5.dp, palette.soft, CircleShape)
                    .clickable(role = Role.Checkbox) { tick(reminder) }.semantics { contentDescription = "完成：${reminder.text}" },
            )
        }
        val next = reminder.next
        val more = when {
            reminder.waits -> Days.moment(reminder.told!!, now, zone) + " 提醒的"
            reminder.kind == "task" -> listOfNotNull(reminder.repeats, next?.let { "下次 " + Days.moment(it, now, zone) }).joinToString("，")
            else -> listOfNotNull(reminder.repeats, next?.takeIf { dated }?.let { Days.moment(it, now, zone) }).joinToString("，")
        }
        Two(reminder.text, more)
        if (next != null && !dated && !reminder.waits && reminder.kind != "task") Text(Days.clock(next.atZone(zone).toLocalTime()))
    }

@Composable
fun ColumnScope.ReminderSheet(reminder: Reminder, sides: Sides?, now: Instant, zone: ZoneId, act: Act, actions: ReminderActions, ways: Ways) {
    reminder.instruction?.let { Text(it) }
    val lines = listOfNotNull(reminder.repeats, reminder.next?.let { "下次：" + Days.moment(it, now, zone) }, "要改时间或内容，在对话里说。")
    Faint(lines.joinToString("\n"))
    if (sides != null) PlaceRow(sides, reminder.id) { ways.open(On.PLACE, reminder.id) }
    val again = reminder.repeats != null
    if (reminder.canBeDone) Wide(if (again) "这次做完了" else "做完了", !act.busy) { act { actions.done(reminder) } }
    if (reminder.waits) Quiet("一小时后再提醒", enabled = !act.busy, modifier = Flush) { act { actions.later(reminder) } }
    Quiet(if (again) "以后都不用了" else "取消", palette.problem, !act.busy, Flush) { act { actions.cancel(reminder) } }
}
