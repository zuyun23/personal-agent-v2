package dev.personalagent.pages.things

import dev.personalagent.pages.notes.Known
import dev.personalagent.pages.notes.Noted
import dev.personalagent.pages.plans.Plan
import dev.personalagent.pages.plans.Plans
import dev.personalagent.pages.reminders.Reminder
import dev.personalagent.pages.sides.Sides

/** Everything that can be in one side of the user's life. A new sort of thing is added here. */
data class Things(val sides: Sides, val known: Known, val plans: Plans, val reminders: List<Reminder>) {
    fun notes(key: String): List<Noted> = known.all.filter { sides.places[it.note.id] == key }

    fun plans(key: String): List<Plan> = plans.all.filter { sides.places[it.id] == key }

    fun reminders(key: String): List<Reminder> = reminders.filter { sides.places[it.id] == key }
}
