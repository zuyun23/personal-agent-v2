package dev.personalagent.link

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.util.concurrent.CopyOnWriteArrayList

/** The one way in which things are done with the server until they are done: reading what is
 * new, sending what was said or pressed. Whoever has such work gives it to a [Worker] and does
 * not think about connections, pauses and trying again. They all end with [scope], and with
 * nothing else: whatever goes wrong, the next time comes. */
class Workers(
    private val scope: CoroutineScope,
    private val link: Link,
    private val pauses: List<Long> = PAUSES,
    /** The phone is not to fall asleep for so long. */
    private val awake: (Long) -> Unit = {},
    /** Told of what should never happen. The work is tried again all the same. */
    private val odd: (Throwable) -> Unit,
) {
    private val all = CopyOnWriteArrayList<Worker>()

    init {
        whenever(link.changed) { all.forEach(Worker::ask) }
    }

    /** It works for the first time when it is asked to, or when the server says that something
     * changed. */
    fun worker(work: suspend () -> Unit): Worker = Worker(work).also {
        all += it
        scope.launch { it.run() }
    }

    /** Does something each time, for as long as there is anybody. */
    fun <T> whenever(happens: Flow<T>, what: suspend (T) -> Unit) {
        scope.launch { happens.collect { guarded { what(it) } } }
    }

    /** Null when something went wrong that never should. Also when it was no [Exception]: a
     * picture too large for the memory must not end the sending of everything after it. */
    private suspend fun <T : Any> guarded(what: suspend () -> T): T? = try {
        what()
    } catch (e: Throwable) {
        currentCoroutineContext().ensureActive()
        odd(e)
        null
    }

    inner class Worker internal constructor(private val work: suspend () -> Unit) {
        private val asked = MutableStateFlow(0L)
        private val done = MutableStateFlow(0L)

        /** There may be something to do. */
        fun ask() = asked.update { it + 1 }

        /** Suspends until all is done that was asked for until now, or nobody works any more. */
        suspend fun finished() {
            val upTo = asked.value
            scope.launch { done.first { it >= upTo } }.join()
        }

        internal suspend fun run() {
            var tries = 0
            while (true) {
                asked.first { it > done.value }
                link.awaitOn()
                val upTo = asked.value
                if (guarded(::through) == true) {
                    done.value = upTo
                    tries = 0
                    continue
                }
                withTimeoutOrNull(pauses[tries.coerceAtMost(pauses.lastIndex)]) { asked.first { it > upTo } }
                tries++
            }
        }

        /** False when it is worth trying once more. What does not pass by itself waits until
         * somebody asks again. */
        private suspend fun through(): Boolean = try {
            awake(WORKING)
            work()
            true
        } catch (trouble: Trouble) {
            if (trouble is Offline) link.probe()
            !trouble.passes
        }
    }

    private companion object {
        val PAUSES = listOf(2_000L, 5_000, 15_000, 60_000, 300_000)
        const val WORKING = 10_000L
    }
}

/** For work that is a list of things to send: one after the other. What the server does not
 * accept is over, and [refused] is told. One the server breaks over stays for the next time,
 * and does not hold up those behind it. */
suspend fun <T> oneByOne(waiting: Iterable<T>, refused: (T, Trouble) -> Unit, send: suspend (T) -> Unit) {
    var broken: Trouble? = null
    for (one in waiting) {
        try {
            send(one)
        } catch (trouble: Refused) {
            when {
                trouble.broken -> broken = trouble
                trouble.passes -> throw trouble
                else -> refused(one, trouble)
            }
        } catch (trouble: Strange) {
            // It was done, and only the answer is not understood.
            refused(one, trouble)
        }
    }
    broken?.let { throw it }
}
