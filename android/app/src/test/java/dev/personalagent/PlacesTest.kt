package dev.personalagent

import dev.personalagent.pages.At
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PlacesTest {
    @Test
    fun whereANotificationLeads() {
        // From before the update, from now, from nowhere.
        assertEquals(listOf(At.BOOK, At.PEOPLE, At.REMINDERS), listOf("MONEY", "MEMORY", "REMINDERS").map(Places::of))
        assertEquals(listOf(At.BOOK, "topic/t3", At.CHAT, At.CHAT, At.CHAT), listOf("book", "topic/t3", "CHAT", "nowhere", null).map(Places::of))
    }

    @Test
    fun everyPlaceLeadsBackToTheChat() {
        fun up(at: String): List<String> = Places.above(at)?.let { listOf(it) + up(it) }.orEmpty()
        assertEquals(listOf(At.MONEY, At.ABOUT, At.CHAT), up(At.BOOK))
        assertEquals(listOf(At.ABOUT, At.CHAT), up(At.side("t3")))
        assertEquals(listOf(At.SETTINGS, At.CHAT), up(At.PAYMENTS))
        assertNull(Places.above(At.CHAT))
    }

    @Test
    fun whatIsBelowAboutMeIsStillAboutMe() {
        for (at in listOf(At.ABOUT, At.side("money"), At.side("health"), At.BOOK, At.PEOPLE, At.PLANS, At.MEMORY)) assertEquals(at, Tab.ABOUT, Places.tab(at))
        assertNull(Places.tab(At.SETTINGS))
        for (tab in Tab.entries) assertEquals(tab, Places.tab(tab.at))
    }
}
