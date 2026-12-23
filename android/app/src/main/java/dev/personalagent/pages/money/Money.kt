package dev.personalagent.pages.money

import dev.personalagent.core.json
import dev.personalagent.core.list
import dev.personalagent.core.strings
import dev.personalagent.core.text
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
) {
    val name: String get() = text ?: payee ?: "没说明的一笔"

    companion object {
        fun of(json: JSONObject) = Entry(
            json.getString("id"), LocalDate.parse(json.getString("day")), json.text("at")?.let(::clock),
            json.getLong("cents"), Kind.entries.firstOrNull { it.key == json.getString("kind") } ?: Kind.SPENT,
            json.text("category"), json.text("text"), json.text("payee"), json.text("maybe"),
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

        suspend fun remove(server: Server, id: String): JSONObject = server.send("DELETE", "/money/entries/$id")

        suspend fun merge(server: Server, ids: List<String>): JSONObject = server.post("/money/merge", json("ids" to JSONArray(ids)))
    }
}

/** 1,234.50; whole amounts without the cents. */
fun yuan(cents: Long): String {
    val whole = "%,d".format(cents / 100)
    return if (cents % 100 == 0L) whole else whole + ".%02d".format(cents % 100)
}

/** What was typed as an amount, in cents; null when it is none. */
fun cents(text: String): Long? = text.trim().replace(",", "").replace("，", "").toBigDecimalOrNull()
    ?.takeIf { it.signum() > 0 && it.stripTrailingZeros().scale() <= 2 && it < 1_000_000_000.toBigDecimal() }
    ?.movePointRight(2)?.toLong()
