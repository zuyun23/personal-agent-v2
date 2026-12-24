package dev.personalagent.pages.reminders

import dev.personalagent.core.json
import dev.personalagent.core.list
import dev.personalagent.core.text
import dev.personalagent.link.Server
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId

data class Reminder(
    val id: String,
    /** A reminder; a "todo" has no time; a "task" is something the assistant does by itself. */
    val kind: String,
    val text: String,
    val instruction: String?,
    val repeats: String?,
    val next: Instant?,
    val told: Instant?,
    /** [told] as the server wrote it, for [Seen]. */
    val toldAs: String? = null,
) {
    val waits: Boolean get() = told != null && kind != "task"

    /** Before its time a repeating one has nothing to tick off. */
    val canBeDone: Boolean get() = kind != "task" && (waits || repeats == null)

    /** What was on the screen when something was done with it. It may be yesterday's, or the
     * same button once more after an answer that got lost; the server then says so. */
    class Seen(val notice: Long? = null, val told: String? = null)

    companion object {
        fun of(json: JSONObject) = Reminder(
            json.getString("id"), json.getString("kind"), json.getString("text"), json.text("instruction"),
            json.text("repeats"), json.text("next")?.let(::instant), json.text("told")?.let(::instant), json.text("told"),
        )

        private fun instant(text: String) = OffsetDateTime.parse(text).toInstant()

        suspend fun read(server: Server): List<Reminder> = server.get("/reminders").list("reminders").map(::of)

        suspend fun end(server: Server, id: String, done: Boolean, seen: Seen): JSONObject =
            server.post("/reminders/$id/end", json("why" to if (done) "done" else "cancelled", "notice" to seen.notice, "told" to seen.told))

        suspend fun later(server: Server, id: String, minutes: Int, seen: Seen): JSONObject =
            server.post("/reminders/$id/later", json("minutes" to minutes, "notice" to seen.notice, "told" to seen.told))

        /** In the order in which they matter: what waits to be ticked off, then day by day,
         * then what has no time, then what the assistant does by itself. */
        fun sorted(all: List<Reminder>, zone: ZoneId, day: (LocalDate) -> String): List<Pair<String, List<Reminder>>> {
            val (tasks, own) = all.partition { it.kind == "task" }
            val (waiting, open) = own.partition { it.waits }
            val (timed, loose) = open.partition { it.next != null }
            val days = timed.sortedBy { it.next }.groupBy { it.next!!.atZone(zone).toLocalDate() }
            val parts = listOf("提醒过了，还没完成" to waiting) + days.map { (on, rows) -> day(on) to rows } +
                listOf("没有定时间" to loose, "助手定时做的事" to tasks.sortedBy { it.next })
            return parts.filter { it.second.isNotEmpty() }
        }
    }
}
