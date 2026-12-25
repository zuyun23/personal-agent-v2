package dev.personalagent

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dev.personalagent.link.Link
import dev.personalagent.link.reading
import dev.personalagent.pages.At
import dev.personalagent.pages.On
import dev.personalagent.pages.Page
import dev.personalagent.pages.Ways
import dev.personalagent.pages.about.AboutScreen
import dev.personalagent.pages.money.BalanceSheet
import dev.personalagent.pages.money.BalancesSheet
import dev.personalagent.pages.money.BookScreen
import dev.personalagent.pages.money.EntryActions
import dev.personalagent.pages.money.EntrySheet
import dev.personalagent.pages.money.FindingSheet
import dev.personalagent.pages.money.Findings
import dev.personalagent.pages.money.Looking
import dev.personalagent.pages.money.MoneyTabs
import dev.personalagent.pages.money.Month
import dev.personalagent.pages.money.MonthRow
import dev.personalagent.pages.money.Overview
import dev.personalagent.pages.money.OverviewScreen
import dev.personalagent.pages.notes.DaySheet
import dev.personalagent.pages.notes.InterestSheet
import dev.personalagent.pages.notes.Interests
import dev.personalagent.pages.notes.Known
import dev.personalagent.pages.notes.MemoryScreen
import dev.personalagent.pages.notes.NoteSheet
import dev.personalagent.pages.notes.PeopleScreen
import dev.personalagent.pages.notes.SentencesSheet
import dev.personalagent.pages.plans.EditPlanSheet
import dev.personalagent.pages.plans.EndedSheet
import dev.personalagent.pages.plans.PlanActions
import dev.personalagent.pages.plans.PlanSheet
import dev.personalagent.pages.plans.Plans
import dev.personalagent.pages.plans.PlansScreen
import dev.personalagent.pages.reminders.Reminder
import dev.personalagent.pages.reminders.ReminderActions
import dev.personalagent.pages.reminders.ReminderSheet
import dev.personalagent.pages.reminders.RemindersScreen
import dev.personalagent.pages.sides.NewSideSheet
import dev.personalagent.pages.sides.PlaceSheet
import dev.personalagent.pages.sides.SideSheet
import dev.personalagent.pages.sides.Sides
import dev.personalagent.pages.things.Things
import dev.personalagent.pages.things.TopicScreen
import dev.personalagent.pages.together
import dev.personalagent.ui.Act
import dev.personalagent.ui.Empty
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Frame
import dev.personalagent.ui.Nothing
import dev.personalagent.ui.Notice
import dev.personalagent.ui.Said
import dev.personalagent.ui.Sheet
import java.time.Instant
import java.time.LocalDate
import java.time.YearMonth
import java.time.ZoneId

/** What a page that shows something of the server is joined with. */
class Here(
    val home: Home,
    val account: Account,
    val ways: Ways,
    val settings: () -> Unit,
    val up: () -> Unit,
    /** Something lies on top of the page. What is to be said waits until it can be seen. */
    val covered: Boolean,
    /** Another number whenever the user comes back to the app: it may be another day. */
    val returned: Int,
) {
    val zone: ZoneId get() = ZoneId.systemDefault()

    /** Opens the book at a month, and perhaps at one category. */
    val look: (Looking) -> Unit = {
        account.look(it)
        ways.go(At.BOOK)
    }
}

