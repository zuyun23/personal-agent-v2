package dev.personalagent.pages.plans

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Text
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import dev.personalagent.core.number
import dev.personalagent.pages.On
import dev.personalagent.pages.Ways
import dev.personalagent.pages.sides.PlaceRow
import dev.personalagent.pages.sides.Sides
import dev.personalagent.pages.sides.toneOf
import dev.personalagent.ui.Act
import dev.personalagent.ui.Days
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Field
import dev.personalagent.ui.Line
import dev.personalagent.ui.Lines
import dev.personalagent.ui.More
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Two
import dev.personalagent.ui.Wide
import dev.personalagent.ui.bleed
import dev.personalagent.ui.palette
import dev.personalagent.ui.typed
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset

/** What one could begin with. */
object Example {
    const val MONEY = "明年六月前存三万"
    const val HEALTH = "每周跑三次"
}

class PlanActions(
    val mark: suspend (Plan, String?) -> String? = { _, _ -> null },
    val unmark: suspend (Mark) -> String? = { null },
    val tick: suspend (Step, Boolean) -> String? = { _, _ -> null },
    val end: suspend (Plan, Boolean) -> String? = { _, _ -> null },
)

/** Some of them, wherever they are shown. [here] is the side of life the page is about. */
@Composable
fun PlanLines(some: List<Plan>, plans: Plans, sides: Sides, ways: Ways, here: String? = null) = Lines(some) { plan ->
    val side = sides.of(plan.id)
    Column(Modifier.clickable { ways.open(On.PLAN, plan.id) }.fillMaxWidth().padding(horizontal = 16.dp, vertical = 13.dp)) {
        Top(plan)
        Standing(plan, plans.weekday, toneOf(side) ?: palette.accent)
        // One the user made has no colour that says enough by itself.
        if (side != null && side.own && side.key != here) Faint("放在“${side.name}”里")
    }
}

/** Its name, and as far as there is room beside it, how far it is. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Top(plan: Plan) = FlowRow(Modifier.fillMaxWidth(), Arrangement.SpaceBetween) {
    Text(plan.name, Modifier.padding(end = 16.dp))
    if (plan.figure.isNotEmpty()) Text(plan.figure, color = palette.soft)
}

/** The bar, or the days of this week, for the eye only, and what there is to say. */
@Composable
private fun Standing(plan: Plan, weekday: Int, tone: Color) {
    val pale = tone.copy(alpha = 0.16f)
    if (plan.week != null) {
        Row(Modifier.padding(top = 8.dp, bottom = 5.dp), Arrangement.spacedBy(5.dp), Alignment.CenterVertically) {
            plan.week.forEachIndexed { n, done ->
                Box(Modifier.size(15.dp).then(if (n == weekday) Modifier.border(1.5.dp, tone, CircleShape) else Modifier), Alignment.Center) {
                    Box(Modifier.size(9.dp).background(if (done) tone else pale, CircleShape))
                }
            }
        }
    } else if (plan.share != null) {
        Box(Modifier.padding(top = 8.dp, bottom = 5.dp).fillMaxWidth().height(6.dp).background(pale, RoundedCornerShape(3.dp))) {
            if (plan.share > 0) Box(Modifier.fillMaxWidth(plan.share.coerceIn(0.01f, 1f)).height(6.dp).background(tone, RoundedCornerShape(3.dp)))
        }
    }
    plan.says?.let { if (plan.reached) Text(it, style = dev.personalagent.ui.Small) else Faint(it) }
}

@Composable
fun ColumnScope.PlanSheet(plan: Plan, plans: Plans, sides: Sides, today: LocalDate, act: Act, actions: PlanActions, ways: Ways) {
    // Steps show it themselves, and are ticked off without closing this.
    if (plan.steps.isEmpty()) {
        Column {
            if (plan.figure.isNotEmpty()) Text(plan.figure)
            Standing(plan, plans.weekday, toneOf(sides.of(plan.id)) ?: palette.accent)
        }
    }
    HowItGoes(plan, today, act, actions, ways)
    PlaceRow(sides, plan.id) { ways.open(On.PLACE, plan.id) }
    Row(horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth().bleed(12.dp)) {
        Quiet("改一改", enabled = !act.busy) { ways.open(On.EDIT_PLAN, plan.id) }
        Quiet("做到了", enabled = !act.busy) { act { actions.end(plan, true) } }
        Quiet("不做了", palette.problem, !act.busy) { act { actions.end(plan, false) } }
    }
}

