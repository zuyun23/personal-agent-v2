package dev.personalagent.link

import dev.personalagent.core.Disk
import dev.personalagent.core.json
import java.io.File

/** When the phone could not hear from the server, for the user to see whether reminders get
 * through. It also counts the time in which the system had ended the app. */
class Gaps(folder: File) {
    private val disk = Disk(File(folder, "gaps.json"))
    private var written = 0L

    /** Called at every sign of life. Written once a minute, or when there was a gap. */
    @Synchronized
    fun heard(at: Long) {
        if (at - written < MINUTE) return
        val before = disk.read()
        val last = before.lastOrNull()?.getLong("to") ?: at
        val items = when {
            before.isEmpty() -> listOf(span(at, at))
            // Heard without a break: the last span grows.
            at - last <= MISSED -> before.dropLast(1) + span(before.last().getLong("from"), at)
            else -> before + span(at, at)
        }
        disk.write(items.filter { it.getLong("to") > at - DAY })
        written = at
    }

    /** Minutes without a connection in the last 24 hours, and since when that is known. */
    fun offline(now: Long): Pair<Int, Long>? {
        val spans = disk.read().map { it.getLong("from") to it.getLong("to") }
        val since = maxOf(spans.firstOrNull()?.first ?: return null, now - DAY)
        val on = spans.sumOf { (from, to) -> (to - maxOf(from, since)).coerceAtLeast(0) }
        // What is still going on has not been written yet.
        val current = (now - spans.last().second).takeIf { it <= MISSED } ?: 0
        return ((now - since - on - current) / MINUTE).toInt().coerceAtLeast(0) to since
    }

    fun clear() = disk.clear()

    private fun span(from: Long, to: Long) = json("from" to from, "to" to to)

    private companion object {
        const val MINUTE = 60_000L
        const val MISSED = 5 * MINUTE
        const val DAY = 24 * 60 * MINUTE
    }
}
