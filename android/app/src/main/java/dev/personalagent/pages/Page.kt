package dev.personalagent.pages

import dev.personalagent.link.Trouble
import dev.personalagent.link.Workers
import dev.personalagent.link.reading
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update

/** One answer of the server, for all who show it: read again when something changed while it is
 * on screen. What was read stays there while the server is away. */
class Page<T : Any>(workers: Workers, private val read: suspend () -> T) {
    data class State<out T>(
        val value: T? = null,
        val problem: String? = null,
        /** Read after everything that was done from this phone. */
        val fresh: Boolean = false,
    )

    private val now = MutableStateFlow(State<T>())
    val state: StateFlow<State<T>> = now

    /** By how many. One may come before the other leaves. */
    private val watched = MutableStateFlow(0)

    /** Counts up when something else is to be shown. */
    private val subject = MutableStateFlow(0)
    private val changes = MutableStateFlow(0)
    private val looks = workers.worker {
        watched.first { it > 0 }
        look()
    }

    fun show(on: Boolean) {
        watched.update { it + if (on) 1 else -1 }
        if (on && now.value.value == null) looks.ask()
    }

    fun again() {
        changes.update { it + 1 }
        now.update { it.copy(fresh = false) }
        looks.ask()
    }

    private suspend fun look() {
        val about = subject.value
        val known = changes.value
        try {
            val value = reading { read() }
            now.update { if (subject.value == about) State(value, fresh = changes.value == known) else it }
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
}

/** What is made of several: there as soon as all of them are, with what is wrong first. */
fun <T : Any> together(vararg all: Page.State<*>, make: () -> T): Page.State<T> = Page.State(
    if (all.all { it.value != null }) make() else null, all.firstNotNullOfOrNull { it.problem }, all.all { it.fresh },
)
