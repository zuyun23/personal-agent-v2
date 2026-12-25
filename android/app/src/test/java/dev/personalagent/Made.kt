package dev.personalagent

import dev.personalagent.pages.money.Balance
import dev.personalagent.pages.money.Compared
import dev.personalagent.pages.money.Entry
import dev.personalagent.pages.money.Finding
import dev.personalagent.pages.money.Findings
import dev.personalagent.pages.money.Going
import dev.personalagent.pages.money.Kind
import dev.personalagent.pages.money.Month
import dev.personalagent.pages.money.Overview
import dev.personalagent.pages.money.Paid
import dev.personalagent.pages.money.Sum
import dev.personalagent.pages.money.Usual
import dev.personalagent.pages.notes.Interest
import dev.personalagent.pages.notes.Interests
import dev.personalagent.pages.notes.Known
import dev.personalagent.pages.notes.Note
import dev.personalagent.pages.notes.Person
import dev.personalagent.pages.notes.PersonDay
import dev.personalagent.pages.notes.Sentence
import dev.personalagent.pages.plans.Ended
import dev.personalagent.pages.plans.Mark
import dev.personalagent.pages.plans.Plan
import dev.personalagent.pages.plans.Plans
import dev.personalagent.pages.plans.Step
import dev.personalagent.pages.reminders.Reminder
import dev.personalagent.pages.sides.Side
import dev.personalagent.pages.sides.Sides
import dev.personalagent.pages.things.Things
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.YearMonth
import java.time.ZoneId

/** Somebody's life, for drawing it. All people and numbers are made up. */
object Made {
    val today: LocalDate = LocalDate.of(2026, 3, 11)
    val zone: ZoneId = ZoneId.of("Asia/Shanghai")
    val now: Instant = today.atTime(20, 15).atZone(zone).toInstant()

    private fun at(day: Long, hour: Int) = today.plusDays(day).atTime(hour, 0).atZone(zone).toInstant()

    val reminders = listOf(
        Reminder("r1", "reminder", "吃药", null, "每天 21:00", now.plusSeconds(2700), now.minusSeconds(80_000)),
        Reminder("r2", "reminder", "收拾行李", null, null, at(6, 20), null),
        Reminder("r3", "todo", "给自行车补胎", null, null, null, null),
        Reminder("r4", "task", "下周天气", "看看下周的天气，下雨的日子列出来", "每周日 20:00", at(4, 20), null),
        Reminder("r5", "reminder", "交房租", null, "每月12日 09:00", at(1, 9), null),
        Reminder("r6", "reminder", "去看瓷砖样板", null, null, at(3, 10), null),
    )

    private fun note(id: String, text: String, ago: Long, until: LocalDate? = null, doubted: Boolean = false, quote: String? = null) =
        Note(id, text, today.minusDays(ago), until, doubted, quote)

    val known = Known(
        listOf(
            Person(
                "p1", "周敏", "姐姐", listOf("敏姐"), listOf(PersonDay("d1", "生日", "3月20日", today.plusDays(9), "还有 9 天")),
                listOf(note("n1", "在成都开花店", 40, quote = "我姐在成都开了家花店")),
            ),
            Person("p2", "阿青", "朋友", emptyList(), emptyList(), listOf(note("n9", "厨房想要浅色台面", 1))),
        ),
        listOf(
            note("n2", "在准备六月的日语考试，每天早上学一小时", 3, today.plusDays(80)),
            note("n3", "膝盖不舒服，暂时不跑步", 60, doubted = true),
            note("n4", "瓷砖选了浅灰", 2),
            note("n5", "预算八万，厨房占一半", 5),
            note("n6", "对花生过敏", 90),
            note("n7", "装修队姓王，四月进场", 4),
        ),
        listOf(
            Sentence("你在准备六月的日语考试。", listOf("n2")), Sentence("家里正在装修，四月进场。", listOf("n4", "n7")),
            Sentence("姐姐周敏在成都开花店。", listOf("n1")), Sentence("你对花生过敏。", listOf("n6")),
        ),
    )

    val plans = Plans(
        listOf(
            Plan("g1", "去日本", LocalDate.of(2026, 9, 30), "12,500 / 30,000 元", "每月约 2,500 元，到9月30日", 0.42f, target = "30000", unit = "元", now = "12500", follows = "旅行存款"),
            Plan("g2", "每周游泳三次", null, "这周 2 / 3 次", "上周 2 次", week = listOf(true, false, true, false, false, false, false), marks = listOf(Mark("k1", today, null, null), Mark("k2", today.minusDays(2), null, "和阿青一起"))),
            Plan(
                "g3", "装修完工", LocalDate.of(2026, 6, 30), "1 / 4 步", "下一步：水电", 0.25f,
                steps = listOf(Step("s1", "拆旧", true), Step("s2", "水电", false), Step("s3", "贴砖", false), Step("s4", "刷墙", false)),
            ),
            Plan("g4", "减到 65 公斤", null, "69.5 → 65 公斤", "还差 4.5 公斤", 0.36f, target = "65", unit = "公斤", now = "69.5", marks = listOf(Mark("k3", today.minusDays(6), "69.5 公斤", "早上量的"))),
        ),
        "几个存钱的计划加起来，每月约 2,500 元", 2, listOf(Ended("g9", "读完十本书", true, today.minusDays(30))),
    )

