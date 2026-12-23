package dev.personalagent.pages

import dev.personalagent.core.text
import dev.personalagent.link.Offline
import dev.personalagent.link.Server
import dev.personalagent.link.Trouble
import dev.personalagent.link.Workers
import dev.personalagent.link.reading
import dev.personalagent.ui.Receipt
import dev.personalagent.ui.Said
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject

/** What every page beside the chat does: it shows what the server has, reads it again when
 * something changed while it is on screen, and makes changes that leave a receipt. What was
 * read stays on screen while the server is away. */
class Page<T : Any>(
    private val scope: CoroutineScope,
    private val server: Server,
    workers: Workers,
    private val read: suspend () -> T,
) {
    data class State<T>(val value: T? = null, val problem: String? = null, val said: Said? = null)

    private val now = MutableStateFlow(State<T>())
    val state: StateFlow<State<T>> = now
    private val visible = MutableStateFlow(false)

    /** Counts up when something else is to be shown. */
    private val subject = MutableStateFlow(0)
    private val looks = workers.worker {
        visible.first { it }
        look()
    }

    fun show(on: Boolean) {
        visible.value = on
        if (on && now.value.value == null) again()
    }

    fun again() = looks.ask()

    private suspend fun look() {
        val about = subject.value
        try {
            val value = reading { read() }
            now.update { if (subject.value == about) it.copy(value = value, problem = null) else it }
        } catch (trouble: Trouble) {
            now.update { if (subject.value == about) it.copy(problem = trouble.words) else it }
            throw trouble
        }
    }

    /** Something else is to be shown: what is there does not belong to it, nor does what is
     * just being read. */
    fun empty() {
        subject.update { it + 1 }
        now.value = State()
        again()
    }

    fun heard() = now.update { it.copy(said = null) }

    /** A change on the server. What it answers may hold a receipt, which is shown. */
    fun change(what: suspend (Server) -> JSONObject) {
        scope.launch {
            val said = try {
                what(server).optJSONObject("receipt")?.let { reading { Receipt.of(it) } }?.let { Said(it.text, it) }
            } catch (trouble: Trouble) {
                Said(words(trouble), problem = true)
            }
            now.update { it.copy(said = said) }
            again()
        }
    }

    /** Whether it was done is not known when only the answer got lost. */
    private fun words(trouble: Trouble) = when {
        trouble !is Offline -> trouble.words
        trouble.sent -> "没等到服务器回应，看看这里改了没有"
        else -> "连不上服务器，没有改"
    }

    fun undo(receipt: Receipt) {
        scope.launch {
            val said = try {
                Said("已撤销：" + (server.post("/changes/${receipt.id}/undo").text("text") ?: receipt.text))
            } catch (trouble: Trouble) {
                Said(words(trouble), problem = true)
            }
            now.update { it.copy(said = said) }
            again()
        }
    }
}
