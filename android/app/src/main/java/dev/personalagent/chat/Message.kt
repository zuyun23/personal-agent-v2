package dev.personalagent.chat

import dev.personalagent.core.list
import dev.personalagent.core.text
import dev.personalagent.ui.Receipt
import org.json.JSONObject
import java.time.Instant
import java.time.OffsetDateTime

data class WebLink(val title: String, val url: String)

/** Something the assistant did on the way to its answer. */
data class Step(val verb: String, val about: String?, val ok: Boolean, val note: String?, val links: List<WebLink>) {
    /** 搜网页 → 搜了网页 */
    val did: String get() = verb.take(1) + "了" + verb.drop(1)

    companion object {
        fun of(json: JSONObject) = Step(
            json.getString("verb"), json.text("about"), json.getBoolean("ok"), json.text("note"),
            json.list("links").map { WebLink(it.getString("title"), it.getString("url")) },
        )
    }
}

data class Picture(val id: String, val width: Int, val height: Int)

/** The work of answering a question. [until] is when the model can be asked again, if that is known. */
data class Turn(val id: String, val status: String, val error: String?, val until: Instant? = null) {
    val over: Boolean get() = status == "done" || status == "failed"
}

/** Where a message belongs in the chat. */
data class Place(val first: Long, val second: Long) : Comparable<Place> {
    override fun compareTo(other: Place) = compareValuesBy(this, other, Place::first, Place::second)
}

data class Message(
    val id: String,
    val place: Place,
    val mine: Boolean,
    val text: String,
    val at: Instant,
    /** Of a question only. */
    val clientId: String? = null,
    val turn: Turn? = null,
    val pictures: List<Picture> = emptyList(),
    /** Of an answer only. */
    val steps: List<Step> = emptyList(),
    val seconds: Int = 0,
    val title: String? = null,
    val receipts: List<Receipt> = emptyList(),
) {
    companion object {
        fun of(json: JSONObject): Message {
            val place = json.getJSONArray("place")
            return Message(
                id = json.getString("id"),
                place = Place(place.getLong(0), place.getLong(1)),
                mine = json.getString("role") == "user",
                text = json.getString("text"),
                at = OffsetDateTime.parse(json.getString("at")).toInstant(),
                clientId = json.text("client_id"),
                turn = json.optJSONObject("turn")?.let(::turn),
                pictures = json.list("pictures").map { Picture(it.getString("id"), it.getInt("width"), it.getInt("height")) },
                steps = json.list("steps").map(Step::of),
                seconds = json.optInt("seconds"),
                title = json.text("title"),
                receipts = json.list("receipts").map(Receipt::of),
            )
        }

        fun turn(json: JSONObject) = Turn(json.getString("id"), json.getString("status"), json.text("error"), until(json))

        fun until(json: JSONObject) = json.text("until")?.let { OffsetDateTime.parse(it).toInstant() }
    }
}