/** What can be told of it with a hand on it. */
@Composable
private fun HowItGoes(plan: Plan, today: LocalDate, act: Act, actions: PlanActions, ways: Ways) = when {
    plan.steps.isNotEmpty() -> Steps(plan, act, actions)
    plan.follows == "" -> Faint("它跟着的那处余额不再记了。换成哪一处，在对话里说一声。")
    plan.follows != null -> Column {
        Faint("现在多少，看“${plan.follows}”的余额。")
        More("改余额") { ways.open(On.BALANCES) }
    }
    plan.week != null -> {
        val already = plan.marks.any { it.day == today }
        Wide(if (already) "今天记过了" else "今天做了", !already && !act.busy) { act { actions.mark(plan, null) } }
        Marks(plan, today, act, actions)
    }
    plan.target != null -> {
        var typed by rememberSaveable { mutableStateOf("") }
        val now = number(typed)
        Field(typed, { typed = it }, "现在多少${plan.unit}" + (plan.now?.let { "（上次 $it）" } ?: ""), most = 15, number = true, wrong = typed.isNotBlank() && now == null)
        Wide("记下", now != null && !act.busy) { act { actions.mark(plan, now) } }
        Marks(plan, today, act, actions)
    }
    else -> Unit
}

/** Who ticks one off may tick the next, so nothing closes. */
@Composable
private fun Steps(plan: Plan, act: Act, actions: PlanActions) = Column(Modifier.bleed(12.dp)) {
    // As touched, until what is read says so too.
    val touched = remember { mutableStateMapOf<String, Boolean>() }
    val going = remember { mutableStateListOf<String>() }
    LaunchedEffect(plan, going.size) { plan.steps.forEach { if (it.id !in going && touched[it.id] == it.done) touched.remove(it.id) } }
    plan.steps.forEach { step ->
        val done = touched[step.id] ?: step.done
        Row(
            Modifier.fillMaxWidth().heightIn(min = 48.dp).toggleable(done, enabled = step.id !in going, role = Role.Checkbox) { on ->
                touched[step.id] = on
                going += step.id
                act.stay { actions.tick(step, on).also { if (it != null) touched.remove(step.id) }.also { going -= step.id } }
            },
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Checkbox(done, null, Modifier.padding(12.dp))
            Text(step.text, color = if (done) palette.soft else palette.ink, textDecoration = if (done) TextDecoration.LineThrough else null)
        }
    }
}

@Composable
private fun Marks(plan: Plan, today: LocalDate, act: Act, actions: PlanActions) {
    if (plan.marks.isEmpty()) return
    Column(Modifier.bleed(16.dp)) {
        Faint("记过的", Modifier.padding(start = 16.dp, top = 6.dp))
        plan.marks.forEach { mark ->
            Line {
                val day = Days.day(mark.day, today)
                Two(mark.what ?: day, listOfNotNull(day.takeIf { mark.what != null }, mark.text).joinToString("，"))
                Quiet("去掉", palette.problem, !act.busy) { act { actions.unmark(mark) } }
            }
        }
    }
}

/** Its name, its last day and its number, with what stood there when it was opened. How it is counted is told in the chat. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ColumnScope.EditPlanSheet(plan: Plan, today: LocalDate, act: Act, change: suspend (Plan, String, LocalDate?, String?) -> String?) {
    val name = typed(plan.name)
    val until = typed(plan.until?.toString().orEmpty())
    val target = typed(plan.target.orEmpty())
    var choosing by rememberSaveable { mutableStateOf(false) }
    val last = date(until.now)
    val wanted = number(target.now)
    val before = plan.copy(name = name.first, until = date(until.first), target = target.first.ifEmpty { null })
    // Down to nothing is only a target for what had it as one.
    val right = plan.target == null || (wanted != null && (wanted != "0" || plan.target == "0"))
    Field(name.now, { name.now = it }, "名字", most = Plans.NAME)
    if (plan.target != null) Field(target.now, { target.now = it }, "到多少${plan.unit}算做到", most = 15, number = true, wrong = !right)
    Row(verticalAlignment = Alignment.CenterVertically) {
        More(if (last == null) "没有期限" else "期限：${Days.day(last, today)}（那天也算）", Modifier.weight(1f)) { choosing = true }
        if (last != null) Quiet("清除期限", palette.soft) { until.now = "" }
    }
    Wide("保存", name.now.isNotBlank() && right && !act.busy) { act { change(before, name.now.trim(), last, wanted.takeIf { plan.target != null }) } }
    if (!choosing) return
    val picked = rememberDatePickerState((last ?: today).atStartOfDay().toInstant(ZoneOffset.UTC).toEpochMilli())
    DatePickerDialog(
        { choosing = false },
        {
            Quiet("就这天") {
                picked.selectedDateMillis?.let { until.now = Instant.ofEpochMilli(it).atOffset(ZoneOffset.UTC).toLocalDate().toString() }
                choosing = false
            }
        },
        dismissButton = { Quiet("不改了", palette.soft) { choosing = false } },
    ) { DatePicker(picked, showModeToggle = false, title = null) }
}

private fun date(written: String) = written.ifEmpty { null }?.let(LocalDate::parse)

@Composable
fun ColumnScope.EndedSheet(act: Act, reopen: suspend () -> String?) {
    Faint("已经结束了。记过的进展还在。")
    Wide("重新开始", !act.busy) { act(reopen) }
}
