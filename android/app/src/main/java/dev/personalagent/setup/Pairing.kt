package dev.personalagent.setup

import dev.personalagent.core.Store
import dev.personalagent.link.Keys
import dev.personalagent.link.Link
import dev.personalagent.link.SshWire
import dev.personalagent.link.Trouble
import dev.personalagent.link.Tunnel
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.getAndUpdate
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** The steps of pairing, and what was filled in so far: turning to another app for the
 * command must not lose it. */
class Pairing(
    private val scope: CoroutineScope,
    private val store: Store,
    private val keys: Keys,
    private val tunnel: Tunnel,
    private val link: Link,
    /** Hands in the code; returns what went wrong. */
    private val handIn: suspend (String) -> String?,
) {
    enum class Step { KEY, SERVER, CODE }

    data class State(
        val step: Step = Step.KEY,
        val command: String? = null,
        val host: String = "",
        val port: String = "22",
        /** A server compared once, whose key is kept. */
        val known: Boolean = false,
        /** What the server showed, to be compared by the user. */
        val probe: Tunnel.Probe? = null,
        val code: String = "",
        val busy: Boolean = false,
        /** Whether [host] and [port] are filled in with what is known already. */
        val begun: Boolean = false,
        val problem: String? = null,
    )

    private val now = MutableStateFlow(State())
    val state: StateFlow<State> = now

    fun begin() {
        if (now.value.command != null) return
        scope.launch(Dispatchers.IO) {
            now.update { it.copy(host = store.host, port = store.port.toString(), known = store.knowsServer, begun = true) }
            try {
                // Paired before, with this key and this server: only the code is a new one.
                val again = keys.exists() && store.knowsServer
                keys.make()
                val key = SshWire.publicKeyLine(keys.public(), "phone")
                now.update { it.copy(command = "sudo scripts/allow-phone.sh '$key'", problem = null, step = if (again) Step.CODE else it.step) }
            } catch (_: Exception) {
                now.update { it.copy(problem = Link.Why.KEY_LOST.words) }
            }
        }
    }

    fun host(text: String) = now.update { it.copy(host = text, problem = null) }

    fun port(text: String) = now.update { it.copy(port = text, problem = null) }

    fun code(text: String) = now.update { it.copy(code = text, problem = null) }

    fun step(to: Step) = now.update { it.copy(step = to, probe = null, problem = null) }

    fun connect() {
        val host = now.value.host
        val port = now.value.port.toIntOrNull()?.takeIf { it in 1..65535 } ?: 22
        work {
            val probe = runCatching { tunnel.probe(host, port) }.getOrNull();
            { if (probe == null) it.copy(problem = "连不上 $host 的 $port 端口") else it.copy(probe = probe) }
        }
    }

    fun same() {
        val probe = now.value.probe ?: return
        work {
            // Of the very server that was compared, whatever is in the fields by now.
            tunnel.trust(probe)
            store.host = probe.host
            store.port = probe.port
            link.restart();
            { it.copy(step = Step.CODE, host = probe.host, port = "${probe.port}", probe = null, known = true) }
        }
    }

    fun pair() {
        val code = now.value.code
        work {
            val problem = handIn(code);
            { if (problem == null) State() else it.copy(problem = problem) }
        }
    }

    /** One thing at a time. What comes of it and that it is over are seen together: the next
     * button may be pressed the moment it is there. */
    private fun work(what: suspend () -> (State) -> State) {
        if (now.getAndUpdate { it.copy(busy = true, problem = null) }.busy) return
        scope.launch(Dispatchers.IO) {
            val after = try {
                what()
            } catch (trouble: Trouble) {
                { it.copy(problem = trouble.words) }
            } catch (e: Exception) {
                currentCoroutineContext().ensureActive();
                { it.copy(problem = "没有成功，再试一次（${e.javaClass.simpleName}）") }
            }
            now.update { after(it).copy(busy = false) }
        }
    }
}
