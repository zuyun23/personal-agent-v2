package dev.personalagent.link

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SseReaderTest {
    @Test
    fun readsEventsAndSkipsComments() {
        val reader = SseReader()
        val lines = listOf(
            "retry: 5000", "", ": ping", "", "id: 7", "event: notice", "data: {\"a\":1}", "",
            "data: one", "data:two", "",
        )
        val events = lines.mapNotNull { reader.line(it) }
        assertEquals(
            listOf(
                SseReader.Event("7", "notice", "{\"a\":1}"),
                SseReader.Event("7", "message", "one\ntwo"),
            ),
            events,
        )
        assertNull(reader.line(""))
    }
}
