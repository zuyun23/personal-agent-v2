package dev.personalagent.payments

import dev.personalagent.core.Disk
import dev.personalagent.core.json
import dev.personalagent.core.text
import dev.personalagent.link.Server
import dev.personalagent.link.Workers
import dev.personalagent.link.oneByOne
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.time.Instant

/** Payments read from notifications, kept until the server has them. Only the figures of a
 * recognised payment leave the phone. The wording stays here, for the user to look at. */
class Payments(
    folder: File,
    private val server: Server,
    workers: Workers,
    /** Told of each that made a new entry. */
    private val booked: (Waiting) -> Unit,
) {
    data class Waiting(val id: String, val at: Instant, val notice: PaymentNotice)

    /** Something from WeChat Pay or Alipay with an amount, and what became of it. */
    data class Seen(val id: String, val at: Instant, val text: String, val outcome: String)

    private val queue = Disk(File(folder, "payments_waiting.json"))
    private val log = Disk(File(folder, "payments_read.json"))
    private val news = MutableStateFlow(0)
    private val sends = workers.worker(::send)

    /** Counts up when [seen] has changed. */
    val changed: StateFlow<Int> = news

    /** Takes one notification, and sees to it that the server hears of a payment. */
    @Synchronized
    fun take(app: String, title: String?, text: String?, at: Instant) {
        if (!PaymentNotice.mayBe(app, title) || text.isNullOrBlank()) return
        val words = PaymentNotice.clean(text)
        val notice = PaymentNotice.parse(app, title, text)
        if (notice == null && !PaymentNotice.hasAmount(words)) return
        // The system can hand over one notification several times.
        val id = sha256("$app|${at.toEpochMilli()}|$words")
        if (seen().any { it.id == id }) return
        val from = if (app == PaymentNotice.WECHAT) "微信" else "支付宝"
        val shown = "$from：" + listOfNotNull(title.takeIf { app == PaymentNotice.ALIPAY }, words).joinToString(" ")
        // First what has to be sent: ended in between, it is taken once more and sent once more,
        // which the server knows by its id.
        if (notice != null) queue.change { (it + json(Waiting(id, at, notice))).takeLast(QUEUE_KEPT) }
        log.change { (it + json(Seen(id, at, shown.take(120), if (notice == null) SKIPPED else WAITS))).takeLast(SEEN_KEPT) }
        news.value++
        if (notice != null) sends.ask()
    }

    fun waiting(): List<Waiting> = queue.read().map {
        Waiting(
            it.getString("id"), Instant.ofEpochMilli(it.getLong("at")),
            PaymentNotice(
                it.getString("platform"), it.getString("direction"), it.getBoolean("refund"), it.getString("amount"),
                it.text("counterparty"), it.getString("rule"),
            ),
        )
    }

    fun seen(): List<Seen> = log.read().map {
        Seen(it.getString("id"), Instant.ofEpochMilli(it.getLong("at")), it.getString("text"), it.getString("outcome"))
    }

    private fun done(id: String, outcome: String) {
        queue.change { all -> all.filterNot { it.getString("id") == id } }
        log.change { all -> all.map { if (it.getString("id") == id) it.put("outcome", outcome) else it } }
        news.value++
    }

    /** Sends what waits, oldest first. */
    private suspend fun send() {
        oneByOne(waiting(), refused = { one, trouble -> done(one.id, "服务器没有收：${trouble.words}") }) { one ->
            val new = server.post("/money/notices", body(one)).optBoolean("new")
            done(one.id, if (new) "已记账" else "已经记过")
            if (new) booked(one)
        }
    }

    private fun body(one: Waiting) = json(
        "key" to one.id,
        "app" to one.notice.platform,
        "cents" to one.notice.amount.toBigDecimal().movePointRight(2).toLong(),
        "out" to (one.notice.direction == "out"),
        "at" to one.at.toString(),
        "payee" to one.notice.counterparty,
        "words" to one.notice.rule.take(20),
    )

    private fun json(w: Waiting): JSONObject = json(
        "id" to w.id, "at" to w.at.toEpochMilli(), "platform" to w.notice.platform, "direction" to w.notice.direction,
        "refund" to w.notice.refund, "amount" to w.notice.amount, "counterparty" to w.notice.counterparty, "rule" to w.notice.rule,
    )

    private fun json(s: Seen): JSONObject = json("id" to s.id, "at" to s.at.toEpochMilli(), "text" to s.text, "outcome" to s.outcome)

    private fun sha256(text: String) =
        MessageDigest.getInstance("SHA-256").digest(text.toByteArray()).joinToString("") { "%02x".format(it) }

    companion object {
        const val SKIPPED = "没认出是付款，没有记"
        const val WAITS = "等连上服务器再记"
        private const val SEEN_KEPT = 30
        private const val QUEUE_KEPT = 200
    }
}
