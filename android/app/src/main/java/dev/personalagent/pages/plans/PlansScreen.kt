package dev.personalagent.pages.plans

import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import dev.personalagent.pages.On
import dev.personalagent.pages.Ways
import dev.personalagent.pages.sides.Sides
import dev.personalagent.ui.Days
import dev.personalagent.ui.Examples
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Line
import dev.personalagent.ui.Lines
import dev.personalagent.ui.Part
import dev.personalagent.ui.Scroll
import dev.personalagent.ui.Two
import java.time.LocalDate

/** All of them, those that have ended too. */
@Composable
fun PlansScreen(plans: Plans, sides: Sides, today: LocalDate, ways: Ways) = Scroll {
    val none = plans.all.isEmpty()
    Faint(
        if (none) "说定一件想做到的事，我来记进展：存钱、减重、每周做几次、分几步做完的都行。" else "新的计划，在对话里说一句就行。",
        Modifier.padding(start = 20.dp, end = 20.dp, bottom = 10.dp),
    )
    if (none) Examples(listOf(Example.MONEY, Example.HEALTH, "帮我定个考驾照的计划"), Modifier.padding(horizontal = 16.dp), ways.ask)
    PlanLines(plans.all, plans, sides, ways)
    if (plans.ended.isNotEmpty()) {
        Part("结束的")
        Lines(plans.ended) { one ->
            Line({ ways.open(On.ENDED, one.id) }) { Two(one.name, (if (one.done) "做到了" else "不做了") + "，" + Days.day(one.day, today)) }
        }
    }
}
