package dev.personalagent.setup

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import dev.personalagent.ui.Body
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Small
import dev.personalagent.ui.Wide
import dev.personalagent.ui.palette

class PairActions(
    val copy: () -> Unit = {},
    val step: (Pairing.Step) -> Unit = {},
    val host: (String) -> Unit = {},
    val port: (String) -> Unit = {},
    val code: (String) -> Unit = {},
    val connect: () -> Unit = {},
    val same: () -> Unit = {},
    val other: () -> Unit = {},
    val pair: () -> Unit = {},
)

/** Making this phone known to the server, one step after the other. */
@Composable
fun PairScreen(state: Pairing.State, actions: PairActions) {
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 8.dp),
        Arrangement.spacedBy(14.dp),
    ) {
        Text("第 ${state.step.ordinal + 1} 步，共 ${Pairing.Step.entries.size} 步", style = Small, color = palette.soft)
        when (state.step) {
            Pairing.Step.KEY -> Key(state, actions)
            Pairing.Step.SERVER -> Server(state, actions)
            Pairing.Step.CODE -> Code(state, actions)
        }
        state.problem?.let { Text(it, style = Small, color = palette.problem) }
    }
}

@Composable
private fun Title(text: String) = Text(text, fontWeight = FontWeight.SemiBold)

@Composable
private fun Command(text: String) = SelectionContainer {
    Text(
        text, style = Small, fontFamily = FontFamily.Monospace,
        modifier = Modifier.fillMaxWidth().background(palette.field, RoundedCornerShape(12.dp))
            .border(1.dp, palette.line, RoundedCornerShape(12.dp)).padding(14.dp),
    )
}

/** What is typed has to be back in the field before the next letter, so it is kept here and
 * only told to [write]. [begun]: [text] was filled in from elsewhere. */
@Composable
private fun Field(text: String, begun: Boolean, tidy: (String) -> String, write: (String) -> Unit, modifier: Modifier, label: String, keyboard: KeyboardOptions) {
    var typed by remember(begun) { mutableStateOf(text) }
    OutlinedTextField(
        typed,
        {
            typed = tidy(it)
            write(typed)
        },
        modifier, label = { Text(label) }, singleLine = true, keyboardOptions = keyboard, shape = RoundedCornerShape(12.dp),
    )
}

@Composable
private fun Key(state: Pairing.State, actions: PairActions) {
    Title("让服务器认识这台手机")
    Text("复制下面这行，发到电脑上，在服务器的项目目录里运行。里面是这台手机的公钥，不是密码，发出去没有关系。", style = Body)
    if (state.command != null) {
        Command(state.command)
        Wide("复制", onClick = actions.copy)
    }
    Quiet("运行过了，下一步", enabled = state.command != null) { actions.step(Pairing.Step.SERVER) }
}

@Composable
private fun Server(state: Pairing.State, actions: PairActions) {
    val shown = state.probe
    if (shown != null) {
        Title("核对服务器的指纹")
        Text("刚才那行命令最后打印了几行指纹。同一种类型的那一行，要和这里一模一样：")
        Command("${shown.type}\n${shown.fingerprint}")
        Text("不一样的话，连上的可能不是你的服务器，不要继续。", style = Small, color = palette.soft)
        Wide("一样，继续", onClick = actions.same)
        Quiet("不一样", palette.problem, onClick = actions.other)
        return
    }
    Title("服务器在哪")
    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Field(
            state.host, state.begun, { it.trim() }, actions.host, Modifier.weight(1f), "地址，IP 或域名",
            KeyboardOptions(KeyboardCapitalization.None, false, KeyboardType.Uri),
        )
        Field(
            state.port, state.begun, { it.filter(Char::isDigit).take(5) }, actions.port, Modifier.width(104.dp), "SSH 端口",
            KeyboardOptions(keyboardType = KeyboardType.Number),
        )
    }
    Wide(if (state.busy) "正在连接…" else "连接", !state.busy && state.host.isNotEmpty(), actions.connect)
    if (state.known) Quiet("还是上次核对过的服务器，直接下一步") { actions.step(Pairing.Step.CODE) }
    Quiet("上一步", palette.soft) { actions.step(Pairing.Step.KEY) }
}

@Composable
private fun Code(state: Pairing.State, actions: PairActions) {
    Title("输入配对码")
    Text("在服务器的项目目录里运行这一行，换上你的名字。配对码几分钟内有效，只能用一次。")
    Command(CODE_COMMAND)
    Field(
        state.code, state.begun, { it.trim().take(20) }, actions.code, Modifier.fillMaxWidth(), "配对码",
        KeyboardOptions(KeyboardCapitalization.Characters, false, KeyboardType.Ascii),
    )
    Wide(if (state.busy) "正在配对…" else "配对", !state.busy && state.code.isNotEmpty(), actions.pair)
    Quiet("上一步", palette.soft) { actions.step(Pairing.Step.SERVER) }
}

private const val CODE_COMMAND = "docker compose exec app python -m app.cli pair 名字"
