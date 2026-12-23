package dev.personalagent.link

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.mockwebserver.SocketPolicy
import java.io.Closeable
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicInteger

/** A server inside the test and a connection to it, for what needs both and no phone. */
class Here : Closeable {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val web = MockWebServer()

    /** What was asked, without the asking whether anybody is there. */
    val asked = CopyOnWriteArrayList<RecordedRequest>()

    @Volatile
    var answer: (RecordedRequest) -> MockResponse = { MockResponse().setBody("{}") }

    /** As in a tunnel under the sea. */
    @Volatile
    var away = false
    val link = Link(scope, { fake() }, { true }, Link.Times(listOf(20, 40), leaving = 50, probe = 200))
    val server = Server({ link.port }, { "t" }, "1")
    val odd = CopyOnWriteArrayList<Throwable>()
    val workers = Workers(scope, link, listOf(20, 40, 80), odd = { odd += it })

    private fun fake() = object : Way {
        override val port = web.port
        override val alive get() = !away
        override fun close() {}
    }

    init {
        web.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.path!!
                return when {
                    away -> MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST)
                    path.startsWith("/api/updates") -> MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE)
                    path == "/api/health" -> MockResponse().setBody("{}")
                    else -> {
                        asked += request
                        answer(request)
                    }
                }
            }
        }
        web.start()
        link.start(server)
        link.hold("test")
        // Whoever has work is asked when the connection is there. After that it is quiet.
        val first = AtomicInteger()
        workers.worker { first.incrementAndGet() }
        wait("the connection") { first.get() > 0 }
    }

    fun wait(what: String, until: () -> Boolean) {
        val end = System.nanoTime() + 5_000_000_000
        while (!until()) {
            check(System.nanoTime() < end) { "$what: did not happen. ${link.state.value}, asked ${asked.map { it.path }}, odd $odd" }
            Thread.sleep(5)
        }
    }

    override fun close() {
        scope.cancel()
        web.shutdown()
    }
}