/** The pages beside the chat. */
@Composable
fun ServerPage(at: String, here: Here) {
    val account = here.account
    val ways = here.ways
    when (at.substringBefore('/')) {
        At.REMINDERS -> {
            val state by account.reminders.state.collectAsStateWithLifecycle()
            // The sides are only for the sheet: nobody waits for them.
            PageFrame(here, at, "提醒", state, listOf(account.reminders, account.sides)) { all, now -> RemindersScreen(all, now, here.zone, account::tick, ways) }
        }
        At.ABOUT -> {
            val money by account.overview.state.collectAsStateWithLifecycle()
            PageFrame(here, at, "关于我", things(account), account.things + account.overview) { all, now -> AboutScreen(all, money, now, here.zone, ways) }
        }
        At.TOPIC -> {
            val state = things(account)
            val side = state.value?.sides?.find(at.substringAfter('/'))
            // It may have been made just now, and then it is not in what was read before.
            val sure = if (side == null && !state.fresh) state.copy(value = null) else state
            PageFrame(here, at, side?.name ?: if (sure.value == null) "" else "没有这一块", sure, account.things) { all, now ->
                TopicScreen(side, all, now, here.zone, account::tick, ways)
            }
        }
        At.MONEY -> {
            val money by account.overview.state.collectAsStateWithLifecycle()
            val things = things(account)
            val both = together(money, things) { money.value!! to things.value!! }
            // The page does not wait for what may be seen in the payments.
            val findings by account.findings.state.collectAsStateWithLifecycle()
            PageFrame(here, at, "财务", both, account.things + account.overview + account.findings) { (all, rest), now ->
                OverviewScreen(all, rest, now, here.zone, here.look, account::tick, ways, findings.value) { on -> account.changes.start { Findings.turn(it, on) } }
            }
        }
        At.BOOK -> Book(here)
        At.PLANS -> {
            val plans by account.plans.state.collectAsStateWithLifecycle()
            val sides by account.sides.state.collectAsStateWithLifecycle()
            val both = together(plans, sides) { plans.value!! to sides.value!! }
            PageFrame(here, at, "计划", both, listOf(account.plans, account.sides)) { (all, where), now -> PlansScreen(all, where, day(now, here), ways) }
        }
        At.PEOPLE, At.MEMORY -> {
            val known by account.known.state.collectAsStateWithLifecycle()
            val sides by account.sides.state.collectAsStateWithLifecycle()
            val both = together(known, sides) { known.value!! to sides.value!! }
            val people = at == At.PEOPLE
            val interests by account.interests.state.collectAsStateWithLifecycle()
            PageFrame(here, at, if (people) "身边的人" else "全部记忆", both, listOfNotNull(account.known, account.sides, account.interests.takeIf { !people })) { (all, where), now ->
                if (people) PeopleScreen(all, day(now, here), ways)
                else MemoryScreen(all, where, day(now, here), ways, interests.value) { on -> account.changes.start { Interests.turn(it, on) } }
            }
        }
    }
}

private fun day(now: Instant, here: Here): LocalDate = now.atZone(here.zone).toLocalDate()

@Composable
private fun things(account: Account): Page.State<Things> {
    val sides by account.sides.state.collectAsStateWithLifecycle()
    val known by account.known.state.collectAsStateWithLifecycle()
    val plans by account.plans.state.collectAsStateWithLifecycle()
    val reminders by account.reminders.state.collectAsStateWithLifecycle()
    return together(sides, known, plans, reminders) { Things(sides.value!!, known.value!!, plans.value!!, reminders.value!!) }
}

@Composable
private fun Book(here: Here) {
    val account = here.account
    val state by account.book.state.collectAsStateWithLifecycle()
    val chosen by account.month.collectAsStateWithLifecycle()
    val only by account.only.collectAsStateWithLifecycle()
    val month = chosen ?: YearMonth.now()
    // A month ended since it was read.
    LaunchedEffect(month) { if (state.value?.let { it.month != month } == true) account.book.empty() }
    val top = @Composable {
        MoneyTabs(At.BOOK, here.ways)
        MonthRow(Looking(month, only), LocalDate.now(), account::look)
    }
    PageFrame(here, At.BOOK, "财务", state, listOf(account.book), top) { all, now -> BookScreen(all, only, day(now, here), account::look, here.ways) }
}

/** Reads what it shows while it is on screen, and says so as long as there is nothing. */
@Composable
private fun <T : Any> PageFrame(
    here: Here,
    at: String,
    title: String,
    state: Page.State<T>,
    watched: List<Page<*>>,
    top: @Composable () -> Unit = {},
    content: @Composable (T, Instant) -> Unit,
) {
    Watch(at, watched)
    val tab = Places.isTab(at)
    Told(here.account, title, connection(here.home), here.up.takeIf { !tab }, { if (tab) Gear(here.settings) }, here.covered) {
        Column(Modifier.fillMaxSize()) {
            top()
            val value = state.value
            if (value != null) state.problem?.let { Notice(it) }
            Box(Modifier.weight(1f).fillMaxWidth()) {
                if (value == null) Waiting(here, state.problem) else content(value, remember(state, here.returned) { Instant.now() })
            }
        }
    }
}

/** The frame of whatever page the user is on: what came of a change is said there, also when it
 * was made on another one. [other] is what the page has to say itself. */
