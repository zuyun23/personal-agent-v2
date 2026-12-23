package dev.personalagent.chat

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.time.Instant

class OutboxTest {
    @get:Rule
    val folder = TemporaryFolder()
    private val at = Instant.ofEpochMilli(1_000)

    private fun opened() = Outbox(folder.root) { it() }.apply { load() }

    @Test
    fun whatWaitsOutlivesTheApp() {
        val outbox = opened()
        val picture = outbox.keep(byteArrayOf(1), 30, 20)
        outbox.change { it + Unsent("a", "一", listOf(picture), at, notification = 7) + Unsent("b", "二", at = at, problem = "太长") }
        assertEquals(outbox.waiting.value, opened().waiting.value)
        // Its picture goes when the message has arrived, and not before.
        outbox.remove("b")
        assertTrue(picture.file.exists())
        outbox.remove("a")
        assertFalse(picture.file.exists())
    }

    @Test
    fun backToBeingWritten() {
        val outbox = opened()
        val picture = outbox.keep(byteArrayOf(1), 30, 20)
        outbox.change { it + Unsent("a", "一", listOf(picture), at) }
        val one = outbox.take("a")!!
        assertNull(outbox.take("a"))
        val draft = Draft(one.text, one.pictures)
        outbox.keepDraft(draft)
        val later = opened()
        assertEquals(draft, later.draft())
        assertEquals(emptyList<Unsent>(), later.waiting.value)
        val stray = later.keep(byteArrayOf(2), 1, 1)
        later.tidy(draft.pictures)
        assertTrue(picture.file.exists() && !stray.file.exists())
        later.keepDraft(Draft())
        assertNull(opened().draft())
    }

    @Test
    fun aBrokenFileIsAnEmptyOne() {
        folder.newFile("outbox.json").writeText("[{\"id\":")
        assertEquals(emptyList<Unsent>(), opened().waiting.value)
        // One that is not understood does not take the others with it.
        opened().change { listOf(Unsent("a", "一", at = at), Unsent("b", "二", at = at)) }
        val file = java.io.File(folder.root, "outbox.json")
        file.writeText(file.readText().replace("\"id\":\"a\"", "\"name\":\"a\""))
        assertEquals(listOf("二"), opened().waiting.value.map { it.text })
    }

    @Test
    fun whatIsNotOnTheDiskYetIsPutThereAtTheEnd() {
        val outbox = Outbox(folder.root) {}
        outbox.change { it + Unsent("a", "一", at = at) }
        assertEquals("on screen at once", 1, outbox.waiting.value.size)
        assertEquals(0, opened().waiting.value.size)
        outbox.close(Draft("还没写完"))
        assertEquals("一" to "还没写完", opened().waiting.value.single().text to opened().draft()!!.text)
    }
}
