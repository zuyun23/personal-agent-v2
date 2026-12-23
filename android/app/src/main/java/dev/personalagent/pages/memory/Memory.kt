package dev.personalagent.pages.memory

import dev.personalagent.core.list
import dev.personalagent.core.strings
import dev.personalagent.core.text
import dev.personalagent.link.Server
import org.json.JSONObject
import java.time.LocalDate

data class Note(val id: String, val text: String, val said: LocalDate, val until: LocalDate?, val doubted: Boolean, val quote: String?)

data class PersonDay(val id: String, val what: String, val date: String, val away: String)

data class Person(
    val id: String,
    val name: String,
    val relation: String?,
    val otherNames: List<String>,
    val days: List<PersonDay>,
    val notes: List<Note>,
)

/** What the assistant knows about the user and the people around them. */
data class Memory(val people: List<Person>, val notes: List<Note>) {
    companion object {
        suspend fun read(server: Server): Memory {
            val json = server.get("/memory")
            return Memory(
                json.list("people").map { person ->
                    Person(
                        person.getString("id"), person.getString("name"), person.text("relation"),
                        person.getJSONArray("other_names").strings(),
                        person.list("days").map { PersonDay(it.getString("id"), it.getString("what"), it.getString("date"), it.getString("away")) },
                        person.list("notes").map(::note),
                    )
                },
                json.list("notes").map(::note),
            )
        }

        private fun note(json: JSONObject) = Note(
            json.getString("id"), json.getString("text"), LocalDate.parse(json.getString("said")),
            json.text("until")?.let(LocalDate::parse), json.getBoolean("doubted"), json.text("quote"),
        )
    }
}
