package dev.personalagent.pages.things

import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import dev.personalagent.pages.On
import dev.personalagent.pages.Ways
import dev.personalagent.pages.notes.NotesPart
import dev.personalagent.pages.plans.Example
import dev.personalagent.pages.plans.PlanLines
import dev.personalagent.pages.reminders.Reminder
import dev.personalagent.pages.reminders.RemindersPart
import dev.personalagent.pages.sides.Side
import dev.personalagent.ui.Empty
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Part
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Scroll
import dev.personalagent.ui.palette
import java.time.Instant
import java.time.ZoneId

/** One side of the user's life. [side] is null when there is none of that name any more. */
@Composable
fun TopicScreen(side: Side?, things: Things, now: Instant, zone: ZoneId, tick: (Reminder) -> Unit, ways: Ways) = Scroll {
    if (side == null) return@Scroll Empty("可能已经去掉了", "原来放在里面的计划、提醒和记着的事都还在。")
    val (reminders, plans, notes) = Triple(things.reminders(side.key), things.plans(side.key), things.notes(side.key))
    val looking = side.own && side.looking
    RemindersPart(reminders, now, zone, tick, ways)
    if (plans.isNotEmpty()) {
        Part("计划")
        PlanLines(plans, things.plans, things.sides, ways, here = side.key)
    }
    NotesPart(notes, now.atZone(zone).toLocalDate(), ways)
    if (looking) Faint("正在从记着的事、计划和提醒里找有关的…", Modifier.padding(20.dp))
    else if (reminders.isEmpty() && plans.isEmpty() && notes.isEmpty()) Nothing(side, ways)
    if (side.own) {
        Quiet("改名、去掉", palette.soft, modifier = Modifier.padding(start = 8.dp, top = 16.dp)) { ways.open(On.SIDE, side.key) }
    }
}

@Composable
private fun Nothing(side: Side, ways: Ways) = when {
    side.own -> Empty(
        "还没有和“${side.name}”有关的事", "在对话里说到的，聊完一两分钟会自己放到这里。",
        examples = listOf("说一件有关的事"), ask = { ways.ask("${side.name}：") },
    )
    else -> Empty(
        "这里还没有记下什么", "聊天时说到有关的事，会自己放到这里。",
        examples = if (side.key == "health") listOf(Example.HEALTH, "最近想早点睡", "我对花生过敏") else emptyList(), ask = ways.ask,
    )
}
