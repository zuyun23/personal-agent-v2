package dev.personalagent.ui

import dev.personalagent.pages.money.cents
import dev.personalagent.pages.money.yuan
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.time.LocalDate
import java.time.ZoneId

class DaysTest {
    private val today = LocalDate.of(2026, 12, 30)
    private val zone = ZoneId.of("Asia/Shanghai")

    @Test
    fun daysAsPeopleSayThem() {
        val said = listOf(-400L, -2, -1, 0, 1, 2, 3, 6, 7, 300).map { Days.day(today.plusDays(it), today) }
        assertEquals(
            listOf("2025年11月25日", "12月28日", "昨天", "今天", "明天", "后天", "周六（1月2日）", "周二（1月5日）", "1月6日", "2027年10月26日"),
            said,
        )
    }

    @Test
    fun aTimeOnlyWhereItSaysSomething() {
        val now = today.atTime(20, 0).atZone(zone).toInstant()
        assertEquals("今天 19:00", Days.between(null, now.minusSeconds(3600), now, zone))
        assertNull(Days.between(now.minusSeconds(3600), now.minusSeconds(600), now, zone))
        assertEquals("今天 20:00", Days.between(now.minusSeconds(3700), now, now, zone))
        assertEquals("2 分 5 秒", Days.length(125))
        assertEquals("1 秒", Days.length(0))
    }

    @Test
    fun amounts() {
        assertEquals(listOf("0.05", "12", "1,234.50"), listOf(5L, 1200L, 123_450L).map(::yuan))
        assertEquals(listOf(3200L, 1850L, 123_450L), listOf("32", " 18.5 ", "1,234.50").map(::cents))
        listOf("", "0", "-3", "1.234", "abc", "99999999999").forEach { assertNull(it, cents(it)) }
    }
}
