package dev.personalagent.pages

import dev.personalagent.core.cents
import dev.personalagent.core.number
import dev.personalagent.core.yuan
import dev.personalagent.link.Here
import dev.personalagent.pages.money.Scale
import dev.personalagent.pages.money.comparing
import dev.personalagent.pages.money.range
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.time.LocalDate
import java.time.YearMonth
import java.util.concurrent.atomic.AtomicInteger

/** What the pages stand on: reading, changing, amounts. */
class PagesTest {
    private val here = Here()
    private val reads = AtomicInteger()
    private var value = "a"
    private val page = Page(here.workers) { reads.incrementAndGet().let { here.server.get("/thing"); value } }
    private val changes = Changes(here.scope, here.server) { page.again() }

    @After
    fun stop() = here.close()

    private fun receipt(id: Int) = """{"receipt":{"id":$id,"text":"改了","undone":false,"can_undo":true}}"""

    @Test
    fun oneComesBeforeTheOtherLeaves() {
        page.show(true)
        here.wait("the first") { page.state.value.fresh }
        // The next page shows it too, and only then the first one goes.
        page.show(true)
        page.show(false)
        value = "b"
        page.again()
        here.wait("it is read again") { page.state.value.value == "b" }
        page.show(false)
        val before = reads.get()
        page.again()
        Thread.sleep(100)
        assertEquals("nobody looks", before, reads.get())
        assertEquals(false, page.state.value.fresh)
        page.show(true)
        here.wait("somebody looks") { page.state.value.fresh }
    }

    @Test
    fun whatWasBeingReadWhenSomethingChangedIsNotFresh() {
        val gate = CompletableDeferred<Unit>()
        val slow = Page(here.workers) { if (reads.incrementAndGet() == 1) gate.await(); value }
        slow.show(true)
        here.wait("it is being read") { reads.get() == 1 }
        slow.again()
        gate.complete(Unit)
        here.wait("it is read twice") { reads.get() == 2 && slow.state.value.fresh }
    }

    @Test
    fun theLastValueStaysWhenTheNextCannotBeRead() {
        page.show(true)
        here.wait("the first") { page.state.value.value == "a" }
        here.answer = { MockResponse().setResponseCode(500).setBody("{}") }
        page.again()
        here.wait("a problem") { page.state.value.problem != null }
        assertEquals("a", page.state.value.value)
        val both = together(page.state.value, Page.State("x", fresh = true)) { "all" }
        assertEquals("all" to page.state.value.problem, both.value to both.problem)
        assertNull(together(page.state.value, Page.State<String>()) { "all" }.value)
    }

    @Test
    fun aChangeSaysWhatWasDoneOrWhyNot() = runBlocking {
        here.answer = { MockResponse().setBody(if (it.method == "GET") "{}" else receipt(7)) }
        assertNull(changes.make { it.post("/x") })
        assertEquals(7L, changes.said.value!!.receipt!!.id)
        here.answer = { MockResponse().setResponseCode(409).setBody("""{"detail":"已经有“装修”了"}""") }
        assertEquals("已经有“装修”了", changes.make { it.post("/x") })
        assertEquals("the last receipt can still be taken back", 7L, changes.said.value!!.receipt!!.id)
        here.answer = { MockResponse().setBody("""{"receipt":null}""") }
        assertNull(changes.make("本来就是这样") { it.post("/x") })
        assertEquals("本来就是这样", changes.said.value!!.text)
        here.answer = { MockResponse().setBody("""{"receipt":null,"said":"本来就放在这里"}""") }
        assertNull(changes.make("别的") { it.post("/x") })
        assertEquals("本来就放在这里", changes.said.value!!.text)
    }

    @Test
    fun itGoesOnWhenWhoAskedHasLeft() {
        val gate = CompletableDeferred<Unit>()
        val began = CompletableDeferred<Unit>()
        here.answer = { MockResponse().setResponseCode(409).setBody("""{"detail":"不行"}""") }
        runBlocking {
            val asked = launch { changes.make { began.complete(Unit); gate.await(); it.post("/x") } }
            began.await()
            asked.cancel()
            asked.join()
            gate.complete(Unit)
        }
        here.wait("it is said on the page") { changes.said.value?.let { it.text == "不行" && it.problem } == true }
        assertEquals(emptyList<Throwable>(), here.odd.toList())
    }

    @Test
    fun amounts() {
        assertEquals(listOf("0", "12.05", "1,234.50", "−3", "1,000,000"), listOf(0L, 1205, 123450, -300, 100_000_000).map(::yuan))
        assertEquals(listOf(1250L, 123400L, null, null, null, null), listOf("12.5", "1,234", "0", "1.234", "-3", "一百").map { cents(it) })
        assertEquals(0L, cents("0", least = 0))
        assertEquals(listOf("68.5", "70", "0", "0.125", null, null), listOf(" 68.50", "070", "0", "0.125", "1.2345", "").map(::number))
    }

    @Test
    fun whatIsSaidOfTheMonths() {
        val today = LocalDate.of(2026, 3, 11)
        val months = listOf(YearMonth.of(2025, 12), YearMonth.of(2026, 1), YearMonth.of(2026, 2))
        assertEquals("2025年12月到2月", range(months, today))
        assertEquals("1月、2月", range(months.drop(1), today))
        assertEquals("2025年12月、2月", range(listOf(months[0], months[2]), today))
        val going = dev.personalagent.Made.overview.month!!
        val compared = going.compared!!
        assertEquals("到11日，比2月同期少 86.50", comparing(going.copy(compared = compared.copy(now = 1_350, before = 10_000)), today).first())
        assertEquals(listOf("和2月同期一样"), comparing(going.copy(ends = emptyList(), compared = compared.copy(now = 5, before = 5)), today))
        assertEquals(listOf("微信的记录到昨天"), comparing(going.copy(compared = null), today))
    }

    @Test
    fun howHighThePicturesGo() {
        assertEquals(listOf("2,000", "4,000"), Scale(356_000).let { listOf(it.words(1), it.words(2)) })
        assertEquals(listOf("8,000", "1.6万"), Scale(1_250_000).let { listOf(it.words(1), it.words(2)) })
        assertEquals(listOf("0.5", "1"), Scale(0).let { listOf(it.words(1), it.words(2)) })
        assertEquals(0f, Scale(100).share(-50))
    }
}
