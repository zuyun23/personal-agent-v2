package dev.personalagent.chat

import dev.personalagent.core.Disk
import dev.personalagent.core.json
import dev.personalagent.core.objects
import dev.personalagent.core.text
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.Instant
import java.util.UUID

/** Something written that the server does not have yet. Sending it twice is safe: the server
 * knows it by its id. */
data class Unsent(
    val id: String,
    val text: String,
    val pictures: List<Chosen> = emptyList(),
    val at: Instant = Instant.now(),
    /** Why the server did not take it. It then waits for the user, not for the connection. */
    val problem: String? = null,
    /** The notification it was written in, to be told the answer. */
    val notification: Int? = null,
)

/** A picture that will go with a message: its name on the server, and the file here. */
data class Chosen(val id: String, val file: File, val width: Int, val height: Int, val uploaded: Boolean = false)

/** What was written and not sent, kept in a file so that it outlives the app. What is on screen
 * changes at once; the file follows. */
class Outbox(
    folder: File,
    /** Does one after the other, soon, and not on the thread that draws the screen. */
    private val later: (() -> Unit) -> Unit,
) {
    private val disk = Disk(File(folder, "outbox.json"))
    private val written = Disk(File(folder, "draft.json"))
    private val pictures = File(folder, "outbox")
    private val items = MutableStateFlow(emptyList<Unsent>())
    val waiting: StateFlow<List<Unsent>> = items

    /** Before anything else is done with it. */
    @Synchronized
    fun load() {
        // One that another version wrote in its own way does not take the others with it.
        items.value = disk.read().mapNotNull { runCatching { read(it) }.getOrNull() }
    }

    @Synchronized
    fun change(how: (List<Unsent>) -> List<Unsent>) {
        val before = items.value
        val after = how(before)
        items.value = after
        val kept = after.flatMap { it.pictures }.map { it.file }.toSet()
        val gone = before.flatMap { it.pictures }.map { it.file }.filter { it !in kept }
        later {
            store()
            gone.forEach { it.delete() }
        }
    }

    private fun store() = disk.write(items.value.map(::write))

    fun replace(id: String, how: (Unsent) -> Unsent) = change { all -> all.map { if (it.id == id) how(it) else it } }

    fun remove(id: String) = change { all -> all.filterNot { it.id == id } }

    /** Out of here and back to being written; its pictures stay. */
    @Synchronized
    fun take(id: String): Unsent? {
        val one = items.value.firstOrNull { it.id == id } ?: return null
        items.value -= one
        later(::store)
        return one
    }

    /** Keeps the picture itself until the server has the message it belongs to. */
    fun keep(jpeg: ByteArray, width: Int, height: Int): Chosen {
        pictures.mkdirs()
        val id = UUID.randomUUID().toString()
        val file = File(pictures, "$id.jpg")
        file.writeBytes(jpeg)
        return Chosen(id, file, width, height)
    }

    fun keepDraft(draft: Draft) = later { store(draft) }

    private fun store(draft: Draft) =
        if (draft.empty) written.clear() else written.write(listOf(write(Unsent("draft", draft.text, draft.pictures))))

    /** Now, and all of it: nothing is done [later] any more. */
    fun close(draft: Draft) {
        store()
        store(draft)
    }

    fun draft(): Draft? = runCatching { read(written.read().single()) }.getOrNull()?.let { Draft(it.text, it.pictures) }

    /** Pictures nobody refers to: chosen, and then the app was ended. */
    @Synchronized
    fun tidy(picked: Collection<Chosen>) {
        val kept = (items.value.flatMap { it.pictures } + picked).map { it.file }.toSet()
        pictures.listFiles().orEmpty().filter { it !in kept }.forEach { it.delete() }
    }

    private fun write(one: Unsent) = json(
        "id" to one.id, "text" to one.text, "at" to one.at.toEpochMilli(), "problem" to one.problem,
        "notification" to one.notification,
        "pictures" to JSONArray(
            one.pictures.map {
                json("id" to it.id, "file" to it.file.name, "width" to it.width, "height" to it.height, "uploaded" to it.uploaded)
            },
        ),
    )

    private fun read(json: JSONObject) = Unsent(
        id = json.getString("id"),
        text = json.getString("text"),
        at = Instant.ofEpochMilli(json.getLong("at")),
        problem = json.text("problem"),
        notification = if (json.isNull("notification")) null else json.getInt("notification"),
        pictures = json.getJSONArray("pictures").objects().map {
            Chosen(it.getString("id"), File(pictures, it.getString("file")), it.getInt("width"), it.getInt("height"), it.getBoolean("uploaded"))
        },
    )
}
