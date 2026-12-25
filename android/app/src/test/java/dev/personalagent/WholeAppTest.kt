package dev.personalagent

import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.os.Looper
import dev.personalagent.chat.Chosen
import dev.personalagent.chat.Pictures
import dev.personalagent.core.json
import dev.personalagent.link.Keys
import dev.personalagent.link.Link
import dev.personalagent.link.Tunnel
import dev.personalagent.notify.Notices
import dev.personalagent.pages.money.Kind
import dev.personalagent.pages.money.Month
import dev.personalagent.pages.money.Findings
import dev.personalagent.pages.money.Overview
import dev.personalagent.pages.notes.Interests
import dev.personalagent.pages.notes.Note
import dev.personalagent.pages.plans.Plans
import dev.personalagent.pages.reminders.Reminder
import dev.personalagent.pages.sides.Sides
import dev.personalagent.payments.PaymentNotice
import dev.personalagent.payments.Payments
import dev.personalagent.setup.Pairing
import dev.personalagent.system.Updater
import dev.personalagent.tray.Tray
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.Socket
import java.time.Instant
import java.time.LocalDate

/** The whole app without its pages, through a real SSH server to a real backend. Only the
 * model is scripted. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@Config(application = Application::class, sdk = [34])
class WholeAppTest : RealServer() {
    @Test
    fun anAnswerComesPieceByPieceAndStays() {
        pair()
        me.chat.show(true)
        wait("the empty chat") { me.chat.state.value.loaded }
        says(tool("save_reminder", "text" to "关火", "kind" to "once", "in_minutes" to 30), words("好，半小时后提醒你关火。", hold = true))
        me.chat.say("半小时后提醒我关火")
        wait("the first half") { me.chat.state.value.live.values.any { it.text.isNotEmpty() } }
        val live = me.chat.state.value.live.values.single()
        assertEquals("设了提醒", live.steps.single().did)
        assertTrue(live.text, "好，半小时后提醒你关火。".startsWith(live.text) && live.text.length < 12)
        backend("go")
        wait("the answer") { said == listOf("半小时后提醒我关火", "好，半小时后提醒你关火。") }
        assertTrue(me.chat.state.value.live.isEmpty() && me.chat.outbox.waiting.value.isEmpty())
        val receipt = me.chat.state.value.messages.flatMap { it.receipts }.single()
        assertNull(runBlocking { me.chat.undo(receipt) })
        assertTrue(me.chat.state.value.messages.flatMap { it.receipts }.single().undone)
        // It was watched, so nothing rang.
        assertEquals(emptyList<String>(), shown())
        // Opened without a connection it still shows what was said.
        road.closed = true
        again()
        wait("the copy") { said.size == 2 }
    }

    @Test
    fun whatGetsLostOnTheWayIsSaidOnce() {
        pair()
        me.chat.show(true)
        // The message arrives, its answer does not.
        road.swallowed = "POST /api/messages"
        road.swallow = 2
        says(words("一"), words("二"))
        me.chat.say("第一句")
        me.chat.say("第二句")
        wait("both answers", 20) { said == listOf("第一句", "一", "第二句", "二") }
        assertEquals(0, road.swallow)
    }

    @Test
    fun whatWasSaidWithoutAConnectionIsSentLater() {
        pair()
        me.chat.show(true)
        road.closed = true
        wait("the break") { !home.link.on }
        me.chat.say("回头记得")
        val file = File(app.filesDir, "account/outbox.json")
        wait("it is on the disk") { file.exists() && "回头记得" in file.readText() }
        again()
        assertEquals(listOf("回头记得"), me.chat.outbox.waiting.value.map { it.text })
        me.chat.show(true)
        road.closed = false
        wait("the answer", 20) { said == listOf("回头记得", "好的。") }
    }

    @Test
    fun aBreakInTheMiddleOfAnAnswer() {
        pair()
        me.chat.show(true)
        says(words("这是一个很长的回答，中间断了一下。", hold = true))
        me.chat.say("讲讲")
        wait("the first half") { me.chat.state.value.live.values.any { it.text.isNotEmpty() } }
        SshServer.cut()
        wait("the break is seen") { me.chat.state.value.live.values.any { it.lost } }
        wait("the way back") { me.chat.state.value.live.values.none { it.lost } && home.link.on }
        backend("go")
        wait("the answer") { said == listOf("讲讲", "这是一个很长的回答，中间断了一下。") }
    }

    @Test
    fun aReplyInANotificationIsAnsweredThereEvenByTheNextApp() {
        pair()
        home.tray.channels()
        says(words("带伞，下午有雨。", hold = true))
        me.notices.reply(77, "明天要带伞吗", null)
        wait("the question has arrived") { me.chat.outbox.waiting.value.isEmpty() }
        assertEquals("我：明天要带伞吗|正在回复…", shown().single())
        home.stop()
        backend("go")
        Thread.sleep(500)
        home = begun()
        wait("the answer in its place") { shown() == listOf("回复|带伞，下午有雨。") }
        assertEquals(77, notifications.activeNotifications.single().id)
        again()
        Thread.sleep(800)
        assertEquals(1, notifications.activeNotifications.size)
    }

    @Test
    fun aReminderRingsAndIsTickedOffWithoutAConnection() {
        pair()
        says(tool("save_reminder", "text" to "吃药", "time" to "08:00", "kind" to "daily"), words("好。"))
        me.chat.say("每天早上八点提醒我吃药")
        wait("the answer") { shown() == listOf("回复|好。") }
        notifications.cancelAll()
        backend("due")
        wait("the reminder") { shown().any { it.startsWith("吃药") } }
        val rung = notifications.activeNotifications.single()
        assertEquals(listOf("完成", "一小时后再提醒"), rung.notification.actions.map { it.title.toString() })
        val pressed = shadowOf(rung.notification.actions[0].actionIntent).savedIntent
        road.closed = true
        wait("the break") { !home.link.on }
        // What the service does with it.
        me.notices.press(pressed.getIntExtra(Tray.ID, 0), pressed::getStringExtra)
        wait("it says that it waits") { shown().single().startsWith("收到") }
        again()
        road.closed = false
        wait("it is done", 20) { shown().single().startsWith("这次做完了：吃药") }
        // The other button, of a notification that is long gone by: nothing more is done.
        val other = shadowOf(rung.notification.actions[1].actionIntent).savedIntent
        me.notices.press(5, other::getStringExtra)
        wait("an answer to that") { shown().any { "已经处理过" in it } }
        me.reminders.show(true)
        wait("the page") { me.reminders.state.value.value != null }
        val reminder = me.reminders.state.value.value!!.single()
        assertEquals("吃药 每天 08:00 null", "${reminder.text} ${reminder.repeats} ${reminder.told}")
        me.changes.start { Reminder.end(it, reminder.id, done = false, Reminder.Seen(told = reminder.toldAs)) }
        wait("its receipt") { me.changes.said.value?.receipt != null }
        wait("it is gone") { me.reminders.state.value.value!!.isEmpty() }
        me.changes.undo(me.changes.said.value!!.receipt!!)
        wait("it is back") { me.reminders.state.value.value!!.size == 1 }
    }

    @Test
    fun manyNoticesAndOldOnes() {
        pair()
        wait("the first look") { home.store.lastNotice >= 0 }
        road.closed = true
        wait("the break") { !home.link.on }
        backend("tell", json("name" to name, "count" to 3, "hours" to 30, "title" to "旧"))
        backend("tell", json("name" to name, "count" to 60, "title" to "新"))
        road.closed = false
        // All are fetched, in rounds, and those of the day before yesterday are told in one. The
        // system itself shows only so many of one app.
        wait("the way back", 20) { home.link.on }
        val last = runBlocking { home.server.get("/notices").getLong("last") }
        wait("all of them", 20) { home.store.lastNotice == last }
        assertTrue(shown().none { it.startsWith("旧") } && shown().size >= 40)
        assertTrue("${shown().first()}", shown().first().startsWith("断开的时候错过了 3 条"))
        again()
        backend("tell", json("name" to name, "title" to "再"))
        wait("only the new one") { home.store.lastNotice == last + 1 }
    }

    @Test
    fun paymentsAreBookedOnceAndCanBeChanged() {
        pair()
        val at = Instant.now().minusSeconds(60)
        road.swallowed = "POST /api/money/notices"
        road.swallow = 1
        home.payment(PaymentNotice.WECHAT, "微信支付", "已支付¥32.00", at)
        wait("a try that got lost") { road.swallow == 0 }
        home.payment(PaymentNotice.ALIPAY, "交易提醒", "你已成功向巷口面馆付款18.50元", at.plusSeconds(30))
        wait("both are known", 20) { me.payments.waiting().isEmpty() }
        assertTrue(me.payments.seen().none { it.outcome == Payments.WAITS })
        wait("both are told") { shown().any { it == "已记账：支付宝付款 18.50 元|巷口面馆" } }
        me.book.show(true)
        wait("the page") { me.book.state.value.value != null }
        fun month() = me.book.state.value.value!!
        assertEquals(listOf(1850L, 3200L), month().entries.map { it.cents }.sorted())
        assertEquals(5050L, month().spent)
        val noodles = month().entries.first { it.payee == "巷口面馆" }
        // What the notice said is what was paid.
        me.changes.start { Month.change(it, noodles.id, json("cents" to 2000)) }
        wait("a refusal in words") { me.changes.said.value?.problem == true }
        me.changes.start { Month.change(it, noodles.id, json("text" to "两碗面", "category" to "人情")) }
        wait("the change") { month().entries.any { it.text == "两碗面" && it.category == "人情" } }
        me.changes.undo(me.changes.said.value!!.receipt!!)
        wait("it is taken back") { month().entries.none { it.text == "两碗面" } }
        me.changes.start { Month.change(it, noodles.id, json("kind" to Kind.MOVED_OUT.key)) }
        wait("it is no spending") { month().spent == 3200L }
        me.changes.start { Month.merge(it, month().entries.map { e -> e.id }) }
        wait("two different payments are not one") { me.changes.said.value?.problem == true || month().entries.size == 1 }
    }

    private fun photo(): ByteArray = ByteArrayOutputStream().also {
        Bitmap.createBitmap(300, 200, Bitmap.Config.ARGB_8888).apply { eraseColor(-0x10000) }.compress(Bitmap.CompressFormat.JPEG, 90, it)
    }.toByteArray()

    private fun pick(): Chosen {
        val uri = Uri.parse("content://gallery/1")
        shadowOf(app.contentResolver).registerInputStreamSupplier(uri) { photo().inputStream() }
        return runBlocking { me.pictures.load(uri, me.chat.outbox) }!!
    }

    @Test
    fun picturesGoWithTheirMessageEvenWhenTheServerLostThem() {
        pair()
        me.chat.show(true)
        // Uploaded, and then the message itself does not get through for a long time.
        road.swallowed = "POST /api/pictures"
        road.swallow = 1
        val chosen = pick()
        me.chat.say("这是什么", listOf(chosen))
        wait("the answer", 20) { said == listOf("这是什么", "好的。") }
        val picture = me.chat.state.value.messages.first().pictures.single()
        assertFalse("kept after it was sent", chosen.file.exists())
        assertNotNull(runBlocking { me.pictures.draw(picture) })
        // Fetched anew when the phone has thrown its copy away.
        Pictures.clear(app)
        assertNotNull(runBlocking { me.pictures.draw(picture) })

        road.closed = true
        wait("the break") { !home.link.on }
        me.chat.outbox.change { it + dev.personalagent.chat.Unsent("0b9c1d1e-5a51-4c5e-9d0c-5d1f0f7b8a11", "", listOf(pick().copy(uploaded = true))) }
        road.closed = false
        wait("the answer to a picture alone", 20) { said.size == 4 }
        assertEquals(1, me.chat.state.value.messages[2].pictures.size)
    }

    @Test
    fun theServerForgetsThePhone() {
        pair(wrongFirst = true)
        road.closed = true
        wait("the break") { !home.link.on }
        me.chat.say("还没发出去的话")
        backend("sign_out")
        road.closed = false
        wait("it is noticed", 20) { home.who.value == Home.Who.Nobody }
        // Paired again, as the same person: nothing has to be compared, and nothing is lost.
        home.pairing.begin()
        wait("the server is still known") { home.pairing.state.value.known }
        home.pairing.step(Pairing.Step.CODE)
        home.pairing.code(backend("code", json("name" to name)).getString("code"))
        home.pairing.pair()
        wait("paired again") { home.account != null }
        me.chat.show(true)
        wait("it is sent now", 20) { said == listOf("还没发出去的话", "好的。") }
    }

    /** Another app stood under this name on the phone, and this one came as its next version. */
    @Test
    fun theAppBeforeThisOneIsTakenOver() {
        // What it knew: the server, which the user has compared, and the key that is let in there.
        home.pairing.begin()
        wait("a key") { home.pairing.state.value.command != null }
        val command = home.pairing.state.value.command!!
        assertEquals("nothing is known yet", Pairing.Step.KEY, home.pairing.state.value.step)
        SshServer.up()
        val tunnel = Tunnel(home.store.knownHosts)
        tunnel.trust(tunnel.probe("127.0.0.1", SshServer.PORT))
        home.stop()
        app.getSharedPreferences(BuildConfig.STORE, 0).edit().clear().putString("host", "127.0.0.1").putInt("port", SshServer.PORT)
            .putString("device", "c2VhbGVk").putBoolean("payments", true).putString("shown", "1,2").putLong("update_told", 29_965_865).commit()
        val left = listOf(File(app.filesDir, "payments.json"), File(app.filesDir, "update/29965865.apk"), File(app.filesDir.parentFile, "app_webview/Cookies"))
        left.forEach {
            it.parentFile!!.mkdirs()
            it.writeText("old")
        }
        home = begun()
        left.forEach { assertFalse(it.path, it.exists()) }
        assertTrue(home.store.knowsServer && home.store.toldVersion == 0 && !home.store.payments)

        // Only the code is asked for. The server does not let the key in yet, and that is said.
        val pairing = home.pairing
        pairing.begin()
        wait("the last step") { pairing.state.value.step == Pairing.Step.CODE && pairing.state.value.command == command }
        val new = backend("new")
        pairing.code(new.getString("code"))
        pairing.pair()
        wait("why it does not work", 35) { pairing.state.value.problem?.contains("第 1 步") == true }
        SshServer.allow(command, road.port)
        pairing.pair()
        wait("being paired") { home.account != null }
        assertEquals(new.getString("name"), home.store.name)
        wait("being connected") { home.link.on }
    }

    @Test
    fun nothingOfOnePersonIsLeftForTheNext() {
        pair()
        me.chat.show(true)
        says(words("一"), words("这个回答没有等到说完。", hold = true))
        me.chat.say("第一句")
        wait("the first answer") { said.size == 2 }
        me.chat.say("第二句")
        wait("half of the second") { me.chat.state.value.live.values.any { it.text.isNotEmpty() } }
        val before = me
        home.store.payments = true
        val kept = File(app.filesDir, "account")
        assertTrue(kept.list()!!.toSet().containsAll(setOf("chat.json", "outbox.json", "awaited.json")))
        runBlocking { home.unpair() }
        backend("go")
        before.chat.sendDraft()
        Thread.sleep(500)
        assertFalse(kept.exists())
        assertTrue(home.account == null && home.store.name.isEmpty() && !home.store.payments && home.store.knowsServer)
        assertEquals(emptyList<String>(), shown())
        // The server forgot the phone as well, so the next one is a new one.
        home.pairing.begin()
        pair()
        me.chat.show(true)
        wait("an empty chat") { me.chat.state.value.loaded }
        assertEquals(emptyList<String>(), said)
    }

    @Test
    fun oneMessageTheServerBreaksOverHoldsUpNoOther() {
        pair()
        me.chat.show(true)
        road.fails = { "POST /api/messages" in it && "BROKEN" in it }
        me.chat.say("BROKEN")
        me.chat.say("后面的")
        wait("the other one") { said == listOf("后面的", "好的。") }
        val one = me.chat.outbox.waiting.value.single()
        assertTrue("$one", one.text == "BROKEN" && one.problem != null)
        road.fails = { false }
        me.chat.again(one.id)
        wait("it is sent as well") { said.size == 4 }
    }

    @Test
    fun whenNothingWorksOnTheServerAMessageOnlyWaits() {
        pair()
        road.fails = { "/api/messages" in it.lineSequence().first() }
        me.notices.reply(78, "帮我记一下", null)
        // Longer than it is tried when it is about this message only.
        wait("many tries") { road.failed >= 14 }
        val one = me.chat.outbox.waiting.value.single()
        assertNull("$one", one.problem)
        road.fails = { "POST /api/messages" in it }
        wait("only this one fails") { me.chat.outbox.waiting.value.single().problem != null }
        // Where it was typed it is said as well.
        wait("a word in the notification") { "没有发出去|点开看看，可以改了再发" in shown() }
    }

    @Test
    fun whatComesAfterTheAccountIsClosedIsNotTaken() {
        pair()
        home.store.payments = true
        val before = me
        runBlocking { home.unpair() }
        val taken = runBlocking { before.take { payments.take("com.tencent.mm", "微信支付", "已支付¥25.00", Instant.now()) } }
        assertFalse(taken)
        assertFalse(File(app.filesDir, "account").exists())
    }

    @Test
    fun aSecondPhotoWhileTheFirstIsRead() {
        pair()
        val (first, second) = List(2) { me.pictures.cameraFile() }
        val folder = File(app.cacheDir, "camera").apply { mkdirs() }
        listOf(first, second).forEach { File(folder, it.lastPathSegment!!).writeBytes(byteArrayOf(1)) }
        assertNull(runBlocking { me.pictures.load(first, me.chat.outbox) })
        assertEquals(listOf(second.lastPathSegment), folder.list()!!.toList())
    }

    @Test
    fun aVersionThatIsTooOldCanStillUpdateItself() {
        pair()
        backend("publish", json("code" to 9))
        backend("oldest", json("version" to BuildConfig.VERSION_CODE + 1))
        home.link.restart()
        wait("it is told") { home.link.state.value == Link.State.Broken(Link.Why.TOO_OLD) }
        assertNotNull("still paired", home.account)
        // By itself: nothing else works, so it does not wait for the next time to look.
        wait("the new version") { (home.updater.state.value as? Updater.State.Ready)?.code == 9 }
        // Looking whether it is there leaves the way alone, and trying again begins anew.
        runBlocking { home.link.probe() }
        assertEquals(Link.State.Broken(Link.Why.TOO_OLD), home.link.state.value)
        backend("oldest", json("version" to 1))
        home.link.poke()
        wait("all is well again") { home.link.on }
    }

    @Test
    fun aNewVersionIsFetchedAndChecked() {
        pair()
        backend("publish", json("code" to 7, "good" to false))
        // It has looked by itself already.
        wait("the first look") { home.updater.state.value !in listOf(Updater.State.Unknown, Updater.State.Looking) }
        assertNull(runBlocking { home.updater.look(fetch = true) })
        assertEquals("下载的文件不对", (home.updater.state.value as Updater.State.Failed).why)
        backend("publish", json("code" to 8))
        road.swallowed = "GET /api/phone/release/8"
        road.swallow = 1
        val ready = runBlocking { home.updater.look(fetch = true) ?: home.updater.look(fetch = true) }!!
        assertEquals("8 1.8 更快 140000", "${ready.code} ${ready.name} ${ready.news} ${ready.file.length()}")
        home.crashes.note(IllegalStateException("what the user was doing"), "1.0 (7)")
        assertFalse(home.crashes.waiting().single().readText().contains("what the user"))
        runBlocking { home.crashes.send(home.server) }
        assertEquals(emptyList<File>(), home.crashes.waiting())
    }

    @Test
    fun peopleAndNotes() {
        pair()
        says(
            tool("save_person", "name" to "周敏", "relation" to "姐姐", "days" to JSONArray(listOf(json("month" to 3, "day" to 20)))),
            tool("update_notes", "add" to JSONArray(listOf(json("text" to "在成都开花店", "about" to "姐姐"), json("text" to "不吃香菜")))),
            tool("save_person", "name" to "我", "days" to JSONArray(listOf(json("month" to 5, "day" to 9)))),
            words("记住了。"),
        )
        me.chat.show(true)
        me.chat.say("记住，我姐周敏 3 月 20 号生日，在成都开花店。我不吃香菜，生日 5 月 9 号")
        wait("the answer") { said.size == 2 }
        me.known.show(true)
        wait("the page") { me.known.state.value.value?.people?.isNotEmpty() == true }
        val memory = me.known.state.value.value!!
        val sister = memory.people.single()
        assertEquals("周敏 姐姐 生日 在成都开花店", "${sister.name} ${sister.relation} ${sister.days.single().what} ${sister.notes.single().text}")
        assertEquals("生日 5月9日", memory.days.single().let { "${it.what} ${it.date}" })
        val note: Note = memory.notes.single()
        me.changes.start { it.send("DELETE", "/memory/notes/${note.id}") }
        wait("it is forgotten") { me.known.state.value.value!!.notes.isEmpty() }
        me.changes.undo(me.changes.said.value!!.receipt!!)
        wait("it is back") { me.known.state.value.value!!.notes.singleOrNull()?.text == "不吃香菜" }
    }

    @Test
    fun plansMoneyAndTheSidesOfLife() {
        pair()
        says(
            tool("save_plan", "name" to "考驾照", "steps" to JSONArray(listOf("科目二", "科目三")), "done" to JSONArray(listOf("科目一"))),
            tool("save_plan", "name" to "减到 65 公斤", "target" to 65, "unit" to "公斤", "now" to 70, "less" to true),
            tool("save_balances", "places" to JSONArray(listOf(json("name" to "招商卡", "owed" to false, "amount" to 32000)))),
            words("都记下了。"),
        )
        me.chat.show(true)
        me.chat.say("帮我记三件事")
        wait("the answer") { said.size == 2 }
        (me.things + me.overview).forEach { it.show(true) }
        wait("the pages") { (me.things + me.overview).all { it.state.value.value != null } }
        fun plan(name: String) = me.plans.state.value.value!!.all.first { it.name == name }
        val test = plan("考驾照")
        assertEquals("科目一 true, 科目二 false, 科目三 false", test.steps.joinToString { "${it.text} ${it.done}" })
        me.changes.start { Plans.tick(it, test.steps[1], true) }
        wait("it is ticked off") { plan("考驾照").steps[1].done }
        me.changes.start { Plans.mark(it, plan("减到 65 公斤"), "68.5") }
        wait("it is lighter") { plan("减到 65 公斤").now == "68.5" }
        assertTrue(plan("减到 65 公斤").marks.first().what!!.contains("68.5"))
        me.changes.start { Plans.change(it, plan("减到 65 公斤"), "减到 64 公斤", LocalDate.now().plusDays(90), "64") }
        wait("it is another plan") { me.plans.state.value.value!!.all.any { it.name == "减到 64 公斤" && it.target == "64" && it.until != null } }
        me.changes.start { Plans.change(it, plan("减到 64 公斤"), "减到 64 公斤", null, "64") }
        wait("it has no last day") { plan("减到 64 公斤").until == null }

        val card = me.overview.state.value.value!!.places.single()
        me.changes.start { Overview.change(it, card, 3_150_000) }
        (listOf(me.findings, me.interests)).forEach { it.show(true) }
        wait("what is off at first") { me.findings.state.value.value?.on == false && me.interests.state.value.value?.on == false }
        me.changes.start { Findings.turn(it, true) }
        me.changes.start { Interests.turn(it, true) }
        wait("it is turned on") { me.findings.state.value.value?.on == true && me.interests.state.value.value?.on == true }
        wait("the other amount") { me.overview.state.value.value!!.places.single().cents == 3_150_000L }

        fun sides() = me.sides.state.value.value!!
        me.changes.start { Sides.make(it, "学车") }
        wait("the new side") { sides().all.any { it.name == "学车" && it.own } }
        val own = sides().all.first { it.own }
        me.changes.start { Sides.put(it, test.id, own.key) }
        wait("the plan is there") { sides().of(test.id) == own || sides().of(test.id)?.key == own.key }
        me.changes.start { Sides.change(it, own, "考驾照", "练车和考试") }
        wait("its other name") { sides().find(own.key)?.let { it.name == "考驾照" && it.about == "练车和考试" } == true }
        me.changes.start { Sides.remove(it, sides().find(own.key)!!) }
        wait("it is gone, and the plan is not") { sides().all.none { it.own } && plan("考驾照").steps.size == 3 }

        me.changes.start { Plans.end(it, plan("考驾照"), done = true) }
        wait("it has ended") { me.plans.state.value.value!!.ended.singleOrNull()?.done == true }
        me.changes.start { Plans.reopen(it, me.plans.state.value.value!!.ended.single()) }
        wait("it goes on") { me.plans.state.value.value!!.ended.isEmpty() }
    }

    @Test
    fun theWayIsOnlyForThisPhoneAndThisServer() {
        pair()
        val known = home.store.knownHosts.readText()
        // Somebody else answers in the server's place.
        SshServer.run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", "${app.filesDir}/other")
        val other = File(app.filesDir, "other.pub").readText().split(" ")
        home.store.knownHosts.writeText(known.split(" ").first() + " ${other[0]} ${other[1]}\n")
        home.link.restart()
        wait("the wrong server") { home.link.state.value == Link.State.Broken(Link.Why.WRONG_SERVER) }
        home.store.knownHosts.writeText(known)
        // It does not go on knocking at a door that is not the right one.
        home.link.poke()
        wait("the right one") { home.link.on }
        // Nothing but the one port can be reached, whatever the app asks for.
        Tunnel(home.store.knownHosts, serverPort = SshServer.PORT).open("127.0.0.1", SshServer.PORT, Keys(BuildConfig.STORE).identity()).use { way ->
            val got = runCatching { Socket("127.0.0.1", way.port).use { it.soTimeout = 2_000; it.getInputStream().read() } }.getOrDefault(-1)
            assertEquals(-1, got)
        }
        SshServer.run("bash", "/scripts/allow-phone.sh", "--revoke")
        home.link.restart()
        wait("a refusal") { home.link.state.value == Link.State.Broken(Link.Why.KEY_REFUSED) }
        assertNotNull("the pairing is not touched by that", home.account)
        val refused = ProcessBuilder("bash", "/scripts/allow-phone.sh", "ecdsa-sha2-nistp256 AAAA phone\nssh-ed25519 AAAA x").start()
        assertEquals(1, refused.waitFor())
    }

    @Test
    fun nobodyNeedsTheConnection() {
        pair()
        home.link.release("test")
        wait("it is let go") { home.link.state.value == Link.State.Off }
        home.link.hold("service")
        wait("it is back") { home.link.on }
    }
}
