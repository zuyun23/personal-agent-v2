package dev.personalagent

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.Looper
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.ComposeTimeoutException
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTextReplacement
import androidx.core.graphics.Insets
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import dev.personalagent.chat.Pictures
import dev.personalagent.core.json
import dev.personalagent.notify.Notices
import dev.personalagent.pages.At
import dev.personalagent.pages.money.Looking
import dev.personalagent.tray.Tray
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.GraphicsMode
import java.time.YearMonth

/** The app as it is, but for the port it asks for on the server. */
class TestApp : App() {
    override fun make() = RealServer.made(this, port)

    companion object {
        var port = 1
    }
}

/** The window, touched and read like a user does, with the real server behind it. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(application = TestApp::class, sdk = [34], qualifiers = "w393dp-h851dp-xxhdpi")
class WholeAppWindowTest : RealServer() {
    @get:Rule
    val compose = createEmptyComposeRule()

    /** The one the application made: its window, service and listener all use that. */
    override fun begun(): Home {
        // The application was made before the way there was known.
        TestApp.port = road.port
        val application = app as TestApp
        val fresh = RealServer.made(application, road.port)
        App::class.java.getDeclaredField("home").apply { isAccessible = true }.set(application, fresh)
        return fresh.apply { begin() }
    }

    private fun see(text: String, seconds: Int = 12) = try {
        compose.waitUntil(seconds * 1000L) { compose.onAllNodesWithText(text, substring = true).fetchSemanticsNodes().isNotEmpty() }
    } catch (e: ComposeTimeoutException) {
        val there = compose.onAllNodes(SemanticsMatcher.keyIsDefined(SemanticsProperties.Text)).fetchSemanticsNodes()
            .flatMap { it.config[SemanticsProperties.Text] }.joinToString(" | ")
        throw AssertionError("$text: not seen. link ${home.link.state.value}, there is: $there", e)
    }

    private fun touch(text: String) = compose.onAllNodesWithText(text).onFirst().performClick()

    @Test
    fun fromPairingToEveryPage() {
        val kept = Bundle()
        Robolectric.buildActivity(MainActivity::class.java).setup().use { window ->
            see("让服务器认识这台手机")
            pair()
            // The first thing to see is what the system has to allow.
            see("提醒能准时到")
            compose.onNodeWithContentDescription("返回").performClick()
            see("想到什么就说什么")
            says(
                json(
                    "calls" to JSONArray(
                        listOf(
                            json("name" to "save_reminder", "with" to json("text" to "取快递", "kind" to "once", "in_minutes" to 90)),
                            json("name" to "save_person", "with" to json("name" to "周敏", "relation" to "姐姐")),
                        ),
                    ),
                ),
                words("记下了，**一个半小时**后提醒你。"),
            )
            compose.onNode(hasSetTextAction()).performTextInput("一个半小时后提醒我取快递。周敏是我姐")
            compose.onNodeWithContentDescription("发送").performClick()
            see("记下了，一个半小时后提醒你。")
            see("撤销")
            compose.save("window-chat")
            touch("提醒")
            see("取快递")
            compose.onNodeWithContentDescription("完成：取快递").performClick()
            see("做完了：取快递")
            see("没有要提醒的事")
            touch("撤销")
            see("已撤销")
            see("取快递")
            touch("关于我")
            see("身边的人")
            compose.save("window-about")

            // A block of one's own: it opens, is empty, and can be taken back from there.
            compose.onNodeWithText("新建一块").performScrollTo().performClick()
            see("建好")
            compose.onNode(hasSetTextAction()).performTextInput("装修")
            touch("建好")
            see("还没有和“装修”有关的事")
            see("撤销")
            compose.save("window-topic")
            // A reminder is put there.
            touch("提醒")
            touch("取快递")
            compose.onNodeWithText("放在：", substring = true).performClick()
            see("哪儿也不放")
            compose.onAllNodesWithText("装修").onLast().performClick()
            see("撤销")
            // Back below 关于我 it is still the page that was left.
            touch("关于我")
            see("取快递")
            touch("改名、去掉")
            see("不要这一块了")
            touch("不要这一块了")
            see("比如装修、考驾照")
            see("撤销")
            touch("撤销")
            see("已撤销")
            compose.onNodeWithContentDescription("返回").assertDoesNotExist()

            // It is above what is seen now.
            compose.onNodeWithText("在对话里说“午饭 25”就行", substring = true).performScrollTo().performClick()
            touch("账目")
            see("这个月还没有记账")
            compose.onNodeWithContentDescription("返回").performClick()
            touch("账目")
            see("这个月还没有记账")
            touch("总览")
            compose.onNodeWithContentDescription("返回").performClick()
            see("比如装修、考驾照")

            // Of a change that is answered when the user is in the chat already, it is said there.
            wait("everything is read") { me.reminders.state.value.fresh }
            val one = me.reminders.state.value.value!!.single()
            touch("对话")
            see("记下了，一个半小时后提醒你。")
            // Touched twice, it is done once, and that is what is said.
            repeat(2) { me.tick(one) }
            see("做完了：取快递")
            me.reminders.show(true)
            wait("it is read again") { me.reminders.state.value.fresh }
            me.reminders.show(false)
            assertEquals(false, me.changes.said.value?.problem)
            // The chat has some of its own.
            compose.onAllNodesWithText("撤销").onLast().performClick()
            see("已撤销")

            // A payment leads to the month it is in, not to the one looked at before.
            me.look(Looking(YearMonth.now().minusMonths(3), "餐饮"))
            window.newIntent(Intent(Tray.OPEN).putExtra(Tray.PAGE, At.BOOK))
            see("这个月还没有记账")
            assertNull(me.month.value ?: me.only.value)

            // A notification opens the page it is about, and another app shares into the chat.
            window.newIntent(Intent(Tray.OPEN).putExtra(Tray.PAGE, At.REMINDERS))
            see("取快递")
            window.newIntent(Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, "https://a.example/菜谱"))
            see("https://a.example/菜谱")
            // Turned round, it is not taken a second time.
            window.recreate()
            see("https://a.example/菜谱")
            assertEquals("https://a.example/菜谱", me.chat.draft.value.text)

            // Nothing is drawn under the system's bar.
            val bars = WindowInsetsCompat.Builder().setInsets(WindowInsetsCompat.Type.statusBars(), Insets.of(0, 120, 0, 0))
                .setInsets(WindowInsetsCompat.Type.navigationBars(), Insets.of(0, 0, 0, 60)).build()
            ViewCompat.dispatchApplyWindowInsets(window.get().window.decorView, bars)
            compose.waitForIdle()
            val heading = SemanticsMatcher.keyIsDefined(SemanticsProperties.Heading)
            val top = compose.onAllNodes(heading).onFirst().fetchSemanticsNode().boundsInRoot.top
            assertTrue("the title begins at $top", top >= 120)
            compose.save("window-bars")

            // The system ends the app behind the user's back: they come back to where they were.
            touch("关于我")
            // First to where they were below it, then to its first page.
            see("这个月还没有记账")
            touch("关于我")
            compose.onNodeWithText("新建一块").performScrollTo().performClick()
            see("建好")
            compose.onNode(hasSetTextAction()).performTextInput("考驾")
            window.saveInstanceState(kept)
        }
        again()
        Robolectric.buildActivity(MainActivity::class.java).setup(kept).use {
            see("建好")
            see("考驾")
            compose.onNode(hasSetTextAction()).performTextReplacement("考驾照")
            // Before that it would only say that there is no way to the server.
            wait("being connected again") { home.link.on }
            touch("建好")
            see("还没有和“考驾照”有关的事")

            // That it has gone is read before the answer comes: the user is led away all the same.
            road.swallowed = "DELETE /api/topics"
            road.swallow = 1
            touch("改名、去掉")
            see("不要这一块了")
            touch("不要这一块了")
            see("比如装修、考驾照")
            assertEquals(0, road.swallow)
        }
    }

    @Test
    fun theServiceAndTheAlarm() {
        // Instead of the window.
        home.link.hold("test")
        pair()
        home.link.release("test")
        val service = Robolectric.buildService(PushService::class.java, Intent()).create().startCommand(0, 1)
        wait("the service holds the connection") { home.link.on }
        notifications.cancel(5)
        home.tray.show(5, "下雨了", presses = listOf(Tray.Press("x", "y")))
        val typed = Intent().setAction(Notices.REPLY).putExtra(Tray.ID, 5)
        androidx.core.app.RemoteInput.addResultsToIntent(
            arrayOf(androidx.core.app.RemoteInput.Builder("typed").build()), typed, android.os.Bundle().apply { putCharSequence("typed", "几点停") },
        )
        says(words("六点停。"))
        service.get().onStartCommand(typed, 0, 2)
        wait("the answer in the notification") { "回复|六点停。" in shown() }
        // By way of the system: only then is there something to tell that it is done.
        app.sendBroadcast(Intent(app, Waker::class.java))
        shadowOf(Looper.getMainLooper()).idle()
        // Signed out meanwhile: what is pressed on an old notification is answered, and the
        // service ends.
        runBlocking { home.unpair() }
        home.tray.show(6, "吃药")
        service.get().onStartCommand(Intent().setAction(Notices.PRESS).putExtra(Tray.ID, 6), 0, 3)
        wait("a word about it") { shown().any { it.startsWith("没有处理") } }
        assertTrue(shadowOf(service.get()).isStoppedBySelf)
        service.destroy()
        wait("nobody holds it any more") { home.link.state.value == dev.personalagent.link.Link.State.Off }
        assertNull(Pictures.sharedText(Intent(Intent.ACTION_VIEW)))
        val own = Intent(Intent.ACTION_SEND).putExtra(Intent.EXTRA_STREAM, Uri.parse("content://${app.packageName}.files/update/1.apk"))
        assertEquals(emptyList<Uri>(), Pictures.shared(own, app.packageName))
    }
}
