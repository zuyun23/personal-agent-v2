package dev.personalagent.ui

import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit

/** Days and times as people say them. */
object Days {
    private const val WEEK = "一二三四五六日"
    private val CLOCK = DateTimeFormatter.ofPattern("HH:mm")

    fun clock(time: LocalTime): String = time.format(CLOCK)

    /** 今天, 昨天, 明天, 周五, 12月9日, 2025年12月9日. */
    fun day(day: LocalDate, today: LocalDate): String = when (val away = ChronoUnit.DAYS.between(today, day)) {
        0L -> "今天"
        1L -> "明天"
        2L -> "后天"
        -1L -> "昨天"
        in 3L..6L -> "周" + WEEK[day.dayOfWeek.value - 1] + "（${day.monthValue}月${day.dayOfMonth}日）"
        else -> (if (day.year == today.year || away in 0..180) "" else "${day.year}年") + "${day.monthValue}月${day.dayOfMonth}日"
    }

    fun moment(at: Instant, now: Instant, zone: ZoneId): String {
        val then = at.atZone(zone)
        return day(then.toLocalDate(), now.atZone(zone).toLocalDate()) + " " + clock(then.toLocalTime())
    }

    /** Between two messages, when enough time went by to be worth saying. */
    fun between(before: Instant?, at: Instant, now: Instant, zone: ZoneId): String? {
        val near = before != null && ChronoUnit.MINUTES.between(before, at) < 60 &&
            before.atZone(zone).toLocalDate() == at.atZone(zone).toLocalDate()
        return if (near) null else moment(at, now, zone)
    }

    /** 8 秒, 2 分 5 秒. */
    fun length(seconds: Int): String = if (seconds < 60) "${seconds.coerceAtLeast(1)} 秒" else "${seconds / 60} 分 ${seconds % 60} 秒"
}