@Composable
fun Told(
    account: Account,
    title: String,
    connection: String? = null,
    back: (() -> Unit)? = null,
    actions: @Composable RowScope.() -> Unit = {},
    covered: Boolean = false,
    other: Said? = null,
    heard: () -> Unit = {},
    content: @Composable BoxScope.() -> Unit,
) {
    val changes = account.changes
    val said by changes.said.collectAsStateWithLifecycle()
    Frame(title, connection, back, actions, (said ?: other).takeIf { !covered }, changes::undo, { if (said != null) changes.heard() else heard() }, content)
}

/** They are read as long as this is on screen. */
@Composable
private fun Watch(at: String, pages: List<Page<*>>) = LifecycleStartEffect(at) {
    pages.forEach { it.show(true) }
    onStopOrDispose { pages.forEach { it.show(false) } }
}

/** Nothing could be shown yet. That must not look as if there were nothing. */
@Composable
private fun Waiting(here: Here, problem: String?) = Box(Modifier.fillMaxSize()) {
    val link by here.home.link.state.collectAsStateWithLifecycle()
    val why = (link as? Link.State.Broken)?.why
    when {
        why?.stays == true -> Empty(why.words, "要处理一下才能连上。", Modifier.align(Alignment.Center), listOf("去设置")) { here.settings() }
        why != null -> Nothing("还没连上服务器", "连上以后会自己显示，不用一直等在这里。")
        else -> Nothing(problem ?: "正在读…")
    }
}

/** What lies on top of a page: [level] says what and which. It is looked up in what was read, so
 * that it changes with it. [made] and [gone] hear of a side of the user's life. */
