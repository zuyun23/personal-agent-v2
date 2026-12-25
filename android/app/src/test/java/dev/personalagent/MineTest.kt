package dev.personalagent

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertIsOff
import androidx.compose.ui.test.assertIsOn
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextReplacement
import dev.personalagent.pages.At
import dev.personalagent.pages.Page
import dev.personalagent.pages.Ways
import dev.personalagent.pages.about.AboutScreen
import dev.personalagent.pages.money.BalancesSheet
import dev.personalagent.pages.money.BookScreen
import dev.personalagent.pages.money.EntryActions
import dev.personalagent.pages.money.EntrySheet
import dev.personalagent.pages.money.FindingSheet
import dev.personalagent.pages.money.FindingsPart
import dev.personalagent.pages.money.Looking
import dev.personalagent.pages.money.MoneyTabs
import dev.personalagent.pages.money.MonthRow
import dev.personalagent.pages.money.Overview
import dev.personalagent.pages.money.OverviewScreen
import dev.personalagent.pages.notes.MemoryScreen
import dev.personalagent.pages.notes.InterestSheet
import dev.personalagent.pages.notes.Interests
import dev.personalagent.pages.notes.NoteSheet
import dev.personalagent.pages.notes.PeopleScreen
import dev.personalagent.pages.notes.PersonDay
import dev.personalagent.pages.notes.SentencesSheet
import dev.personalagent.pages.plans.EditPlanSheet
import dev.personalagent.pages.plans.PlanActions
import dev.personalagent.pages.plans.PlanSheet
import dev.personalagent.pages.plans.PlansScreen
import dev.personalagent.pages.reminders.RemindersScreen
import dev.personalagent.pages.sides.PlaceSheet
import dev.personalagent.pages.sides.SideSheet
import dev.personalagent.pages.things.TopicScreen
import dev.personalagent.ui.Act
import dev.personalagent.ui.Frame
import dev.personalagent.ui.Receipt
import dev.personalagent.ui.Said
import dev.personalagent.ui.Scroll
import dev.personalagent.ui.SheetBody
import dev.personalagent.ui.palette
import kotlinx.coroutines.CompletableDeferred
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.time.LocalDate
import java.time.YearMonth

