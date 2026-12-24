package dev.personalagent

import androidx.annotation.DrawableRes
import dev.personalagent.pages.At

/** What is always in reach at the foot. */
enum class Tab(val title: String, @DrawableRes val icon: Int, val at: String) {
    CHAT("对话", R.drawable.ic_chat, At.CHAT),
    REMINDERS("提醒", R.drawable.ic_reminders, At.REMINDERS),
    ABOUT("关于我", R.drawable.ic_about, At.ABOUT),
}

/** How the places lie to each other. */
object Places {
    private val below = setOf(At.MONEY, At.PEOPLE, At.PLANS, At.MEMORY, At.TOPIC)
    private val all = below + setOf(At.CHAT, At.REMINDERS, At.ABOUT, At.BOOK, At.SETTINGS, At.PAYMENTS)

    /** As earlier versions called them. Their notifications may still be there after an update. */
    private val old = mapOf("REMINDERS" to At.REMINDERS, "MONEY" to At.BOOK, "MEMORY" to At.PEOPLE)

    private fun first(at: String) = at.substringBefore('/')

    /** Where a notification leads. */
    fun of(key: String?): String = old[key] ?: key?.takeIf { first(it) in all } ?: At.CHAT

    /** One step up. Null where there is none. */
    fun above(at: String): String? = when (first(at)) {
        At.CHAT -> null
        in below -> At.ABOUT
        At.BOOK -> At.MONEY
        At.PAYMENTS -> At.SETTINGS
        else -> At.CHAT
    }

    fun isTab(at: String) = tab(at)?.at == at

    fun tab(at: String): Tab? = when (first(at)) {
        At.CHAT -> Tab.CHAT
        At.REMINDERS -> Tab.REMINDERS
        At.SETTINGS, At.PAYMENTS -> null
        else -> Tab.ABOUT
    }
}
