package dev.personalagent.pages.sides

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.personalagent.R
import dev.personalagent.ui.Act
import dev.personalagent.ui.Faint
import dev.personalagent.ui.Field
import dev.personalagent.ui.Flush
import dev.personalagent.ui.Line
import dev.personalagent.ui.Lines
import dev.personalagent.ui.More
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Two
import dev.personalagent.ui.Wide
import dev.personalagent.ui.bleed
import dev.personalagent.ui.palette
import dev.personalagent.ui.typed

/** There are only so many colours that can be told apart. The name always stands beside them. */
@Composable
fun toneOf(side: Side?): Color? = when {
    side == null -> null
    side.number != null -> palette.own[side.number % palette.own.size]
    side.key == "money" -> palette.money
    side.key == "health" -> palette.health
    else -> palette.accent
}

/** What stands before its name. */
@Composable
fun Sign(side: Side?) {
    val drawing = when (side?.key) {
        "money" -> R.drawable.ic_money
        "health" -> R.drawable.ic_health
        else -> null
    }
    val tone = toneOf(side) ?: palette.soft
    if (drawing != null) return Icon(painterResource(drawing), null, Modifier.size(24.dp), tone)
    Box(Modifier.size(24.dp).background(tone.copy(alpha = 0.16f), RoundedCornerShape(7.dp)).clearAndSetSemantics {}, Alignment.Center) {
        // The first letter, also when it takes two places in memory.
        side?.name?.let { Text(String(Character.toChars(it.codePointAt(0))), color = tone, fontSize = 13.sp, lineHeight = 16.sp, fontWeight = FontWeight.SemiBold) }
    }
}

/** In the sheet of a thing: where it is, and the way to put it elsewhere. */
@Composable
fun PlaceRow(sides: Sides, id: String, others: Boolean = false, open: () -> Unit) {
    if (sides.open(others).isNotEmpty()) More("放在：${sides.of(id)?.name ?: "没有放在哪儿"}", onClick = open)
}

@Composable
fun ColumnScope.PlaceSheet(sides: Sides, id: String, others: Boolean, act: Act, put: suspend (String?) -> String?) {
    val now = sides.of(id)
    Box(Modifier.bleed(16.dp)) {
        Lines(sides.open(others) + null) { side ->
            // Where it is already is not without sense: then it stays there, whatever is found out.
            Line({ act { put(side?.key) } }) {
                Sign(side)
                Two(side?.name ?: "哪儿也不放", null)
                if (side == now) Faint("在这里")
            }
        }
    }
}

@Composable
fun ColumnScope.NewSideSheet(act: Act, make: suspend (String) -> String?) {
    var name by rememberSaveable { mutableStateOf("") }
    Faint("有关的计划、提醒和记着的事会自己放进来，以后说到的也是。")
    Field(name, { name = it }, "叫什么，比如装修", most = Sides.NAME)
    Wide("建好", name.isNotBlank() && !act.busy) { act { make(name.trim()) } }
}

@Composable
fun ColumnScope.SideSheet(side: Side, act: Act, change: suspend (Side, String, String) -> String?, remove: suspend () -> String?) {
    val name = typed(side.name)
    val about = typed(side.about)
    Field(name.now, { name.now = it }, "叫什么", most = Sides.NAME)
    Field(about.now, { about.now = it }, "放什么（看名字就知道的不用写）", most = Sides.ABOUT)
    Wide("保存", name.now.isNotBlank() && !act.busy) { act { change(side.copy(name = name.first, about = about.first), name.now.trim(), about.now.trim()) } }
    Faint("去掉以后，里面的计划、提醒和记着的事都还在。")
    Quiet("不要这一块了", palette.problem, !act.busy, Flush) { act(remove) }
}