/** The pages beside the chat, drawn on a narrow and very long phone so that all of each is to be
 * seen, and what a touch on them asks for. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(application = android.app.Application::class, sdk = [34], qualifiers = "w360dp-h2300dp-xhdpi")
class MineTest {
    @get:Rule
    val compose = createComposeRule()

    private val asked = mutableListOf<String>()
    private val ways = Ways({ asked += "go $it" }, { asked += "open $it" }, { asked += "ask $it" })
    private val money = Page.State(Made.overview)

    /** In the colour it has when it lies on a page. */
    @Composable
    private fun OnSheet(title: String, close: () -> Unit = {}, back: (() -> Unit)? = null, content: @Composable ColumnScope.(Act) -> Unit) =
        Box(Modifier.background(palette.field)) { SheetBody(title, close, back, content) }

    private fun touch(text: String) = compose.onAllNodesWithText(text).onFirst().performClick()

    private fun about(name: String, dark: Boolean = false, letters: Float = 1f) = compose.shoot(name, dark, Tab.ABOUT, letters) {
        Frame("关于我", actions = { Gear {} }) { AboutScreen(Made.things, money, Made.now, Made.zone, ways) }
    }

    @Test
    fun aboutMe() {
        about("about")
        touch("全部计划 4 个")
        touch("装修")
        touch("账目")
        touch("去日本")
        touch("新建一块")
        touch("全部记忆 8 条")
        assertEquals(listOf("go plans", "go topic/t1", "go book", "open plan/g1", "open new-side/", "go memory"), asked)
    }

    @Test
    fun aboutMeInTheDark() = about("about-dark", dark = true)

    @Test
    fun aboutMeInLargeLetters() = about("about-large", letters = 1.5f)

    @Test
    fun aboutSomebodyNew() {
        compose.shoot("about-new", tab = Tab.ABOUT) {
            Frame("关于我") { AboutScreen(Made.nobody, Page.State(problem = "服务器出了错"), Made.now, Made.zone, ways) }
        }
        // What could not be read does not look empty.
        compose.onNodeWithText("服务器出了错").assertIsDisplayed()
        compose.onNodeWithText("还没有记下谁").assertIsDisplayed()
        touch("最近想早点睡")
        assertEquals(listOf("ask 最近想早点睡"), asked)
    }

    @Test
    fun oneSideOfLife() {
        compose.shoot("topic", tab = Tab.ABOUT) {
            Frame("装修", back = {}, said = Said("放进了“装修”：瓷砖选了浅灰", Receipt(1, "放进了“装修”：瓷砖选了浅灰", false, true))) {
                TopicScreen(Made.sides.find("t1"), Made.things, Made.now, Made.zone, { asked += "tick ${it.id}" }, ways)
            }
        }
        compose.onNodeWithContentDescription("完成：去看瓷砖样板", useUnmergedTree = true).performClick()
        touch("瓷砖选了浅灰")
        touch("改名、去掉")
        assertEquals(listOf("tick r6", "open note/n4", "open side/t1"), asked)
    }

    @Test
    fun oneThatHasGone() {
        compose.shoot("topic-gone") { Frame("没有这一块", back = {}) { TopicScreen(null, Made.things, Made.now, Made.zone, {}, ways) } }
        compose.onNodeWithText("原来放在里面的计划、提醒和记着的事都还在。").assertIsDisplayed()
    }

    @Test
    fun putSomewhereElse() {
        compose.shoot("sheet-place") { OnSheet("放在哪里", back = {}) { act -> PlaceSheet(Made.sides, "n4", false, act) { asked += "put $it"; null } } }
        touch("哪儿也不放")
        compose.waitForIdle()
        touch("健康")
        compose.waitForIdle()
        assertEquals(listOf("put null", "put health"), asked)
    }

    @Test
    fun whatDidNotWorkStaysAsItWasTyped() {
        var why: String? = "已经有“考驾照”了"
        var closed = false
        compose.shoot("sheet-side") {
            OnSheet("改“装修”", { closed = true }) { act -> SideSheet(Made.sides.find("t1")!!, act, { _, name, _ -> asked += name; why }) { null } }
        }
        compose.onAllNodes(hasSetTextAction()).onFirst().performTextReplacement("考驾照")
        touch("保存")
        compose.waitForIdle()
        compose.onNodeWithText("已经有“考驾照”了").assertIsDisplayed()
        compose.onNodeWithText("考驾照").assertIsDisplayed()
        assertEquals(false, closed)
        why = null
        touch("保存")
        compose.waitForIdle()
        assertEquals(true, closed)
    }

    @Test
    fun allPlans() {
        compose.shoot("plans", tab = Tab.ABOUT) { Frame("计划", back = {}) { PlansScreen(Made.plans, Made.sides, Made.today, ways) } }
        touch("读完十本书")
        assertEquals(listOf("open ended/g9"), asked)
    }

    private fun plan(id: String, name: String, letters: Float = 1f, actions: PlanActions = PlanActions()) = compose.shoot(name, letters = letters) {
        OnSheet(Made.plans.find(id)!!.name) { act -> PlanSheet(Made.plans.find(id)!!, Made.plans, Made.sides, Made.today, act, actions, ways) }
    }

    @Test
    fun aPlanInSteps() {
        plan("g3", "sheet-steps", actions = PlanActions(tick = { step, on -> asked += "${step.id} $on"; if (step.id == "s3") "连不上服务器，没有改" else null }))
        touch("水电")
        touch("拆旧")
        compose.waitForIdle()
        assertEquals(listOf("s2 true", "s1 false"), asked)
        touch("贴砖")
        compose.waitForIdle()
        compose.onNodeWithText("连不上服务器，没有改").assertIsDisplayed()
        compose.save("sheet-steps")
    }

    @Test
    fun aPlanWithANumber() {
        plan("g4", "sheet-number", letters = 1.5f, actions = PlanActions(mark = { _, now -> asked += "now $now"; null }))
        compose.onNodeWithText("记下").assertIsNotEnabled()
        compose.onNode(hasSetTextAction()).performTextReplacement("68.50")
        compose.onNodeWithText("记下").assertIsEnabled().performClick()
        compose.waitForIdle()
        assertEquals(listOf("now 68.5"), asked)
    }

    @Test
    fun aPlanEveryWeek() {
        plan("g2", "sheet-week")
        compose.onNodeWithText("今天记过了").assertIsNotEnabled()
    }

    @Test
    fun aPlanIsChanged() {
        val of = Made.plans.find("g4")!!.copy(until = LocalDate.of(2026, 8, 31))
        compose.shoot("sheet-plan-edit") { OnSheet("改“减到 65 公斤”", back = {}) { act -> EditPlanSheet(of, Made.today, act) { before, name, until, target -> asked += "${before.until} $name $until $target"; null } } }
        touch("清除期限")
        compose.onNodeWithText("没有期限").assertIsDisplayed()
        touch("保存")
        compose.waitForIdle()
        assertEquals(listOf("2026-08-31 减到 65 公斤 null 65"), asked)
    }

    private fun overview(name: String, all: Overview = Made.overview, dark: Boolean = false, letters: Float = 1f) = compose.shoot(name, dark, Tab.ABOUT, letters) {
        Frame("财务", back = {}) {
            OverviewScreen(all, if (all.month == null) Made.nobody else Made.things, Made.now, Made.zone, { asked += "look ${it.month} ${it.only}" }, {}, ways)
        }
    }

    @Test
    fun moneyAtAGlance() {
        overview("overview")
        val line = compose.onNodeWithContentDescription("每天花到多少")
        line.performSemanticsAction(SemanticsActions.SetProgress) { it(5f) }
        compose.waitForIdle()
        compose.onNodeWithText("到 5 日", substring = true).assertIsDisplayed()
        // Where only the month before goes.
        line.performSemanticsAction(SemanticsActions.SetProgress) { it(28f) }
        compose.waitForIdle()
        compose.onNodeWithText("到 28 日", substring = true).assertIsDisplayed()
        compose.save("overview-day")
        compose.onNodeWithContentDescription("10月：", substring = true).performClick()
        compose.waitForIdle()
        compose.onNodeWithText("只有后面几天的账", substring = true).assertIsDisplayed()
        touch("餐饮")
        touch("2025年10月的账目")
        touch("现在有")
        assertEquals(listOf("look 2026-03 餐饮", "look 2025-10 null", "open balances/"), asked)
    }

    @Test
    fun moneyInTheDark() = overview("overview-dark", dark = true)

    @Test
    fun moneyInLargeLetters() = overview("overview-large", letters = 1.5f)

    @Test
    fun noMoneyYet() {
        overview("overview-new", Overview(emptyList(), null, null, emptyList()))
        touch("工资到账 9000")
        assertEquals(listOf("ask 工资到账 9000"), asked)
    }

    @Test
    fun whatThePaymentsShow() {
        compose.shoot("overview-findings", tab = Tab.ABOUT) {
            Frame("财务", back = {}) { Scroll { FindingsPart(Made.findings, ways) { asked += "turn $it" } } }
        }
        compose.onNodeWithText("你确认过").assertIsDisplayed()
        touch("周末上午常去蓝天羽毛球馆")
        touch("关掉")
        assertEquals(listOf("open finding/f1", "turn false"), asked)
    }

    @Test
    fun aHabitIsConfirmed() {
        compose.shoot("sheet-finding") { OnSheet(Made.findings.all[0].text) { act -> FindingSheet(Made.findings.all[0], Made.today, act, { asked += "yes $it"; null }) { asked += "drop"; null } } }
        compose.onNode(hasSetTextAction()).performTextReplacement("和同事打球")
        touch("对，是这样")
        compose.waitForIdle()
        touch("不用留意这个")
        compose.waitForIdle()
        assertEquals(listOf("yes 和同事打球", "drop"), asked)
    }

    @Test
    fun whatIsTalkedAbout() {
        compose.shoot("memory-interests", tab = Tab.ABOUT) {
            Frame("全部记忆", back = {}) { MemoryScreen(Made.known, Made.sides, Made.today, ways, Made.interests) { asked += "turn $it" } }
        }
        touch("水煮鱼、麻婆豆腐")
        assertEquals(listOf("open interest/i1"), asked)
    }

    @Test
    fun nothingIsCountedUntilTurnedOn() {
        compose.shoot("memory-off", tab = Tab.ABOUT) {
            Frame("全部记忆", back = {}) { MemoryScreen(Made.nobody.known, Made.sides, Made.today, ways, Interests(false, emptyList())) { asked += "turn $it" } }
        }
        touch("打开")
        assertEquals(listOf("turn true"), asked)
    }

    @Test
    fun oneThingOfItIsLeft() {
        compose.shoot("sheet-interest") { OnSheet("吃喝") { act -> InterestSheet(Made.interests.all[0], Made.today, act) { asked += "leave $it"; null } } }
        compose.onNodeWithContentDescription("不用留意麻婆豆腐").performClick()
        compose.waitForIdle()
        touch("吃喝都不用留意")
        compose.waitForIdle()
        assertEquals(listOf("leave 麻婆豆腐", "leave null"), asked)
    }

    @Test
    fun balances() {
        compose.shoot("sheet-balances") { OnSheet("现在有多少，欠多少") { BalancesSheet(Made.overview, Made.today, ways) } }
        touch("花呗")
        assertEquals(listOf("open balance/p3"), asked)
    }

    @Test
    fun oneCategoryOfTheBook() {
        compose.shoot("book-only", tab = Tab.ABOUT) {
            Frame("财务", back = {}) { BookScreen(Made.month, "餐饮", Made.today, { asked += "look ${it.month} ${it.only}" }, ways) }
        }
        compose.onAllNodesWithText("打车").assertCountEquals(0)
        touch("看全部")
        touch("午饭")
        assertEquals(listOf(Looking(YearMonth.of(2026, 3)).let { "look ${it.month} ${it.only}" }, "open entry/m1"), asked)
    }

    @Test
    fun theWholeBook() = compose.shoot("book", tab = Tab.ABOUT) { Frame("财务", back = {}) {
        Column {
            MoneyTabs(At.BOOK, ways)
            MonthRow(Looking(Made.month.month), Made.today) {}
            BookScreen(Made.month, null, Made.today, {}, ways)
        }
    } }

    private fun entry(id: String, name: String, actions: EntryActions) =
        compose.shoot(name) { OnSheet(Made.month.find(id)!!.title) { act -> EntrySheet(Made.month.find(id)!!, Made.month, Made.today, act, actions) } }

    @Test
    fun aPaymentIsChanged() {
        entry("m7", "sheet-entry", EntryActions({ of, new -> asked += "${of.id} $new"; "不行" }, { of, all -> asked += "${of.id} all $all"; null }))
        touch("餐饮")
        touch("保存")
        compose.waitForIdle()
        touch("付给街角咖啡的都算餐饮")
        compose.waitForIdle()
        assertEquals(listOf("""m7 {"category":"餐饮"}""", "m7 all 餐饮"), asked)
    }

    /** The assistant, or the web page, changes the same thing while it is open here. */
    @Test
    fun whatWasChangedElsewhereMeanwhileIsNotTurnedBack() {
        var entry by mutableStateOf(Made.month.find("m7")!!)
        var plan by mutableStateOf(Made.plans.find("g4")!!)
        compose.shoot("sheet-meanwhile") {
            Column {
                OnSheet("") { act -> EntrySheet(entry, Made.month, Made.today, act, EntryActions({ _, new -> asked += "$new"; null })) }
                OnSheet("") { act -> EditPlanSheet(plan, Made.today, act) { before, name, _, target -> asked += "${before.name} $name ${before.target} $target"; null } }
            }
        }
        entry = entry.copy(category = "餐饮")
        plan = plan.copy(name = "瘦到 60 公斤", target = "60")
        compose.waitForIdle()
        compose.onAllNodes(hasSetTextAction()).onFirst().performTextReplacement("豆子")
        compose.onAllNodesWithText("保存").onFirst().performClick()
        compose.waitForIdle()
        compose.onAllNodesWithText("保存").onLast().performClick()
        compose.waitForIdle()
        // The name and the number are the ones that were seen: neither is sent as a change.
        assertEquals(listOf("""{"text":"豆子"}""", "减到 65 公斤 减到 65 公斤 65 65"), asked)
    }

    @Test
    fun aStepIsTouchedOnceAndStaysAsTouched() {
        val answer = CompletableDeferred<String?>()
        var plan by mutableStateOf(Made.plans.find("g3")!!)
        compose.shoot("sheet-steps-going") {
            OnSheet(plan.name) { act -> PlanSheet(plan, Made.plans, Made.sides, Made.today, act, PlanActions(tick = { step, on -> asked += "${step.id} $on"; answer.await() }), ways) }
        }
        touch("水电")
        compose.waitForIdle()
        touch("水电")
        compose.waitForIdle()
        assertEquals(listOf("s2 true"), asked)
        // Read before that was done, and only now there.
        plan = plan.copy(says = "下一步：刷墙")
        compose.waitForIdle()
        compose.onNodeWithText("水电").assertIsOn()
        answer.complete(null)
        plan = plan.copy(steps = plan.steps.map { if (it.id == "s2") it.copy(done = true) else it })
        compose.waitForIdle()
        plan = plan.copy(steps = plan.steps.map { if (it.id == "s2") it.copy(done = false) else it })
        compose.waitForIdle()
        compose.onNodeWithText("水电").assertIsOff()
    }

    @Test
    fun maybeTheSame() {
        entry("m2", "sheet-maybe", EntryActions(merge = { a, b -> asked += a.id + b.id; null }))
        touch("是同一笔，合起来")
        compose.waitForIdle()
        assertEquals(listOf("m2m1"), asked)
    }

    @Test
    fun thePeople() {
        compose.shoot("people", tab = Tab.ABOUT) { Frame("身边的人", back = {}) { PeopleScreen(Made.known, Made.today, ways) } }
        touch("生日 3月20日")
        touch("在成都开花店")
        assertEquals(listOf("open day/d1", "open note/n1"), asked)
    }

    @Test
    fun everythingNoted() {
        compose.shoot("memory", tab = Tab.ABOUT) { Frame("全部记忆", back = {}) { MemoryScreen(Made.known, Made.sides, Made.today, ways) } }
        touch("其他")
        compose.waitForIdle()
        compose.onAllNodesWithText("对花生过敏").assertCountEquals(0)
        compose.onNodeWithText("在准备六月的日语考试", substring = true).assertIsDisplayed()
    }

    @Test
    fun whereANoteComesFrom() = compose.shoot("sheet-note") {
        OnSheet("在成都开花店") { act -> NoteSheet(Made.known.find("n1")!!, Made.sides, Made.today, act, ways, { null }) { null } }
        compose.onAllNodesWithText("还是这样").assertCountEquals(0)
    }

    @Test
    fun whatIsInDoubtIsStillSo() {
        compose.shoot("sheet-doubted") {
            OnSheet("膝盖不舒服") { act -> NoteSheet(Made.known.find("n3")!!, Made.sides, Made.today, act, ways, { null.also { asked += "still" } }) { null } }
        }
        touch("还是这样")
        compose.waitForIdle()
        assertEquals(listOf("still"), asked)
    }

    @Test
    fun theirOwnDays() {
        val own = Made.known.copy(days = listOf(PersonDay("d9", "生日", "4月2日", Made.today.plusDays(22), "还有 22 天")))
        compose.shoot("memory-days", tab = Tab.ABOUT) { Frame("全部记忆", back = {}) { MemoryScreen(own, Made.sides, Made.today, ways) } }
        compose.onNodeWithText("你的日子").assertIsDisplayed()
        touch("生日 4月2日")
        assertEquals(listOf("open day/d9"), asked)
    }

    @Test
    fun whereTheSentencesComeFrom() = compose.shoot("sheet-sentences") { OnSheet("这些话来自") { SentencesSheet(Made.known, Made.today) } }

    @Test
    fun theReminders() {
        compose.shoot("reminders", tab = Tab.REMINDERS) { Frame("提醒", actions = { Gear {} }) { RemindersScreen(Made.reminders, Made.now, Made.zone, { asked += it.id }, ways) } }
        compose.onNodeWithContentDescription("完成：给自行车补胎", useUnmergedTree = true).performClick()
        touch("吃药")
        assertEquals(listOf("r3", "open reminder/r1"), asked)
    }
}
