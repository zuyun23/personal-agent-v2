package dev.personalagent.pages.notes

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import dev.personalagent.core.json
import dev.personalagent.core.list
import dev.personalagent.link.Server
import dev.personalagent.pages.NoticedPart
import dev.personalagent.pages.On
import dev.personalagent.pages.Ways
import dev.personalagent.ui.Act
import dev.personalagent.ui.Days
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Flush
import dev.personalagent.ui.Line
import dev.personalagent.ui.Lines
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Small
import dev.personalagent.ui.Two
import dev.personalagent.ui.bleed
import dev.personalagent.ui.palette
import org.json.JSONObject
import java.net.URLEncoder
import java.time.LocalDate

/** One field the user talks about, on so many [days], with the [things] of it in their words. */
data class Interest(val id: String, val name: String, val days: Int, val last: LocalDate, val things: List<Pair<String, Int>>, val said: List<Pair<LocalDate, String>>)

data class Interests(val on: Boolean, val all: List<Interest>) {
    fun find(id: String): Interest? = all.firstOrNull { it.id == id }

    companion object {
        suspend fun read(server: Server): Interests {
            val json = server.get("/memory/interests")
            return Interests(
                json.getBoolean("on"),
                json.list("interests").map { one ->
                    Interest(
                        one.getString("id"), one.getString("name"), one.getInt("days"), LocalDate.parse(one.getString("last")),
                        one.list("things").map { it.getString("name") to it.getInt("days") },
                        one.list("said").map { LocalDate.parse(it.getString("day")) to it.getString("quote") },
                    )
                },
            )
        }

        suspend fun turn(server: Server, on: Boolean): JSONObject = server.send("PUT", "/memory/interests", json("on" to on))

        /** Without a [thing], all of it. */
        suspend fun leave(server: Server, one: Interest, thing: String?): JSONObject =
            server.send("DELETE", "/memory/interests/${one.id}" + (thing?.let { "?thing=" + URLEncoder.encode(it, "UTF-8") } ?: ""))
    }
}

@Composable
fun InterestsPart(interests: Interests, ways: Ways, turn: (Boolean) -> Unit) = NoticedPart(
    "常聊到的", interests.on, interests.all,
    what = "打开以后，会数一数你常聊哪些吃的、股票、书和电影，推荐东西时用得上。身体、感情和欠债的事不会数。",
    none = "还没有。同一方面在三个月里聊到过几天，才会出现在这里。", turn,
) { one ->
    Line({ ways.open(On.INTEREST, one.id) }) {
        Two(one.name, one.things.take(4).joinToString("、") { it.first })
        Text("${one.days} 天", style = Small, color = palette.soft)
    }
}

@Composable
fun ColumnScope.InterestSheet(one: Interest, today: LocalDate, act: Act, leave: suspend (String?) -> String?) {
    Faint("这是数出来的，不代表你说过喜欢。近 90 天有 ${one.days} 天聊到，最近是${Days.day(one.last, today)}。")
    Box(Modifier.bleed(16.dp)) {
        Lines(one.things) { (thing, days) ->
            Line({ if (!act.busy) act { leave(thing) } }, Modifier.semantics { contentDescription = "不用留意$thing" }) {
                Two(thing, "$days 天")
                Text("不用留意", style = Small, color = palette.soft)
            }
        }
    }
    Quiet("${one.name}都不用留意", palette.problem, !act.busy, Flush) { act { leave(null) } }
    Column {
        Faint("你当时说的")
        one.said.forEach { (day, quote) -> Faint("· “$quote”（${Days.day(day, today)}）") }
    }
}
