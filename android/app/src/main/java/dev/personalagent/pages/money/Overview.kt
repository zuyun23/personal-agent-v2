package dev.personalagent.pages.money

import dev.personalagent.core.json
import dev.personalagent.core.list
import dev.personalagent.core.strings
import dev.personalagent.core.text
import dev.personalagent.core.yuan
import dev.personalagent.link.Server
import dev.personalagent.ui.Days
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import java.time.YearMonth
import kotlin.math.abs

/** What the user said is in one place, or owed there. */
data class Balance(val id: String, val name: String, val owed: Boolean, val cents: Long, val day: LocalDate)

/** Up to the same day: this month, and the one before. */
data class Compared(val day: LocalDate, val now: Long, val before: Long)

/** The month that is looked at, day by day, beside the one before. */
data class Going(
    val month: YearMonth,
    val days: Int,
    val spent: Long,
    val received: Long,
    val waiting: Long,
    val categories: List<Pair<String, Long>>,
    /** How far each app's records go. */
    val ends: List<Pair<String, LocalDate>>,
    val line: List<Long>,
    val before: List<Long>?,
    val compared: Compared?,
)

/** An average month. */
data class Usual(val months: List<YearMonth>, val spent: Long, val earned: Long?, val left: Long?)

/** One of the months side by side. [reason] says why it is not in the average. */
data class Sum(val month: YearMonth, val entries: Int, val spent: Long, val earned: Long, val fair: Boolean, val reason: String?)

data class Overview(val places: List<Balance>, val month: Going?, val usual: Usual?, val months: List<Sum>) {
    fun find(id: String): Balance? = places.firstOrNull { it.id == id }

    companion object {
        suspend fun read(server: Server): Overview {
            val json = server.get("/money/overview")
            return Overview(
                json.list("places").map {
                    Balance(it.getString("id"), it.getString("name"), it.getBoolean("owed"), it.getLong("cents"), LocalDate.parse(it.getString("day")))
                },
                json.optJSONObject("month")?.let(::going),
                json.optJSONObject("usual")?.let {
                    Usual(it.getJSONArray("months").strings().map(YearMonth::parse), it.getLong("spent"), it.cents("earned"), it.cents("left"))
                },
                json.list("months").map {
                    Sum(YearMonth.parse(it.getString("month")), it.getInt("entries"), it.getLong("spent"), it.getLong("earned"), it.getBoolean("fair"), it.text("reason"))
                },
            )
        }

        private fun going(json: JSONObject) = Going(
            YearMonth.parse(json.getString("month")), json.getInt("days"), json.getLong("spent"), json.getLong("received"), json.getLong("waiting"),
            json.list("categories").map { it.getString("name") to it.getLong("cents") },
            json.list("ends").map { it.getString("app") to LocalDate.parse(it.getString("day")) },
            json.getJSONArray("line").longs(), json.optJSONArray("before")?.longs(),
            json.optJSONObject("compared")?.let { Compared(LocalDate.parse(it.getString("day")), it.getLong("now"), it.getLong("before")) },
        )

        private fun JSONArray.longs() = List(length(), ::getLong)

        private fun JSONObject.cents(name: String) = if (isNull(name)) null else getLong(name)

        suspend fun change(server: Server, place: Balance, cents: Long): JSONObject = server.send("PATCH", "/money/places/${place.id}", json("cents" to cents))

        suspend fun drop(server: Server, place: Balance): JSONObject = server.send("DELETE", "/money/places/${place.id}")
    }
}

/** 12月, or 2025年12月. */
fun nameOf(month: YearMonth, today: LocalDate): String = (if (month.year == today.year) "" else "${month.year}年") + "${month.monthValue}月"

/** 8月到11月, or 8月、10月 when there is something missing in between. */
fun range(months: List<YearMonth>, today: LocalDate): String {
    val names = months.map { nameOf(it, today) }
    val inRow = months.zipWithNext().all { (one, next) -> one.plusMonths(1) == next }
    return if (inRow && months.size > 2) "${names.first()}到${names.last()}" else names.joinToString("、")
}

/** Beside the month before, up to the same day, and how far what is known goes. */
fun comparing(going: Going, today: LocalDate): List<String> {
    val known = going.ends.map { (app, day) -> "${app}的记录到${Days.day(day, today)}" }
    val (day, now, before) = going.compared ?: return known
    val than = "${nameOf(going.month.minusMonths(1), today)}同期"
    val until = if (going.ends.isEmpty()) "" else "到${day.dayOfMonth}日，"
    val more = now - before
    return listOf(until + if (more == 0L) "和${than}一样" else "比$than${if (more > 0) "多" else "少"} ${yuan(abs(more))}") + known
}

/** One month in full, as (what, how much). */
fun inFull(sum: Sum): List<Pair<String, Long>> {
    val rest = sum.earned - sum.spent
    return listOf("花掉" to sum.spent) + if (sum.earned == 0L) emptyList() else listOf("收入" to sum.earned, (if (rest < 0) "多花" else "剩下") to abs(rest))
}

/** The same for those who hear it. */
fun aloud(sum: Sum, today: LocalDate): String =
    nameOf(sum.month, today) + "：" + (if (sum.entries > 0) "花掉 ${yuan(sum.spent)} 元，收入 ${yuan(sum.earned)} 元" else "没有账") + (sum.reason?.let { "，$it" } ?: "")
