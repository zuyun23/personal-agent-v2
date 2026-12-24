package dev.personalagent.setup

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import dev.personalagent.ui.Line
import dev.personalagent.ui.Lines
import dev.personalagent.ui.Part
import dev.personalagent.ui.Quiet
import dev.personalagent.ui.Small
import dev.personalagent.ui.Two
import dev.personalagent.ui.palette

data class Settings(
    val name: String,
    val server: String,
    val connection: String,
    val connected: Boolean,
    /** Minutes without a connection, and over how many hours that is known. */
    val offline: Pair<Int, Int>?,
    val payments: Boolean,
    val notifications: Boolean,
    val background: Boolean,
    val autostart: Boolean,
    val update: String,
    /** The pairing is just being ended. */
    val leaving: Boolean = false,
)

class SettingsActions(
    val reconnect: () -> Unit = {},
    val payments: () -> Unit = {},
    val notifications: () -> Unit = {},
    val background: () -> Unit = {},
    val autostart: () -> Unit = {},
    val update: () -> Unit = {},
    val unpair: () -> Unit = {},
)

@Composable
fun SettingsScreen(settings: Settings, actions: SettingsActions) {
    var asking by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(bottom = 32.dp)) {
        Part("连接")
        Group({
            Line {
                Two(settings.connection, settings.offline?.let { offline(it) })
                if (!settings.connected) Quiet("重试", onClick = actions.reconnect)
            }
        })
        Part("提醒能准时到")
        Group(
            { Allowed("通知", settings.notifications, "没有打开，收不到提醒", actions.notifications) },
            { Allowed("在后台保持连接", settings.background, "省电策略要设成“无限制”，不然锁屏后收不到", actions.background) },
            *(if (settings.autostart) arrayOf<@Composable () -> Unit>({
                Line(actions.autostart) { Two("自启动", "小米手机要打开它，重启后才会自己连上。这里看不到有没有打开") }
            }) else emptyArray()),
        )
        Part("记账")
        Group({ Line(actions.payments) { Two("付款自动记账", if (settings.payments) "已打开" else "没有打开") } })
        Part("这个应用")
        Group(
            { Line(actions.update) { Two("更新", settings.update) } },
            {
                Line({ asking = true }.takeIf { !settings.leaving }) {
                    Two(if (settings.leaving) "正在取消配对…" else "取消配对", "${settings.name}，${settings.server}", palette.problem)
                }
            },
        )
    }
    if (asking) {
        AlertDialog(
            { asking = false },
            { Quiet("取消配对", palette.problem) { asking = false; actions.unpair() } },
            dismissButton = { Quiet("留着") { asking = false } },
            title = { Text("取消配对？") },
            text = { Text("这台手机收不到提醒了，没发出去的话和图片会删掉。服务器上的记录都还在，重新配对后能看到。") },
            containerColor = palette.field,
        )
    }
}

@Composable
private fun Group(vararg lines: @Composable () -> Unit) = Lines(lines.toList()) { it() }

@Composable
private fun Allowed(what: String, yes: Boolean, otherwise: String, allow: () -> Unit) = Line(if (yes) null else allow) {
    Two(what, if (yes) null else otherwise)
    Text(if (yes) "已允许" else "去打开", style = Small, color = if (yes) palette.soft else palette.accent)
}

private fun offline(known: Pair<Int, Int>): String {
    val (minutes, hours) = known
    val span = if (hours >= 24) "过去 24 小时" else "过去 ${hours.coerceAtLeast(1)} 小时"
    val gone = if (minutes < 60) "$minutes 分钟" else "${minutes / 60} 小时 ${minutes % 60} 分钟"
    return if (minutes == 0) "${span}没有断过" else "${span}断开了 $gone"
}
