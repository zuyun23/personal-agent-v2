package dev.personalagent.pages.money

import dev.personalagent.core.json
import dev.personalagent.core.list
import dev.personalagent.core.strings
import dev.personalagent.core.text
import dev.personalagent.core.yuan
import dev.personalagent.link.Server
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.YearMonth
import java.time.ZoneId

enum class Kind(val key: String, val words: String, val out: Boolean) {
    SPENT("spent", "支出", true),
    REFUND("refund", "退款", false),
    EARNED("earned", "收入", false),
    MOVED_OUT("moved_out", "转出", true),
    MOVED_IN("moved_in", "转入", false),
    RECEIVED("received", "收到", false),
    ;

    /** Whether it goes with a category. */
    val sorted: Boolean get() = this == SPENT || this == REFUND
}

data class Entry(
    val id: String,
    val day: LocalDate,
    /** By this phone's clock, when a notice told of it. */
    val at: LocalTime?,
    val cents: Long,
    val kind: Kind,
    val category: String?,
    val text: String?,
    val payee: String?,
    /** Not counted as long as this names the one it may be the same as. */
    val maybe: String?,
    /** What stands on the bill. */
    val item: String? = null,
    /** Where it is known from: the chat, a bill, a notice. */
    val from: List<String> = emptyList(),
) {
    val name: String get() = text ?: payee ?: "没说明的一笔"

    val title: String get() = "$name ${yuan(cents)} 元"

    /** Under which it is counted. */
    val countedAs: String? get() = if (kind.sorted && maybe == null) category ?: "未分类" else null

    companion object {
        fun of(json: JSONObject) = Entry(
            json.getString("id"), LocalDate.parse(json.getString("day")), json.text("at")?.let(::clock),
            json.getLong("cents"), Kind.entries.firstOrNull { it.key == json.getString("kind") } ?: Kind.SPENT,
            json.text("category"), json.text("text"), json.text("payee"), json.text("maybe"),
            json.text("item"), json.optJSONArray("from")?.strings().orEmpty(),
        )

        private fun clock(text: String) = OffsetDateTime.parse(text).atZoneSameInstant(ZoneId.systemDefault()).toLocalTime()
    }
}

/** One month of the book. */
data class Month(
    val month: YearMonth,
    val spent: Long,
    val earned: Long,
    val received: Long,
    val unexplained: Long,
    val waiting: Long,
    val categories: List<Pair<String, Long>>,
    val allCategories: List<String>,
    val entries: List<Entry>,
) {
    fun find(id: String): Entry? = entries.firstOrNull { it.id == id }

    companion object {
        suspend fun read(server: Server, month: YearMonth): Month {
            val json = server.get("/money?month=$month")
            return Month(
                YearMonth.parse(json.getString("month")), json.getLong("spent"), json.getLong("earned"), json.getLong("received"),
                json.getLong("unexplained"), json.getLong("waiting"),
                json.list("categories").map { it.getString("name") to it.getLong("cents") },
                json.getJSONArray("all_categories").strings(),
                json.list("entries").map(Entry::of),
            )
        }

        suspend fun change(server: Server, id: String, new: JSONObject): JSONObject = server.send("PATCH", "/money/entries/$id", new)

        /** All that was paid to the same one goes with that category. */
        suspend fun sort(server: Server, id: String, category: String): JSONObject = server.post("/money/sort", json("id" to id, "category" to category))

        suspend fun remove(server: Server, id: String): JSONObject = server.send("DELETE", "/money/entries/$id")

        suspend fun merge(server: Server, ids: List<String>): JSONObject = server.post("/money/merge", json("ids" to JSONArray(ids)))
    }
}
