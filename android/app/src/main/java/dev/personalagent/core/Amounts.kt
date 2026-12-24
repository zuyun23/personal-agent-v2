package dev.personalagent.core

import java.util.Locale
import kotlin.math.abs

/** 1,234.50; whole amounts without the cents. */
fun yuan(cents: Long): String {
    val all = abs(cents)
    val whole = String.format(Locale.US, "%,d", all / 100)
    return (if (cents < 0) "−" else "") + if (all % 100 == 0L) whole else whole + String.format(Locale.US, ".%02d", all % 100)
}

/** What was typed as an amount, in cents; null when it is none. */
fun cents(typed: String, least: Long = 1): Long? = parts(typed, 9, 2)
    ?.let { (whole, rest) -> whole.toLong() * 100 + rest.padEnd(2, '0').toLong() }?.takeIf { it >= least }

/** What was typed as a number, "1234.5"; null when it is none. */
fun number(typed: String): String? = parts(typed, 11, 3)
    ?.let { (whole, rest) -> whole.toLong().toString() + rest.trimEnd('0').let { if (it.isEmpty()) "" else ".$it" } }

private fun parts(typed: String, before: Int, after: Int): List<String>? =
    Regex("""(\d{1,$before})(?:\.(\d{1,$after}))?""").matchEntire(typed.trim().replace(Regex("[,，]"), ""))?.destructured?.toList()
