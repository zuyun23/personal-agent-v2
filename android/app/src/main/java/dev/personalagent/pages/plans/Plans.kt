package dev.personalagent.pages.plans

import dev.personalagent.core.json
import dev.personalagent.core.list
import dev.personalagent.core.text
import dev.personalagent.link.Server
import org.json.JSONObject
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId

data class Step(val id: String, val text: String, val done: Boolean)

/** Something that was told of how far it is. [what] is null when it only says that it was done. */
data class Mark(val id: String, val day: LocalDate, val what: String?, val text: String?)

/** Something the user wants to get done. How it stands is put into words by the server. */
data class Plan(
    val id: String,
    val name: String,
    val until: LocalDate? = null,
    val figure: String = "",
    val says: String? = null,
    /** How much of it is done, from 0 to 1. */
    val share: Float? = null,
    val reached: Boolean = false,
    /** Whether it was done on each day of this week, from Monday. */
    val week: List<Boolean>? = null,
    val target: String? = null,
    val unit: String = "",
    val now: String? = null,
    /** The name of the balance whose number it is; empty when that one is gone. */
    val follows: String? = null,
    val steps: List<Step> = emptyList(),
    val marks: List<Mark> = emptyList(),
)

data class Ended(val id: String, val name: String, val done: Boolean, val day: LocalDate)

data class Plans(
    val all: List<Plan>,
    /** What those that count money take each month. */
    val together: String?,
    /** Which day of the week it is, from 0. */
    val weekday: Int,
    val ended: List<Ended>,
) {
    fun find(id: String): Plan? = all.firstOrNull { it.id == id }

    companion object {
        const val NAME = 20

        suspend fun read(server: Server): Plans {
            val json = server.get("/plans")
            return Plans(
                json.list("plans").map(::plan), json.text("together"), json.getInt("weekday"),
                json.list("ended").map {
                    val day = OffsetDateTime.parse(it.getString("at")).atZoneSameInstant(ZoneId.systemDefault()).toLocalDate()
                    Ended(it.getString("id"), it.getString("name"), it.getString("how") == "done", day)
                },
            )
        }

        private fun plan(json: JSONObject) = Plan(
            json.getString("id"), json.getString("name"), json.text("until")?.let(LocalDate::parse), json.getString("figure"), json.text("says"),
            if (json.isNull("share")) null else json.getDouble("share").toFloat(), json.getBoolean("reached"),
            json.optJSONArray("week")?.let { week -> List(week.length(), week::getBoolean) },
            json.text("target"), json.text("unit").orEmpty(), json.text("now"), if (json.isNull("follows")) null else json.getString("follows"),
            json.list("steps").map { Step(it.getString("id"), it.getString("text"), it.getBoolean("done")) },
            json.list("marks").map { Mark(it.getString("id"), LocalDate.parse(it.getString("day")), it.text("what"), it.text("text")) },
        )

        /** What there is now. Null of a weekly one: it was done today. */
        suspend fun mark(server: Server, plan: Plan, now: String?): JSONObject =
            server.post("/plans/${plan.id}/marks", if (now == null) JSONObject() else json("now" to now))

        suspend fun unmark(server: Server, mark: Mark): JSONObject = server.send("DELETE", "/plans/marks/${mark.id}")

        suspend fun tick(server: Server, step: Step, done: Boolean): JSONObject = server.send("PATCH", "/plans/steps/${step.id}", json("done" to done))

        /** Only what is different is sent. */
        suspend fun change(server: Server, plan: Plan, name: String, until: LocalDate?, target: String?): JSONObject = server.send(
            "PATCH", "/plans/${plan.id}",
            JSONObject().apply {
                if (name != plan.name) put("name", name)
                if (until != plan.until) put("until", until?.toString() ?: JSONObject.NULL)
                if (target != plan.target) put("target", target)
            },
        )

        suspend fun end(server: Server, plan: Plan, done: Boolean): JSONObject = server.post("/plans/${plan.id}/end", json("how" to if (done) "done" else "dropped"))

        suspend fun reopen(server: Server, plan: Ended): JSONObject = server.post("/plans/${plan.id}/reopen")
    }
}
