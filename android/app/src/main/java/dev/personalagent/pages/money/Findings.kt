package dev.personalagent.pages.money

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.material3.Text
import dev.personalagent.core.json
import dev.personalagent.core.list
import dev.personalagent.core.text
import dev.personalagent.core.yuan
import dev.personalagent.link.Server
import dev.personalagent.pages.NoticedPart
import dev.personalagent.pages.On
import dev.personalagent.pages.Ways
import dev.personalagent.ui.Act
import dev.personalagent.ui.Days
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Field
import dev.personalagent.ui.Flush
import dev.personalagent.ui.Line
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Small
import dev.personalagent.ui.Two
import dev.personalagent.ui.Wide
import dev.personalagent.ui.palette
import org.json.JSONObject
import java.time.LocalDate

/** One of the payments a finding rests on. */
data class Paid(val day: LocalDate, val what: String, val cents: Long)

/** A habit or a change that the payments show. [said] is what the user says it is. */
data class Finding(val id: String, val text: String, val figures: String, val said: String?, val confirmed: Boolean, val entries: List<Paid>)

data class Findings(val on: Boolean, val all: List<Finding>) {
    fun find(id: String): Finding? = all.firstOrNull { it.id == id }

    companion object {
        suspend fun read(server: Server): Findings {
            val json = server.get("/money/findings")
            return Findings(
                json.getBoolean("on"),
                json.list("findings").map { one ->
                    Finding(
                        one.getString("id"), one.getString("text"), one.getString("figures"), one.text("said"), one.getBoolean("confirmed"),
                        one.list("entries").map { Paid(LocalDate.parse(it.getString("day")), listOfNotNull(it.text("payee"), it.text("text")).joinToString(" ").ifEmpty { "没写" }, it.getLong("cents")) },
                    )
                },
            )
        }

        suspend fun turn(server: Server, on: Boolean): JSONObject = server.send("PUT", "/money/findings", json("on" to on))

        suspend fun confirm(server: Server, one: Finding, said: String): JSONObject = server.send("POST", "/money/findings/${one.id}/confirm", json("said" to said))

        suspend fun drop(server: Server, one: Finding): JSONObject = server.send("DELETE", "/money/findings/${one.id}")
    }
}

@Composable
fun FindingsPart(findings: Findings, ways: Ways, turn: (Boolean) -> Unit) = NoticedPart(
    "看出来的", findings.on, findings.all,
    what = "打开以后，导入账单时会看看花钱有什么习惯和变化，推荐东西时用得上。看病、借贷和转给个人的钱不会拿去看。",
    none = "还没有看出什么。在网页上导入账单以后，过几分钟再来看。", turn,
) { one ->
    Line({ ways.open(On.FINDING, one.id) }) {
        Two(one.text, one.said ?: one.figures)
        if (one.confirmed) Text("你确认过", style = Small, color = palette.soft)
    }
}

@Composable
fun ColumnScope.FindingSheet(one: Finding, today: LocalDate, act: Act, confirm: suspend (String) -> String?, drop: suspend () -> String?) {
    var said by rememberSaveable { mutableStateOf(one.said.orEmpty()) }
    Faint(if (one.confirmed) one.figures else "这是从账单里看出来的，你没有说过。${one.figures}")
    Field(said, { said = it }, "是什么，比如房租（可以不写）")
    Wide(if (one.confirmed) "保存" else "对，是这样", !act.busy) { act { confirm(said) } }
    Quiet("不用留意这个", palette.problem, !act.busy, Flush) { act(drop) }
    Column {
        Faint("来自这 ${one.entries.size} 笔")
        one.entries.forEach { Faint("· ${Days.day(it.day, today)} ${it.what} ${yuan(it.cents)}") }
    }
}