    val sides = Sides(
        listOf(Side("t2", "考驾照", 2, "", true), Side("t1", "装修", 1, "", false), Side("money", "财务", null, "", false), Side("health", "健康", null, "", false)),
        mapOf(
            "g1" to "money", "g2" to "health", "g4" to "health", "g3" to "t1", "r6" to "t1", "r5" to "money", "r1" to "health",
            "n4" to "t1", "n5" to "t1", "n7" to "t1", "n9" to "t1", "n6" to "health", "n3" to "health",
        ),
    )

    val things = Things(sides, known, plans, reminders)
    val nobody = Things(Sides(sides.all.filter { !it.own }, emptyMap()), Known(emptyList(), emptyList()), Plans(emptyList(), null, 2, emptyList()), emptyList())

    private fun line(days: Int, day: (Int) -> Long) = (1..days).runningFold(0L) { sum, n -> sum + day(n) }.drop(1)
    private val thisMonth = line(11) { if (it == 5) 120_000 else 3_100L + it * 370 }
    private val lastMonth = line(28) { if (it == 5) 120_000 else 4_200L + (it * 53 % 7) * 900 }

    private fun sum(month: Int, spent: Long, earned: Long, fair: Boolean = true, reason: String? = null, entries: Int = 40) =
        Sum(YearMonth.of(2026, 3).plusMonths(month.toLong()), entries, spent, earned, fair, reason)

    val findings = Findings(
        true,
        listOf(
            Finding("f1", "周末上午常去蓝天羽毛球馆", "11月8日到3月8日 21 次里有 21 次在星期六、日", null, false, listOf(Paid(today.minusDays(3), "蓝天羽毛球馆 场地费", 6000), Paid(today.minusDays(10), "蓝天羽毛球馆", 6000))),
            Finding("f2", "每个月付给阿宁", "连着 4 个月都有，每次约 3,200 元", "房租", true, emptyList()),
        ),
    )

    val interests = Interests(true, listOf(Interest("i1", "吃喝", 4, today.minusDays(1), listOf("水煮鱼" to 3, "麻婆豆腐" to 1), listOf(today.minusDays(1) to "水煮鱼怎么做才嫩", today.minusDays(6) to "麻婆豆腐要不要焯水"))))

    val overview = Overview(
        listOf(Balance("p1", "招商卡", false, 3_200_000, today.minusDays(3)), Balance("p2", "旅行存款", false, 1_250_000, today.minusDays(40)), Balance("p3", "花呗", true, 86_050, today.minusDays(3))),
        Going(
            YearMonth.of(2026, 3), 31, thisMonth.last(), 20_000, 3_200,
            listOf("住房" to 120_000L, "餐饮" to 31_250L, "交通" to 21_600L, "水电通讯" to 6_600L), listOf("微信" to today.minusDays(1)),
            thisMonth, lastMonth, Compared(today, thisMonth.last(), lastMonth[10]),
        ),
        Usual(listOf(YearMonth.of(2025, 12), YearMonth.of(2026, 1), YearMonth.of(2026, 2)), 312_000, 850_000, 538_000),
        listOf(
            sum(-7, 0, 0, entries = 0), sum(-6, 0, 0, entries = 0), sum(-5, 41_000, 0, fair = false, reason = "只有后面几天的账"), sum(-4, 354_000, 850_000),
            sum(-3, 298_000, 850_000), sum(-2, 402_500, 1_250_000), sum(-1, 268_000, 850_000), sum(0, thisMonth.last(), 0, fair = false, reason = "这个月还没过完"),
        ),
    )

    private fun entry(id: String, day: Long, cents: Long, text: String?, kind: Kind = Kind.SPENT, category: String? = null, payee: String? = null, maybe: String? = null) =
        Entry(id, today.minusDays(day), if (payee != null) LocalTime.of(12, 20) else null, cents, kind, category, text, payee, maybe, from = listOf(if (payee != null) "微信账单" else "对话"))

    val month = Month(
        YearMonth.of(2026, 3), 176_450, 850_000, 20_000, 3_600, 3_200,
        listOf("住房" to 120_000L, "餐饮" to 31_250L, "交通" to 21_600L, "其他" to 3_600L),
        listOf("餐饮", "交通", "购物", "住房", "水电通讯", "医疗", "娱乐", "学习", "人情", "其他"),
        listOf(
            entry("m1", 0, 3_200, "午饭", category = "餐饮"), entry("m2", 0, 3_200, null, payee = "巷口面馆", maybe = "m1"),
            entry("m3", 0, 1_850, "打车", category = "交通"), entry("m4", 1, 850_000, "工资", Kind.EARNED),
            entry("m5", 1, 20_000, null, Kind.RECEIVED, payee = "转账"), entry("m6", 2, 120_000, "房租", category = "住房"),
            entry("m7", 3, 2_600, null, category = "购物", payee = "街角咖啡"),
        ),
    )
}
