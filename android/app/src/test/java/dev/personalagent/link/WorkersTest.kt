package dev.personalagent.link

import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.mockwebserver.MockResponse
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicInteger

class WorkersTest {
    private val here = Here()
    private val done = AtomicInteger()

    @After
    fun stop() = here.close()

    private fun fails(status: Int, times: Int) {
        val left = AtomicInteger(times)
        here.answer = { if (left.getAndDecrement() > 0) MockResponse().setResponseCode(status).setBody("{}") else MockResponse().setBody("{}") }
    }

    private fun worker() = here.workers.worker {
        here.server.post("/x")
        done.incrementAndGet()
    }

    @Test
    fun itGoesOnUntilItIsDone() {
        fails(503, 5)
        val worker = worker()
        worker.ask()
        runBlocking { worker.finished() }
        assertEquals(1 to 6, done.get() to here.asked.size)
    }

    @Test
    fun whatWillNotPassWaitsUntilItIsAskedForAgain() {
        fails(409, 1)
        val worker = worker()
        worker.ask()
        runBlocking { worker.finished() }
        Thread.sleep(200)
        assertEquals(0 to 1, done.get() to here.asked.size)
        worker.ask()
        here.wait("the second time") { done.get() == 1 }
    }

    @Test
    fun whoWaitsForWorkDoesNotOutliveIt() {
        fails(503, 1_000)
        val worker = worker()
        worker.ask()
        assertNull(runBlocking { withTimeoutOrNull(100) { worker.finished() } })
        here.scope.cancel()
        assertNotNull(runBlocking { withTimeoutOrNull(2_000) { worker.finished() } })
    }

    @Test
    fun oneThatBreaksTheServerDoesNotHoldUpTheOthers() {
        val waiting = CopyOnWriteArrayList(listOf("broken", "refused", "good", "better"))
        val heals = AtomicInteger(2)
        here.answer = {
            when (it.path!!.substringAfterLast('/')) {
                "broken" -> MockResponse().setResponseCode(if (heals.getAndDecrement() > 0) 500 else 200).setBody("{}")
                "refused" -> MockResponse().setResponseCode(409).setBody("""{"detail":"不行"}""")
                else -> MockResponse().setBody("{}")
            }
        }
        val refused = CopyOnWriteArrayList<String>()
        val worker = here.workers.worker {
            oneByOne(waiting, { one, trouble -> refused += "$one ${trouble.words}"; waiting -= one }) {
                here.server.post("/$it")
                waiting -= it
            }
        }
        worker.ask()
        runBlocking { worker.finished() }
        assertEquals(listOf("broken", "refused", "good", "better", "broken", "broken"), here.asked.map { it.path!!.substringAfterLast('/') })
        assertEquals(listOf("refused 不行") to emptyList<String>(), refused.toList() to waiting.toList())
    }

    @Test
    fun aMistakeInTheProgramEndsNothing() {
        val tries = AtomicInteger()
        // The second is what a picture too large for the memory looks like.
        val worker = here.workers.worker { if (tries.incrementAndGet() == 1) error("never") else if (tries.get() == 2) throw OutOfMemoryError("never") }
        val other = worker()
        worker.ask()
        other.ask()
        runBlocking { worker.finished(); other.finished() }
        assertEquals(listOf("never", "never"), here.odd.map { it.message })
    }

    @Test
    fun withoutAConnectionNothingIsTried() {
        here.away = true
        runBlocking { here.link.probe() }
        here.wait("the break") { !here.link.on }
        val worker = worker()
        worker.ask()
        assertNull(runBlocking { withTimeoutOrNull(300) { worker.finished() } })
        assertEquals(0, here.asked.size)
        here.away = false
        here.wait("it is done by itself") { done.get() > 0 }
    }
}
