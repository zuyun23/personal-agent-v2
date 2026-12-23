package dev.personalagent.payments

import dev.personalagent.link.Here
import okhttp3.mockwebserver.MockResponse
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.time.Instant
import java.util.concurrent.CopyOnWriteArrayList

/** Payments read from notifications. The wordings are the known ones; real ones from a phone
 * are to be added as they turn up. */
class PaymentsTest {
    @get:Rule
    val folder = TemporaryFolder()
    private val here = Here()
    private val booked = CopyOnWriteArrayList<String>()
    private val payments by lazy { Payments(folder.root, here.server, here.workers) { booked += it.notice.amount } }

    @After
    fun stop() = here.close()

    private fun wechat(text: String, title: String = "微信支付") = PaymentNotice.parse(PaymentNotice.WECHAT, title, text)
    private fun alipay(text: String, title: String = "交易提醒") = PaymentNotice.parse(PaymentNotice.ALIPAY, title, text)
    private fun short(n: PaymentNotice?) = n?.let { "${it.direction} ${it.amount} ${it.counterparty}" + if (it.refund) " refund" else "" }

    @Test
    fun paymentsAreRecognised() {
        assertEquals("out 25.00 null", short(wechat("已支付¥25.00")))
        assertEquals("out 1234.50 null", short(wechat("[2条]微信支付: 已支付￥1,234.5")))
        assertEquals("in 0.01 null", short(wechat("微信支付收款0.01元(朋友到店)", "微信收款助手")))
        assertEquals("in 12.00 null refund", short(wechat("微信支付: 退款到账¥12.00")))
        assertEquals("out 25.00 null", short(alipay("你有一笔25.00元的支出，点击查看详情")))
        assertEquals("out 36.50 老王牛肉面", short(alipay("你已成功向老王牛肉面付款36.50元")))
        assertEquals("in 8.00 小雨", short(alipay("小雨通过扫码向你付款8.00元", "支付宝通知")))
        assertEquals("out 15.00 null", short(alipay("自动扣款成功，金额15.00元")))
    }

    @Test
    fun whatIsNotOnePaymentIsLeftAlone() {
        listOf(
            "支付失败，订单金额25.00元", "你有一笔5元红包待领取", "支付成功，可领取2.00元优惠券",
            "本月账单已出，应还1200.00元", "余额宝昨日收益1.20元", "提现到账500.00元", "支付成功",
            "付款成功，订单30.00元，优惠2.00元", "快递已到，运费5.00元", "预计明天到账100.00元",
        ).forEach { assertEquals(it, null, alipay(it)) }
        // What a friend writes has the friend's name above it.
        assertEquals(null, wechat("已支付¥25.00", "小雨"))
        assertEquals(null, PaymentNotice.parse("com.other.app", "微信支付", "已支付¥25.00"))
    }

    private val at = Instant.parse("2026-12-22T04:18:43Z")

    @Test
    fun aNoticeIsTakenOnceAndChatsAreNeverKept() {
        here.answer = { MockResponse().setResponseCode(503) }
        fun take(app: String, title: String, text: String, at: Instant): Int {
            payments.take(app, title, text, at)
            return payments.waiting().size
        }
        assertEquals(1, take(PaymentNotice.WECHAT, "微信支付", "已支付¥25.00", at))
        // Handed over again, now with a count before it.
        assertEquals(1, take(PaymentNotice.WECHAT, "[2条]微信支付", "[2条]微信支付: 已支付¥25.00", at))
        // The same again later is another payment.
        assertEquals(2, take(PaymentNotice.WECHAT, "微信支付", "已支付¥25.00", at.plusSeconds(60)))
        assertEquals(2, take(PaymentNotice.WECHAT, "小雨", "你欠我25元", at))
        assertEquals(2, take(PaymentNotice.ALIPAY, "蚂蚁森林", "快来收能量", at))
        assertEquals(2, take(PaymentNotice.ALIPAY, "活动", "最高立减20元", at))
        assertEquals(listOf(Payments.WAITS, Payments.WAITS, Payments.SKIPPED), payments.seen().map { it.outcome })
    }

    @Test
    fun whatWaitsIsSentInOrderUntilTheServerHasIt() {
        val answers = ArrayDeque(
            listOf(
                MockResponse().setBody("""{"new":true,"entry":{"id":"e1"}}"""),
                MockResponse().setResponseCode(422).setBody("""{"detail":"金额不对"}"""),
                MockResponse().setBody("""{"new":false,"entry":{"id":"e3"}}"""),
                MockResponse().setResponseCode(503).setBody("{}"),
                MockResponse().setBody("""{"new":true,"entry":{"id":"e4"}}"""),
            ),
        )
        here.answer = { synchronized(answers) { answers.removeFirst() } }
        here.away = true
        (0L..3L).forEach { payments.take(PaymentNotice.WECHAT, "微信支付", "已支付¥${it + 1}", at.plusSeconds(it)) }
        assertEquals(listOf("1.00", "2.00", "3.00", "4.00"), payments.waiting().map { it.notice.amount })
        here.away = false
        // The connection stays, and the one that did not get through goes out once more.
        here.wait("all of them") { payments.waiting().isEmpty() && booked.size == 2 }
        assertEquals(listOf("1.00", "4.00"), booked)
        assertEquals(listOf("已记账", "服务器没有收：金额不对", "已经记过", "已记账"), payments.seen().map { it.outcome })
        val sent = here.asked.first()
        assertEquals("/api/money/notices", sent.path)
        val body = JSONObject(sent.body.readUtf8())
        assertEquals("wechat 100 true 2026-12-22T04:18:43Z", listOf("app", "cents", "out", "at").joinToString(" ") { body.get(it).toString() })
        // The wording itself stays on the phone.
        assertEquals(setOf("key", "app", "cents", "out", "at", "payee", "words"), body.keys().asSequence().toSet())
    }
}
