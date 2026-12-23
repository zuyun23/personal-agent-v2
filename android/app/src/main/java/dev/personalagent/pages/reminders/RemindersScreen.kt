package dev.personalagent.pages.reminders

import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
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
import java.time.Instant
import java.time.ZoneId

class ReminderActions(
    val done: (Reminder) -> Unit = {},
    val cancel: (Reminder) -> Unit = {},
    val later: (Reminder) -> Unit = {},
)

@Composable
fun RemindersScreen(state: Page.State<List<Reminder>>, now: Instant, zone: ZoneId, actions: ReminderActions) {
    val all = state.value
    var opened by remember { mutableStateOf<Reminder?>(null) }
    Box(Modifier.fillMaxSize()) {
        if (all == null) {
            Nothing(state.problem ?: "正在读…")
        } else if (all.isEmpty()) {
            Nothing("没有要提醒的事", "在对话里说“明天下午三点提醒我交房租”，或者“每周日晚上帮我看看下周天气”。")
        } else {
            val today = now.atZone(zone).toLocalDate()
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 72.dp)) {
                state.problem?.let { item { Notice(it) } }
                Reminder.sorted(all, zone) { Days.day(it, today) }.forEach { (part, rows) ->
                    item(key = part) { Part(part) }
                    items(rows, key = { it.id }) { ReminderLine(it, now, zone, actions) { opened = it } }
                }
            }
        }
    }
    opened?.let { reminder ->
        Sheet({ opened = null }) {
            ReminderSheet(reminder, now, zone, actions) { opened = null }
        }
    }
}

@Composable
private fun ReminderLine(reminder: Reminder, now: Instant, zone: ZoneId, actions: ReminderActions, open: () -> Unit) = Line(open) {
    // Before its time a repeating one has nothing to tick off.
    if (reminder.kind != "task" && (reminder.waits || reminder.repeats == null)) {
        Box(
            Modifier.size(24.dp).clip(CircleShape).border(1.5.dp, palette.soft, CircleShape)
                .clickable(role = Role.Checkbox) { actions.done(reminder) }.semantics { contentDescription = "完成：${reminder.text}" },
        )
    }
    val clock = reminder.next?.atZone(zone)?.toLocalTime()?.let(Days::clock)
    val more = when {
        reminder.waits -> Days.moment(reminder.told!!, now, zone) + " 提醒的"
        reminder.kind == "task" -> listOfNotNull(reminder.repeats, reminder.next?.let { "下次 " + Days.moment(it, now, zone) }).joinToString("，")
        else -> reminder.repeats
    }
    Two(reminder.text, more)
    if (clock != null && !reminder.waits && reminder.kind != "task") Text(clock)
}

@Composable
fun ReminderSheet(reminder: Reminder, now: Instant, zone: ZoneId, actions: ReminderActions, close: () -> Unit) {
    Text(reminder.text, fontWeight = FontWeight.SemiBold)
    reminder.instruction?.let { Text(it, style = Small) }
    val lines = listOfNotNull(reminder.repeats, reminder.next?.let { "下次：" + Days.moment(it, now, zone) })
    if (lines.isNotEmpty()) Text(lines.joinToString("\n"), style = Small, color = palette.soft)
    Text("要改时间或内容，在对话里说。", style = Small, color = palette.soft)
    if (reminder.kind != "task" && (reminder.waits || reminder.repeats == null)) {
        Wide(if (reminder.repeats != null) "这次做完了" else "做完了") {
            actions.done(reminder)
            close()
        }
    }
    if (reminder.waits) Quiet("一小时后再提醒") {
        actions.later(reminder)
        close()
    }
    Quiet(if (reminder.repeats != null) "以后都不用了" else "取消", palette.problem) {
        actions.cancel(reminder)
        close()
    }
}
