package dev.personalagent

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import dev.personalagent.chat.Chat
import dev.personalagent.chat.ChatActions
import dev.personalagent.chat.ChatScreen
import dev.personalagent.chat.Draft
import dev.personalagent.chat.Live
import dev.personalagent.chat.Message
import dev.personalagent.chat.Place as At
import dev.personalagent.chat.Step
import dev.personalagent.chat.Turn
import dev.personalagent.chat.Unsent
import dev.personalagent.chat.WebLink
import dev.personalagent.link.Tunnel
import dev.personalagent.pages.Page
import dev.personalagent.pages.memory.Memory
import dev.personalagent.pages.memory.MemoryActions
import dev.personalagent.pages.memory.MemoryScreen
import dev.personalagent.pages.memory.Note
import dev.personalagent.pages.memory.Person
import dev.personalagent.pages.memory.PersonDay
import dev.personalagent.pages.money.Entry
import dev.personalagent.pages.money.EntrySheet
import dev.personalagent.pages.money.Kind
import dev.personalagent.pages.money.MoneyActions
import dev.personalagent.pages.money.MoneyScreen
import dev.personalagent.pages.money.Month
import dev.personalagent.pages.reminders.Reminder
import dev.personalagent.pages.reminders.ReminderActions
import dev.personalagent.pages.reminders.RemindersScreen
import dev.personalagent.payments.Payments
import dev.personalagent.payments.PaymentsScreen
import dev.personalagent.setup.PairActions
import dev.personalagent.setup.PairScreen
import dev.personalagent.setup.Pairing
import dev.personalagent.setup.Settings
import dev.personalagent.setup.SettingsActions
import dev.personalagent.setup.SettingsScreen
import dev.personalagent.ui.Frame
import dev.personalagent.ui.Receipt
import dev.personalagent.ui.Said
import dev.personalagent.ui.SheetBody
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.YearMonth
import java.time.ZoneId

