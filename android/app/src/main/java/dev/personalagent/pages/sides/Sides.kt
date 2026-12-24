package dev.personalagent.pages.sides

import dev.personalagent.core.json
import dev.personalagent.core.list
import dev.personalagent.core.text
import dev.personalagent.link.Server
import org.json.JSONObject

/** One side of the user's life. */
data class Side(
    val key: String,
    val name: String,
    /** Only those the user made have one. */
    val number: Int?,
    val about: String,
    /** What belongs to it is just being looked for. */
    val looking: Boolean,
) {
    val own: Boolean get() = number != null
}

/** All of them, and what is where: a thing is in one of them at most, by its id. */
data class Sides(val all: List<Side>, val places: Map<String, String>) {
    fun find(key: String): Side? = all.firstOrNull { it.key == key }

    fun of(id: String): Side? = places[id]?.let(::find)

    /** Where a thing could be. What is about somebody else can only be in one the user made. */
    fun open(others: Boolean): List<Side> = all.filter { it.own || !others }

    companion object {
        const val NAME = 12
        const val ABOUT = 60

        suspend fun read(server: Server): Sides {
            val json = server.get("/topics")
            val places = json.getJSONObject("places")
            return Sides(
                json.list("topics").map {
                    Side(it.getString("key"), it.getString("name"), if (it.isNull("number")) null else it.getInt("number"), it.text("about").orEmpty(), it.optBoolean("looking"))
                },
                places.keys().asSequence().associateWith(places::getString),
            )
        }

        /** Answers with its key too. */
        suspend fun make(server: Server, name: String): JSONObject = server.post("/topics", json("name" to name))

        suspend fun change(server: Server, side: Side, name: String, about: String): JSONObject = server.send(
            "PATCH", "/topics/${side.key}",
            JSONObject().apply {
                if (name != side.name) put("name", name)
                if (about != side.about) put("about", about)
            },
        )

        suspend fun remove(server: Server, side: Side): JSONObject = server.send("DELETE", "/topics/${side.key}")

        suspend fun put(server: Server, id: String, key: String?): JSONObject = server.send("PUT", "/topics/things/$id", json("topic" to key))
    }
}
