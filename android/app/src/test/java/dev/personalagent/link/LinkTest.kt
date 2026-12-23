package dev.personalagent.link

import com.jcraft.jsch.JSchException
import dev.personalagent.link.Link.State
import dev.personalagent.link.Link.Why
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.mockwebserver.SocketPolicy
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.util.concurrent.atomic.AtomicInteger

class LinkTest {
    private val scope = CoroutineScope(Dispatchers.Default)
    private val web = MockWebServer()
    private val opened = AtomicInteger()
    private val closed = AtomicInteger()

    @Volatile
    private var answer: (String) -> MockResponse = { MockResponse().setBody("{}") }

    @Volatile
    private var updates: () -> MockResponse = { MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE) }

    @Volatile
    private var way: () -> Way? = { fake() }
    private val link = Link(scope, { way() }, { true }, Link.Times(listOf(30, 60), leaving = 100, probe = 400))
    private val server = Server({ link.port }, { "t" }, "1")

    private fun fake() = object : Way {
        override val port = web.port
        override val alive = true
        override fun close() { closed.incrementAndGet() }
    }.also { opened.incrementAndGet() }

    @Before
    fun start() {
        web.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest) =
                if (request.path!!.startsWith("/api/updates")) updates() else answer(request.path!!)
        }
        web.start()
        link.start(server)
    }

    @After
    fun stop() {
        scope.cancel()
        web.shutdown()
    }

    private fun await(state: State) = runBlocking { withTimeout(5_000) { link.state.first { it == state } } }

    private fun broken(why: Why) = await(State.Broken(why))

    @Test
    fun heldAndLetGo() {
        Thread.sleep(100)
        assertEquals("nobody asked for it", 0, opened.get())
        link.hold("a")
        link.hold("b")
        await(State.On)
        link.release("a")
        Thread.sleep(250)
        assertEquals(State.On, link.state.value)
        link.release("b")
        // Back before it was given up: the same one goes on.
        Thread.sleep(40)
        link.hold("a")
        Thread.sleep(200)
        assertEquals(State.On to 1, link.state.value to opened.get())
        link.release("a")
        await(State.Off)
        assertEquals(1, closed.get())
    }

    @Test
    fun everyReasonIsToldApart() {
        way = { null }
        link.hold("a")
        broken(Why.NO_SERVER)
        way = { throw JSchException("Auth fail for methods 'publickey'") }
        link.poke()
        broken(Why.KEY_REFUSED)
        // Somebody has to do something first. Until then the server is left alone.
        way = { throw Keys.Lost() }
        Thread.sleep(200)
        assertEquals(State.Broken(Why.KEY_REFUSED), link.state.value)
        link.poke()
        broken(Why.KEY_LOST)
        way = { throw JSchException("timeout: socket is not established") }
        broken(Why.AWAY)
        way = { fake() }
        answer = { MockResponse().setResponseCode(401) }
        broken(Why.SIGNED_OUT)
        answer = { MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST) }
        broken(Why.SILENT)
        answer = { MockResponse().setBody("{}") }
        await(State.On)
        link.restart()
        Thread.sleep(300)
        await(State.On)
        // Each way that was opened was closed again, but for the last.
        assertEquals(opened.get() - 1, closed.get())
    }

    @Test
    fun anOldVersionKeepsTheWayForItsUpdate() {
        updates = { MockResponse().setResponseCode(426) }
        link.hold("a")
        broken(Why.TOO_OLD)
        Thread.sleep(300)
        assertEquals(State.Broken(Why.TOO_OLD) to 1, link.state.value to opened.get())
        assertEquals(0, runBlocking { server.get("/phone/release") }.length())
        updates = { MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE) }
        link.restart()
        await(State.On)
    }

    @Test
    fun aDeadConnectionIsFoundByAsking() {
        link.hold("a")
        await(State.On)
        runBlocking { link.probe() }
        assertEquals(1, opened.get())
        answer = { MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE) }
        runBlocking { link.probe() }
        broken(Why.SILENT)
        answer = { MockResponse().setBody("{}") }
        await(State.On)
        assertTrue(opened.get() > 1)
    }
}

class GapsTest {
    @get:Rule
    val folder = TemporaryFolder()
    private val minute = 60_000L
    private val start = 1_000 * 24 * 60 * minute

    @Test
    fun minutesWithoutAConnection() {
        val gaps = Gaps(folder.root)
        assertEquals(null, gaps.offline(start))
        for (i in 0L..60) gaps.heard(start + i * minute)
        assertEquals(0 to start, gaps.offline(start + 61 * minute))
        // Half an hour away, in which the app itself was ended.
        val later = Gaps(folder.root)
        for (i in 90L..120) later.heard(start + i * minute)
        assertEquals(30 to start, later.offline(start + 120 * minute))
        assertEquals("still away", 50 to start, later.offline(start + 140 * minute))
        // A day later that is over and forgotten.
        val day = 24 * 60
        for (i in 121L..day + 100L) later.heard(start + i * minute)
        assertEquals(0, later.offline(start + (day + 100) * minute)!!.first)
    }
}
