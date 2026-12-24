package dev.personalagent.pages

import dev.personalagent.core.text
import dev.personalagent.link.Offline
import dev.personalagent.link.Server
import dev.personalagent.link.Trouble
import dev.personalagent.link.reading
import dev.personalagent.ui.Receipt
import dev.personalagent.ui.Said
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import org.json.JSONObject
import kotlin.coroutines.cancellation.CancellationException

/** Everything that is changed on a page goes through here: it leaves a receipt that can be taken
 * back, on whichever page the user is by then, and all pages are read [again]. */
class Changes(private val scope: CoroutineScope, private val server: Server, private val again: () -> Unit) {
    private val now = MutableStateFlow<Said?>(null)

    /** What is to be said of the last one. */
    val said: StateFlow<Said?> = now

    fun heard() {
        now.value = null
    }

    /** Suspends until it is done, and answers why it is not, or null. It goes on when whoever
     * asked has left, who is then told where they are. [same] is said when it was so already. */
    suspend fun make(same: String? = null, what: suspend (Server) -> JSONObject): String? {
        val work = scope.async { attempt { answer(what(server), same) } }
        try {
            return work.await()
        } catch (left: CancellationException) {
            scope.launch { work.await()?.let(::sorry) }
            throw left
        }
    }

    /** For what is pressed with nothing open that could say why it did not work. Answers whether
     * it was done. */
    suspend fun told(what: suspend (Server) -> JSONObject): Boolean = make(what = what)?.also(::sorry) == null

    fun start(what: suspend (Server) -> JSONObject) {
        scope.launch { told(what) }
    }

    fun undo(receipt: Receipt) {
        scope.launch {
            attempt { Said("已撤销：" + (server.post("/changes/${receipt.id}/undo").text("text") ?: receipt.text)) }?.let(::sorry)
        }
    }

    private fun answer(json: JSONObject, same: String?): Said? {
        val receipt = json.optJSONObject("receipt")?.let { reading { Receipt.of(it) } }
        return receipt?.let { Said(it.text, it) } ?: (json.text("said") ?: same)?.let { Said(it) }
    }

    private suspend fun attempt(what: suspend () -> Said?): String? = try {
        now.value = what()
        null
    } catch (trouble: Trouble) {
        words(trouble)
    } finally {
        // Also when it went wrong: what is on screen may be old, or only the answer got lost.
        again()
    }

    private fun sorry(why: String) {
        now.value = Said(why, problem = true)
    }

    /** Whether it was done is not known when only the answer got lost. */
    private fun words(trouble: Trouble) = when {
        trouble !is Offline -> trouble.words
        trouble.sent -> "没等到服务器回应，看看这里改了没有"
        else -> "连不上服务器，没有改"
    }
}
