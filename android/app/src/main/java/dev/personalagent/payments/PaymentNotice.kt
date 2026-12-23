package dev.personalagent.payments

/** What a payment notification of WeChat or Alipay says. Anything not
 * clearly one finished payment or receipt is left alone: a missed one comes with the bill, a
 * wrong one has to be found and deleted. */
data class PaymentNotice(
    val platform: String,
    val direction: String,
    val refund: Boolean,
    /** As the notice has it, without separators: 1234.50. */
    val amount: String,
    val counterparty: String?,
    /** Which wording matched, so two notices about one payment can be told from two payments. */
    val rule: String,
) {
    /** 微信付款 18.50 元 */
    val name: String
        get() {
            val app = if (platform == "wechat") "微信" else "支付宝"
            val way = if (refund) "退款" else if (direction == "in") "收款" else "付款"
            return "$app$way $amount 元"
        }

    companion object {
        const val WECHAT = "com.tencent.mm"
        const val ALIPAY = "com.eg.android.AlipayGphone"

        /** WeChat's own payment accounts. Chats have the friend's name as the title, so what a
         * friend writes is never looked at. */
        private val WECHAT_TITLES = setOf("微信支付", "微信收款助手")
        private val COUNT = Regex("""^\[\d+条]\s*""")
        private val SENDER = Regex("""^微信支付\s*[:：]\s*""")
        private val AMOUNT = Regex("""[¥￥]\s*(\d[\d,]*(?:\.\d{1,2})?)|(\d[\d,]*(?:\.\d{1,2})?)\s*元""")

        /** Offers, plans, failures, and money moved between the user's own balances. */
        private val NOT_A_PAYMENT = Regex(
            "失败|未支付|未付|待支付|待付|待领|待还|领取|优惠券|消费券|立减|满减|可用|最高|抽奖|还款日|账单已出|" +
                "即将|将于|将在|预计|收益|转入|转出|提现|充值到|验证码|取消|过期|超时",
        )
        private val REFUND = Regex("退款(?!申请|失败)")
        private val IN = Regex("到账|向你付款|向您付款|收款成功|成功收款|已收款|微信支付收款|转账给你|转账给您|你收到|您收到|收钱|的收入")
        private val OUT = Regex("已支付|支付成功|付款成功|成功付款|成功支付|已付款|已扣款|扣款成功|成功扣款|扣费成功|的支出|付款金额|支付金额|消费成功|(?:成功|已)向[^，。]{2,30}付款")
        private val PAYER = Regex("^(.{1,20}?)(?:通过扫码)?向[你您]付款")
        private val PAYEE = Regex("(?:向|在|给)([^，。,\\s]{2,30}?)(?:成功)?(?:付款|支付|消费)")

        /** Whether the app looks at it at all. */
        fun mayBe(app: String, title: String?): Boolean =
            (app == WECHAT && title?.replace(COUNT, "")?.trim() in WECHAT_TITLES) || app == ALIPAY

        fun clean(text: String): String = text.trim().replace(COUNT, "").replace(SENDER, "").trim()

        fun hasAmount(text: String): Boolean = AMOUNT.containsMatchIn(text)

        fun parse(app: String, title: String?, text: String?): PaymentNotice? {
            if (!mayBe(app, title) || text == null) return null
            val words = clean(text)
            val all = "${title.orEmpty()} $words"
            if (NOT_A_PAYMENT.containsMatchIn(all)) return null
            val amount = amount(words) ?: amount(title.orEmpty()) ?: return null
            val refund = REFUND.containsMatchIn(all)
            // Both words, as in "收款方已到账，支付成功", say too little to choose.
            val incoming = IN.find(all)
            val outgoing = OUT.find(all)
            val hit = when {
                refund -> REFUND.find(all)!!
                incoming != null && outgoing == null -> incoming
                outgoing != null && incoming == null -> outgoing
                else -> return null
            }
            val coming = refund || incoming != null
            return PaymentNotice(
                platform = if (app == WECHAT) "wechat" else "alipay",
                direction = if (coming) "in" else "out",
                refund = refund,
                amount = amount,
                counterparty = when {
                    refund -> null
                    coming -> PAYER.find(words)?.groupValues?.get(1)?.trim()
                    else -> PAYEE.find(words)?.groupValues?.get(1)
                },
                rule = hit.value,
            )
        }

        /** The one amount in it; with several, such as a discount beside it, none is sure. */
        private fun amount(text: String): String? {
            val found = AMOUNT.findAll(text).map { m -> m.groupValues.drop(1).first { it.isNotEmpty() }.replace(",", "") }
                .mapNotNull { it.toBigDecimalOrNull() }.map { it.setScale(2) }.distinct().toList()
            return found.singleOrNull()?.takeIf { it.signum() > 0 }?.toPlainString()
        }
    }
}
