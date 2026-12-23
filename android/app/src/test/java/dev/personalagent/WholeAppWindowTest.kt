package dev.personalagent

import android.content.Intent
import android.net.Uri
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.core.graphics.Insets
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import dev.personalagent.chat.Pictures
import dev.personalagent.core.json
import dev.personalagent.notify.Notices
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

    private fun see(text: String, seconds: Int = 12) = compose.waitUntil(seconds * 1000L) {
        compose.onAllNodesWithText(text, substring = true).fetchSemanticsNodes().isNotEmpty()
    }

    private fun touch(text: String) = compose.onAllNodesWithText(text).onFirst().performClick()

    @Test
    fun fromPairingToEveryPage() {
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
                            json("name" to "save_reminder", "with" to json("text" to "取快递", "in_minutes" to 90)),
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
            touch("记忆")
            see("周敏")
            touch("账本")
            see("这个月还没有记账")

            // A notification opens the page it is about, and another app shares into the chat.
            window.newIntent(Intent(Tray.OPEN).putExtra(Tray.PAGE, Place.REMINDERS.key))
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
        Waker().onReceive(app, Intent())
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