/** Every page with things in it, drawn for looking at, and what a touch on them asks for. All
 * people and numbers are made up. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(application = android.app.Application::class, sdk = [34], qualifiers = "w393dp-h851dp-xxhdpi")
class ScreensTest {
    @get:Rule
    val compose = createComposeRule()

    private val today = LocalDate.of(2026, 3, 11)
    private val zone = ZoneId.of("Asia/Shanghai")
    private val now: Instant = today.atTime(20, 15).atZone(zone).toInstant()

    private fun question(n: Long, text: String, status: String = "done", receipts: List<Receipt> = emptyList(), error: String? = null) =
        Message("q$n", At(n, 0), true, text, now.minusSeconds(5000 - n * 100), "c$n", Turn("t$n", status, error), receipts = receipts)

    private fun answer(n: Long, text: String, steps: List<Step> = emptyList(), seconds: Int = 8, receipts: List<Receipt> = emptyList(), title: String? = null) =
        Message("a$n", At(n, 1), false, text, now.minusSeconds(4960 - n * 100), steps = steps, seconds = seconds, receipts = receipts, title = title)

    private val talk = listOf(
        question(1, "下周三要去青岛出差，帮我看看那边天气，顺便提醒我周二晚上收拾行李"),
        answer(
            1,
            "青岛下周三**多云转小雨**，6 到 11 度，海边风大。\n\n- 带一把伞\n- 外套要挡风的\n\n| 日期 | 天气 | 气温 |\n|---|---|---|\n| 周二 | 晴 | 7~13℃ |\n| 周三 | 小雨 | 6~11℃ |\n\n周二晚上八点会提醒你收拾行李。",
            listOf(
                Step("搜网页", "青岛 天气 3月18日", true, null, listOf(WebLink("青岛天气预报 15 天", "https://example.com"))),
                Step("设提醒", "收拾行李", true, null, emptyList()),
            ),
            12,
            listOf(Receipt(1, "提醒：收拾行李，2026年3月17日（星期二）20:00", false, true)),
        ),
        question(2, "午饭 32，打车 18"),
        answer(2, "记好了。", receipts = listOf(Receipt(2, "记账：午饭 32 元", false, true), Receipt(3, "记账：打车 18 元", true, false))),
    )

    private fun chat(state: Chat.State, unsent: List<Unsent> = emptyList(), draft: Draft = Draft(), actions: ChatActions = ChatActions(), notice: String? = null): @androidx.compose.runtime.Composable () -> Unit = {
        Frame("助手", null) { ChatScreen(state, unsent, draft, actions, notice?.let { it to {} }) }
    }

    @Test
    fun chatSaid() = compose.shoot("chat", tab = Place.CHAT, page = chat(Chat.State(talk, loaded = true)))

    @Test
    fun chatSaidInTheDark() = compose.shoot("chat-dark", dark = true, tab = Place.CHAT, page = chat(Chat.State(talk, loaded = true)))

    @Test
    fun chatEmpty() = compose.shoot("chat-empty", tab = Place.CHAT, page = chat(Chat.State(loaded = true), notice = "通知没有打开，提醒到不了"))

    @Test
    fun answerBeingWritten() {
        compose.mainClock.autoAdvance = false
        val state = Chat.State(
            talk.drop(2) + question(3, "帮我比较一下这两款耳机", "running"), loaded = true,
            live = mapOf("t3" to Live("正在写回答", 0, listOf(Step("搜网页", "降噪耳机 对比", true, null, emptyList()), Step("读网页", "评测", false, "打不开", emptyList())), "两款都不错，差别主要在**佩戴**和")),
        )
        compose.shoot("chat-live", tab = Place.CHAT, page = chat(state, listOf(Unsent("u1", "还有一个问题", at = now)), Draft("预算一千以内"), ChatActions(clock = { 14_000 })))
    }

    @Test
    fun whatDidNotWork() {
        val asked = mutableListOf<String>()
        val state = Chat.State(listOf(question(1, "明天几点开会？", "failed", error = "model")), loaded = true, problem = "服务器出了错")
        val unsent = listOf(Unsent("u1", "这一条太长了", at = now, problem = "一次最多 8000 字"))
        compose.shoot("chat-problems", tab = Place.CHAT, page = chat(state, unsent, actions = ChatActions(retry = { asked += it.id }, again = { asked += it.id }, edit = { asked += "edit" })))
        compose.onNodeWithText("重试").performClick()
        compose.onNodeWithText("再发一次").performClick()
        compose.onNodeWithText("修改").performClick()
        assertEquals(listOf("t1", "u1", "edit"), asked)
    }

    @Test
    fun theStepsOpenAndTheUnsentTwinIsHidden() {
        val twin = Unsent("c1", "下周三要去青岛出差，帮我看看那边天气，顺便提醒我周二晚上收拾行李", at = now)
        compose.shoot("chat-steps", page = chat(Chat.State(talk.take(2), loaded = true), listOf(twin)))
        // One node only: the message itself.
        compose.onNodeWithText(twin.text).assertIsDisplayed()
        compose.onNodeWithText("用时 12 秒", substring = true).performClick()
        compose.onNodeWithText("青岛天气预报 15 天").assertIsDisplayed()
        compose.save("chat-steps")
    }

    private val reminders = listOf(
        Reminder("r1", "reminder", "吃药", null, "每天 21:00", now.plusSeconds(2700), now.minusSeconds(80_000)),
        Reminder("r2", "reminder", "收拾行李", null, null, today.plusDays(6).atTime(20, 0).atZone(zone).toInstant(), null),
        Reminder("r3", "todo", "给自行车补胎", null, null, null, null),
        Reminder("r4", "task", "下周天气", "看看下周的天气，下雨的日子列出来", "每周日 20:00", today.plusDays(4).atTime(20, 0).atZone(zone).toInstant(), null),
        Reminder("r5", "reminder", "交房租", null, "每月12日 09:00", today.plusDays(1).atTime(9, 0).atZone(zone).toInstant(), null),
    )

    @Test
    fun remindersPage() {
        val done = mutableListOf<String>()
        compose.shoot("reminders", tab = Place.REMINDERS) {
            Frame("提醒", said = Said("取消了提醒：买票", Receipt(9, "取消了提醒：买票", false, true))) {
                RemindersScreen(Page.State(reminders), now, zone, ReminderActions(done = { done += it.id }))
            }
        }
        compose.onNodeWithContentDescription("完成：给自行车补胎", useUnmergedTree = true).assertExists()
        compose.onNodeWithText("吃药").performClick()
        compose.waitForIdle()
        compose.onNodeWithText("这次做完了").performClick()
        assertEquals(listOf("r1"), done)
    }

    private fun entry(id: String, day: Int, cents: Long, text: String?, kind: Kind = Kind.SPENT, category: String? = null, payee: String? = null, maybe: String? = null) =
        Entry(id, today.minusDays(day.toLong()), if (payee != null) LocalTime.of(12, 20) else null, cents, kind, category, text, payee, maybe)

    private val month = Month(
        YearMonth.of(2026, 3), 176_450, 850_000, 20_000, 3_600, 3_200,
        listOf("住房" to 120_000L, "餐饮" to 31_250L, "交通" to 21_600L, "其他" to 3_600L),
        listOf("餐饮", "交通", "购物", "住房", "水电通讯", "医疗", "娱乐", "学习", "人情", "其他"),
        listOf(
            entry("m1", 0, 3_200, "午饭", category = "餐饮"),
            entry("m2", 0, 3_200, null, payee = "巷口面馆", maybe = "m1"),
            entry("m3", 0, 1_850, "打车", category = "交通"),
            entry("m4", 1, 850_000, "工资", Kind.EARNED),
            entry("m5", 1, 20_000, null, Kind.RECEIVED, payee = "转账"),
            entry("m6", 2, 120_000, "房租", category = "住房"),
        ),
    )

    @Test
    fun moneyPage() = compose.shoot("money", tab = Place.MONEY) {
        Frame("账本") { MoneyScreen(Page.State(month), month.month, today, MoneyActions()) }
    }

    @Test
    fun moneyPageInTheDark() = compose.shoot("money-dark", dark = true, tab = Place.MONEY) {
        Frame("账本") { MoneyScreen(Page.State(month, problem = "连不上服务器"), month.month, today, MoneyActions()) }
    }

    @Test
    fun aPaymentIsChanged() {
        var sent = ""
        compose.shoot("money-entry") {
            SheetBody {
                EntrySheet(month.entries[0], null, month.allCategories, today, MoneyActions(change = { e, new -> sent = "${e.id} $new" })) {}
            }
        }
        compose.onNodeWithText("购物").performClick()
        compose.onNodeWithText("保存").performClick()
        assertEquals("""m1 {"category":"购物"}""", sent)
    }

    @Test
    fun maybeTheSame() {
        var merged = ""
        compose.shoot("money-maybe") {
            SheetBody {
                EntrySheet(month.entries[1], month.entries[0], month.allCategories, today, MoneyActions(merge = { a, b -> merged = a.id + b.id })) {}
            }
        }
        compose.onNodeWithText("是同一笔，合起来").performClick()
        assertEquals("m2m1", merged)
    }

    private val memory = Memory(
        listOf(
            Person(
                "p1", "周敏", "姐姐", listOf("敏姐"), listOf(PersonDay("d1", "生日", "3月20日", "还有 9 天")),
                listOf(Note("n1", "在成都开花店", today.minusDays(40), null, false, "我姐在成都开了家花店")),
            ),
        ),
        listOf(
            Note("n2", "在准备六月的日语考试，每天早上学一小时", today.minusDays(3), today.plusDays(80), false, null),
            Note("n3", "膝盖不舒服，暂时不跑步", today.minusDays(60), null, true, null),
        ),
    )

    @Test
    fun memoryPage() {
        compose.shoot("memory", tab = Place.MEMORY) { Frame("记忆") { MemoryScreen(Page.State(memory), today, MemoryActions()) } }
        compose.onNodeWithText("在成都开花店").performClick()
        compose.waitForIdle()
        compose.onNodeWithText("我姐在成都开了家花店", substring = true).assertIsDisplayed()
    }

    @Test
    fun emptyPage() = compose.shoot("memory-empty", tab = Place.MEMORY) {
        Frame("记忆", "连不上服务器，会自动重试") { MemoryScreen(Page.State(Memory(emptyList(), emptyList())), today, MemoryActions()) }
    }

    private val settings = Settings("小林", "203.0.113.7", "已连接", true, 12 to 24, true, true, false, true, "已经是最新版本（0.1）")

    @Test
    fun settingsPage() = compose.shoot("settings") { Frame("设置", back = {}) { SettingsScreen(settings, SettingsActions()) } }

    @Test
    fun paymentsPage() = compose.shoot("payments") {
        val seen = listOf(
            Payments.Seen("1", now.minusSeconds(300), "微信：已支付¥32.00", "已记账"),
            Payments.Seen("2", now.minusSeconds(9000), "支付宝：交易提醒 有一笔 5 元红包待领取", Payments.SKIPPED),
        )
        Frame("付款自动记账", back = {}) { PaymentsScreen(true, false, seen, now, zone, {}, {}) }
    }

    @Test
    fun pairFirst() = compose.shoot("pair-1") {
        Frame("配对这台手机") { PairScreen(Pairing.State(command = "sudo scripts/allow-phone.sh 'ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBExampleExampleExampleExampleExample= phone'"), PairActions()) }
    }

    @Test
    fun pairSecond() = compose.shoot("pair-2") {
        val probe = Tunnel.Probe("203.0.113.7", 22, "ssh-ed25519", "YWJj")
        Frame("配对这台手机") { PairScreen(Pairing.State(Pairing.Step.SERVER, "x", "203.0.113.7", probe = probe), PairActions()) }
    }

    @Test
    fun pairThird() = compose.shoot("pair-3", dark = true) {
        Frame("配对这台手机") { PairScreen(Pairing.State(Pairing.Step.CODE, "x", "203.0.113.7", code = "ABCD-EF", problem = "配对码不对，或者已经过期"), PairActions()) }
    }
}