@Composable
fun Opened(level: String, here: Here, close: () -> Unit, back: (() -> Unit)?, made: (String) -> Unit, gone: () -> Unit) {
    val id = level.substringAfter('/')
    val account = here.account
    val ways = here.ways
    val changes = account.changes
    val now = remember(level, here.returned) { Instant.now() }
    val today = day(now, here)
    val sides = account.sides.state.collectAsStateWithLifecycle().value.value
    val known = account.known.state.collectAsStateWithLifecycle().value.value
    val plans = account.plans.state.collectAsStateWithLifecycle().value.value
    val reminders = account.reminders.state.collectAsStateWithLifecycle().value.value
    val overview = account.overview.state.collectAsStateWithLifecycle().value.value
    val book = account.book.state.collectAsStateWithLifecycle().value.value
    val findings = account.findings.state.collectAsStateWithLifecycle().value.value
    val interests = account.interests.state.collectAsStateWithLifecycle().value.value

    /** It was not read yet. Said in the sheet: it covers what the page says. */
    fun wait(page: Page<*>) = page.state.value.problem.let { why -> One(if (why == null) "正在读…" else "还没有读到") { why?.let { Faint(it) } } }

    // The user wants this side gone. That it is may be read before the answer comes, or the
    // answer is lost: then the sheet ends, and with it whatever still waits in there.
    var leaving by remember(level) { mutableStateOf(false) }

    // A plan leads to the balance it follows, from pages that do not show any.
    Watch(level, listOf(account.overview).filter { level.startsWith(On.BALANCE) })

    val one: One? = run {
        when (level.substringBefore('/')) {
            On.NOTE -> {
                sides ?: return@run wait(account.sides)
                (known ?: return@run wait(account.known)).find(id)?.let { noted ->
                    One(noted.note.text) { act -> NoteSheet(noted, sides, today, act, ways, { changes.make { Known.still(it, noted.note) } }) { changes.make { Known.forget(it, noted.note) } } }
                }
            }
            On.DAY -> (known ?: return@run wait(account.known)).let { all -> all.people.flatMap { person -> person.days.map { person.name to it } } + all.days.map { "你" to it } }.firstOrNull { it.second.id == id }?.let { (whose, day) ->
                One("${whose}的${day.what}：${day.date}") { act -> DaySheet(act) { changes.make { Known.drop(it, day) } } }
            }
            On.SENTENCES -> (known ?: return@run wait(account.known)).takeIf { it.portrait.isNotEmpty() }?.let { One("这些话来自") { SentencesSheet(known, today) } }
            On.REMINDER -> (reminders ?: return@run wait(account.reminders)).firstOrNull { it.id == id }?.let { reminder ->
                val seen = Reminder.Seen(told = reminder.toldAs)
                val actions = ReminderActions(
                    done = { changes.make { Reminder.end(it, id, done = true, seen) } },
                    cancel = { changes.make { Reminder.end(it, id, done = false, seen) } },
                    later = { changes.make { Reminder.later(it, id, 60, seen) } },
                )
                One(reminder.text) { act -> ReminderSheet(reminder, sides, now, here.zone, act, actions, ways) }
            }
            On.PLAN -> {
                sides ?: return@run wait(account.sides)
                (plans ?: return@run wait(account.plans)).find(id)?.let { plan ->
                    val actions = PlanActions(
                        mark = { of, number -> changes.make("本来就是这个数") { Plans.mark(it, of, number) } },
                        unmark = { mark -> changes.make { Plans.unmark(it, mark) } },
                        tick = { step, done -> changes.make { Plans.tick(it, step, done) } },
                        end = { of, done -> changes.make { Plans.end(it, of, done) } },
                    )
                    One(plan.name) { act -> PlanSheet(plan, plans, sides, today, act, actions, ways) }
                }
            }
            On.EDIT_PLAN -> (plans ?: return@run wait(account.plans)).find(id)?.let { plan ->
                One("改“${plan.name}”") { act ->
                    EditPlanSheet(plan, today, act) { before, name, until, target -> changes.make("本来就是这样") { Plans.change(it, before, name, until, target) } }
                }
            }
            On.ENDED -> (plans ?: return@run wait(account.plans)).ended.firstOrNull { it.id == id }?.let { plan ->
                One(plan.name) { act -> EndedSheet(act) { changes.make { Plans.reopen(it, plan) } } }
            }
            On.BALANCES -> (overview ?: return@run wait(account.overview)).takeIf { it.places.isNotEmpty() }?.let { One("现在有多少，欠多少") { BalancesSheet(overview, today, ways) } }
            On.BALANCE -> (overview ?: return@run wait(account.overview)).find(id)?.let { place ->
                One(place.name) { act ->
                    BalanceSheet(place, today, act, { cents -> changes.make("本来就是这个数") { Overview.change(it, place, cents) } }) { changes.make { Overview.drop(it, place) } }
                }
            }
            On.ENTRY -> (book ?: return@run wait(account.book)).find(id)?.let { entry ->
                val actions = EntryActions(
                    change = { of, new -> changes.make { Month.change(it, of.id, new) } },
                    sort = { of, category -> changes.make { Month.sort(it, of.id, category) } },
                    remove = { of -> changes.make { Month.remove(it, of.id) } },
                    merge = { of, other -> changes.make { Month.merge(it, listOf(of.id, other.id)) } },
                )
                One(entry.title) { act -> EntrySheet(entry, book, today, act, actions) }
            }
            On.FINDING -> (findings ?: return@run wait(account.findings)).find(id)?.let { one ->
                One(one.text) { act -> FindingSheet(one, today, act, { said -> changes.make { Findings.confirm(it, one, said) } }) { changes.make { Findings.drop(it, one) } } }
            }
            On.INTEREST -> (interests ?: return@run wait(account.interests)).find(id)?.let { one ->
                One(one.name) { act -> InterestSheet(one, today, act) { thing -> changes.make { Interests.leave(it, one, thing) } } }
            }
            On.PLACE -> (sides ?: return@run wait(account.sides)).let {
                One("放在哪里") { act -> PlaceSheet(sides, id, known?.find(id)?.person != null, act) { key -> changes.make("本来就放在这里") { Sides.put(it, id, key) } } }
            }
            On.SIDE -> (sides ?: return@run wait(account.sides)).find(id)?.let { side ->
                One("改“${side.name}”") { act ->
                    SideSheet(side, act, { before, name, about -> changes.make("本来就是这样") { Sides.change(it, before, name, about) } }) {
                        leaving = true
                        changes.make { Sides.remove(it, side) }.also { if (it == null) gone() }
                    }
                }
            }
            On.NEW_SIDE -> One("新建一块") { act ->
                NewSideSheet(act) { name ->
                    var key = ""
                    changes.make { server -> Sides.make(server, name).also { key = reading { it.getString("key") } } }.also { if (it == null) made(key) }
                }
            }
            else -> null
        }
    }
    // It has gone, perhaps on another device.
    if (one == null) return LaunchedEffect(level) { if (leaving) gone() else close() }
    Sheet(level, one.title, close, back) { act -> one.content(this, act) }
}

private class One(val title: String, val content: @Composable ColumnScope.(Act) -> Unit)
