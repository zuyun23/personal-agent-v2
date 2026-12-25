package dev.personalagent.pages.notes

import dev.personalagent.core.list
import dev.personalagent.core.strings
import dev.personalagent.core.text
import dev.personalagent.link.Server
import org.json.JSONObject
import java.time.LocalDate

data class Note(val id: String, val text: String, val said: LocalDate, val until: LocalDate?, val doubted: Boolean, val quote: String?, val idea: Boolean = false) {
    /** Whether there is no question about it. */
    fun holds(today: LocalDate): Boolean = !doubted && (until == null || until >= today)
}

data class PersonDay(val id: String, val what: String, val date: String, val next: LocalDate, val away: String)

data class Person(
    val id: String,
    val name: String,
    val relation: String?,
    val otherNames: List<String>,
    val days: List<PersonDay>,
    val notes: List<Note>,
)

/** A note, and whom it is about when that is not the user. */
data class Noted(val note: Note, val person: Person? = null)

/** What the assistant says of the user, and the notes it has it from. */
data class Sentence(val text: String, val notes: List<String>)

/** What the assistant knows about the user and the people around them. [days] are the user's own. */
data class Known(val people: List<Person>, val notes: List<Note>, val portrait: List<Sentence> = emptyList(), val days: List<PersonDay> = emptyList()) {
    /** All of them, the newest first. */
    val all: List<Noted> = (notes.map { Noted(it) } + people.flatMap { person -> person.notes.map { Noted(it, person) } })
        .sortedByDescending { it.note.id.drop(1).toLongOrNull() }

    /** Whose day comes next is first. */
    val inOrder: List<Person> = people.sortedBy { it.days.firstOrNull()?.next ?: LocalDate.MAX }

    fun find(id: String): Noted? = all.firstOrNull { it.note.id == id }

    companion object {
        suspend fun read(server: Server): Known {
            val json = server.get("/memory")
            return Known(
                json.list("people").map { person ->
                    Person(
                        person.getString("id"), person.getString("name"), person.text("relation"),
                        person.getJSONArray("other_names").strings(),
                        person.list("days").map(::day),
                        person.list("notes").map(::note),
                    )
                },
                json.list("notes").map(::note),
                json.list("portrait").map { Sentence(it.getString("text"), it.getJSONArray("notes").strings()) },
                json.list("days").map(::day),
            )
        }

        suspend fun forget(server: Server, note: Note): JSONObject = server.send("DELETE", "/memory/notes/${note.id}")

        /** It was in doubt, and is as it was. */
        suspend fun still(server: Server, note: Note): JSONObject = server.send("POST", "/memory/notes/${note.id}/still")

        suspend fun drop(server: Server, day: PersonDay): JSONObject = server.send("DELETE", "/memory/days/${day.id}")

        private fun day(json: JSONObject) = PersonDay(
            json.getString("id"), json.getString("what"), json.getString("date"), LocalDate.parse(json.getString("next")), json.getString("away"),
        )

        private fun note(json: JSONObject) = Note(
            json.getString("id"), json.getString("text"), LocalDate.parse(json.getString("said")),
            json.text("until")?.let(LocalDate::parse), json.getBoolean("doubted"), json.text("quote"), json.optBoolean("idea"),
        )
    }
}
