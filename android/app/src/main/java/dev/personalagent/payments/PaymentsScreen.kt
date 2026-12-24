package dev.personalagent.payments

import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import dev.personalagent.ui.Days
import dev.personalagent.ui.Line
import dev.personalagent.ui.Notice
import dev.personalagent.ui.Nth
import dev.personalagent.ui.Part
import dev.personalagent.ui.Small
import dev.personalagent.ui.Two
import dev.personalagent.ui.lines
import dev.personalagent.ui.palette
import java.time.Instant
import java.time.ZoneId

@Composable
fun PaymentsScreen(on: Boolean, allowed: Boolean, seen: List<Payments.Seen>, now: Instant, zone: ZoneId, turn: (Boolean) -> Unit, allow: () -> Unit) {
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 72.dp)) {
        item {
            Nth(0, 1) {
                Line {
                    Two("付款自动记账", "微信支付和支付宝弹出付款通知时，记到账本里")
                    Switch(on, turn)
                }
            }
            if (on && !allowed) Notice("还要允许读取通知，不然什么也看不到", "去允许", allow)
            Text(
                "安卓只有“读取所有通知”这一种权限。别的应用的通知不会看；微信里只看“微信支付”和“微信收款助手”，聊天不看。" +
                    "发给你自己服务器的只有金额、时间和商家名，通知原文只留在这台手机上。",
                Modifier.padding(20.dp), color = palette.soft, style = Small,
            )
        }
        if (seen.isNotEmpty()) item { Part("最近看到的") }
        lines(seen.sortedByDescending { it.at }, { it.id }) {
            Line { Two(it.text, Days.moment(it.at, now, zone) + " · " + it.outcome) }
        }
    }
}
