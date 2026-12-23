package dev.personalagent.link

/** Server-sent events, read a line at a time (the stream format, without the reconnection,
 * which [Link] and the chat do themselves). */
class SseReader {
    data class Event(val id: String?, val type: String, val data: String)

    private var id: String? = null
    private var type = "message"
    private val data = StringBuilder()

    /** One line without its newline; returns an event when a blank line completes one. */
    fun line(line: String): Event? {
        if (line.isEmpty()) {
            if (data.isEmpty()) {
                type = "message"
                return null
            }
            val event = Event(id, type, data.removeSuffix("\n").toString())
            type = "message"
            data.setLength(0)
            return event
        }
        if (line.startsWith(":")) return null
        val colon = line.indexOf(':')
        val field = if (colon < 0) line else line.substring(0, colon)
        var value = if (colon < 0) "" else line.substring(colon + 1)
        if (value.startsWith(" ")) value = value.substring(1)
        when (field) {
            "id" -> id = value
            "event" -> type = value
            "data" -> data.append(value).append('\n')
        }
        return null
    }
}
