package dev.personalagent

import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.os.Looper
import androidx.core.content.FileProvider
import dev.personalagent.core.json
import dev.personalagent.link.Link
import dev.personalagent.setup.Pairing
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
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.shadows.ShadowLog
import java.io.File
import java.io.RandomAccessFile
import java.nio.channels.FileChannel
import java.time.Duration

/** What the tests against a real server share: the way to it, and what it should do. They run
 * with scripts/test-phone.sh. */
abstract class RealServer {
    protected val app: Application = RuntimeEnvironment.getApplication()
    protected val http = OkHttpClient()
    protected lateinit var road: Road

    /** There is one server, and the tests run in more than one process. */
    private var turn: FileChannel? = null
    protected lateinit var home: Home
    protected lateinit var name: String
    protected val me get() = home.account!!

    @Before
    fun start() {
        assumeTrue("only with scripts/test-phone.sh", PORT != null)
        turn = RandomAccessFile(File(System.getProperty("java.io.tmpdir"), "one-at-a-time"), "rw").channel.apply { lock() }
        FakeKeystore.install()
        FakeKeystore.kept.clear()
        // It remembers the app's folders, which are others in each test.
        (FileProvider::class.java.getDeclaredField("sCache").apply { isAccessible = true }.get(null) as MutableMap<*, *>).clear()
        road = Road(PORT!!)
        home = begun()
    }

    @After
    fun stop() {
        if (PORT == null) return
        home.stop()
        // What is still to be done on the main thread is thrown away between two tests. Compose
        // waits for it for ever then, and nothing that is drawn in the next one comes to rest.
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(200))
        road.shut()
        SshServer.stop()
        turn?.close()
        // What was survived has to be known all the same.
        assertEquals(emptyList<String>(), home.crashes.waiting().map { it.readText() })
    }

    protected open fun begun() = made(app, road.port).apply {
        link.hold("test")
        begin()
        runBlocking { awaitReady() }
    }

    /** The system ends the app, and it is opened again. */
    protected fun again() {
        home.stop()
        home = begun()
    }

    /** All at once, as the system does it. */
    protected fun Home.stop() {
        account?.scope?.cancel()
        scope.cancel()
    }

    protected fun backend(what: String, body: Any = JSONObject()): JSONObject {
        val request = Request.Builder().url("http://127.0.0.1:$PORT/test/$what").post(body.toString().toRequestBody("application/json".toMediaType())).build()
        return http.newCall(request).execute().use {
            val said = it.body!!.string()
            check(it.isSuccessful) { "$what: $said" }
            JSONObject(said)
        }
    }

    protected fun says(vararg answers: JSONObject) = backend("says", JSONArray(answers.toList()))

    protected fun words(text: String, hold: Boolean = false) = json("text" to text, "hold" to hold)

    protected fun tool(name: String, vararg with: Pair<String, Any?>) =
        json("calls" to JSONArray(listOf(json("name" to name, "with" to json(*with)))))

    protected fun wait(what: String, seconds: Int = 12, until: () -> Boolean) {
        val end = System.nanoTime() + seconds * 1_000_000_000L
        while (!until()) {
            check(System.nanoTime() < end) { "$what: did not happen. link ${home.link.state.value}, chat ${home.account?.chat?.state?.value}, waiting ${home.account?.chat?.outbox?.waiting?.value}, ${home.pairing.state.value.problem}, ${home.account?.book?.state?.value}, ${ShadowLog.getLogsForTag("Link").lastOrNull()?.throwable}" }
            shadowOf(Looper.getMainLooper()).idle()
            Thread.sleep(20)
        }
    }

    protected fun pair(wrongFirst: Boolean = false) {
        val new = backend("new")
        name = new.getString("name")
        val pairing = home.pairing
        pairing.begin()
        wait("a key") { pairing.state.value.command != null }
        val printed = SshServer.allow(pairing.state.value.command!!, road.port)
        pairing.step(Pairing.Step.SERVER)
        pairing.host("127.0.0.1")
        pairing.port("${SshServer.PORT}")
        pairing.connect()
        wait("the server's key") { pairing.state.value.probe != null }
        // What the user compares.
        assertTrue(printed, pairing.state.value.probe!!.fingerprint in printed)
        pairing.same()
        wait("the last step") { pairing.state.value.step == Pairing.Step.CODE && !pairing.state.value.busy }
        if (wrongFirst) {
            pairing.code("AAAA-BBBB")
            pairing.pair()
            wait("a refusal") { pairing.state.value.problem != null }
            assertNull(home.account)
        }
        pairing.code(new.getString("code"))
        pairing.pair()
        wait("being paired") { home.account != null }
        wait("being connected") { home.link.on }
        assertEquals(name, home.store.name)
    }

    protected val said get() = me.chat.state.value.messages.map { it.text }
    protected val notifications get() = app.getSystemService(NotificationManager::class.java)
    protected fun shown(): List<String> = notifications.activeNotifications.sortedBy { it.id }.map { "${it.notification.title}|${it.notification.text}" }
    protected val Notification.title get() = extras.getCharSequence(Notification.EXTRA_TITLE)
    protected val Notification.text get() = extras.getCharSequence(Notification.EXTRA_TEXT)

    companion object {
        val PORT = System.getenv("AGENT_SERVER")?.toIntOrNull()

        fun made(app: Application, port: Int) =
            Home(app, port, Link.Times(pauses = listOf(200, 400), leaving = 300, probe = 1_500), Account.Pace(listOf(200, 300), follow = 60))
    }
}
