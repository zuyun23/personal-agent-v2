package dev.personalagent.link

import android.util.Log
import com.jcraft.jsch.JSchException
import com.jcraft.jsch.JSchHostKeyException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.selects.select
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

/** Keeps the one connection to the server, for as long as anybody needs it: a page on screen,
 * the pairing, or the service in the background. Everything else in the app only asks whether
 * it is there, and is told when something changed. */
class Link(
    private val scope: CoroutineScope,
    /** Blocks until there is a way to the server; null when none is known yet. */
    private val road: () -> Way?,
    private val paired: () -> Boolean,
    private val times: Times = Times(),
    private val now: () -> Long = System::currentTimeMillis,
    /** Told of every sign of life of the server. */
    private val alive: (Long) -> Unit = {},
    /** The phone is not to fall asleep for so long. */
    private val awake: (Long) -> Unit = {},
) {
    /** Waits between tries, and the like, in milliseconds. */
    data class Times(
        val pauses: List<Long> = listOf(1_000, 2_000, 5_000, 15_000, 30_000, 60_000),
        /** When somebody has to do something first, and the server may count the attempts. */
        val refused: Long = 30 * 60_000,
        /** Kept this long after nobody needs it: a page turned round, another app for a moment. */
        val leaving: Long = 20_000,
        val probe: Long = 5_000,
        /** Something is heard from the server at least once in [HEARD_EVERY] seconds. */
        val silence: Long = 270_000,
        val fresh: Long = 150_000,
    )

    sealed interface State {
        /** Nobody needs it. */
        data object Off : State
        data object Connecting : State
        data object On : State
        data class Broken(val why: Why) : State
    }

    enum class Why(val words: String, /** Not without somebody doing something. */ val stays: Boolean = false) {
        NO_SERVER("还没有设置服务器", true),
        AWAY("连不上服务器"),
        KEY_LOST("读不到这台手机的钥匙，重启手机再试"),
        KEY_REFUSED("服务器不认这台手机的钥匙", true),
        WRONG_SERVER("服务器的指纹和核对过的不一样，没有连接", true),
        SILENT("连上了服务器，但助手没有回应"),
        SIGNED_OUT("配对已经失效，要重新配对"),
        TOO_OLD("这个版本太旧了，要先更新"),
    }

    private val now_ = MutableStateFlow<State>(State.Off)
    val state: StateFlow<State> = now_
    val on: Boolean get() = now_.value == State.On

    /** The port to ask on, while there is a way. */
    @Volatile
    var port: Int? = null
        private set

    private val news = MutableSharedFlow<Unit>(replay = 1, onBufferOverflow = BufferOverflow.DROP_OLDEST)

    /** Something may be new: the connection is back, or the server says so. Whoever begins to
     * listen late hears of the last time. */
    val changed: SharedFlow<Unit> = news

    private val holders = MutableStateFlow(emptySet<String>())
    private val pokes = Channel<Unit>(Channel.CONFLATED)
    private val drops = Channel<Unit>(Channel.CONFLATED)

    @Volatile
    private var heardAt = 0L

    private lateinit var server: Server

    fun start(server: Server) {
        this.server = server
        scope.launch { keep() }
    }

    fun hold(who: String) = holders.update { it + who }

    fun release(who: String) = holders.update { it - who }

    /** Try again now rather than after the pause. */
    fun poke() {
        pokes.trySend(Unit)
    }

    /** Begin anew: another server, or paired just now. */
    fun restart() {
        // Nobody is to take the old one for the new one.
        now_.compareAndSet(State.On, State.Connecting)
        drops.trySend(Unit)
        pokes.trySend(Unit)
    }

    suspend fun awaitOn() {
        state.first { it == State.On }
    }

    /** Is it really there? A connection can be dead without anybody noticing: another network,
     * or the phone slept. Asked when the app is opened, the network changes, and now and then. */
    suspend fun probe() {
        // Too old, there is a way all the same, and the new version may be coming through it.
        if (!on && state.value != State.Broken(Why.TOO_OLD)) return poke()
        val answered = withTimeoutOrNull(times.probe) { runCatching { server.get("/health") }.isSuccess } ?: false
        if (answered) heard() else restart()
    }

    /** Whether the server was heard as lately as it is when all is well. */
    val fresh: Boolean get() = on && now() - heardAt <= times.fresh

    private fun heard() {
        heardAt = now()
        // Whoever keeps count of it: a full disk is no reason to be without a connection.
        runCatching { alive(heardAt) }
    }

    private suspend fun keep() {
        var tries = 0
        while (true) {
            if (holders.value.isEmpty()) now_.value = State.Off
            holders.first { it.isNotEmpty() }
            // What was asked for until now is what happens next anyway.
            pokes.tryReceive()
            drops.tryReceive()
            now_.value = State.Connecting
            // Asleep, the phone would stop in the middle of it. Later on the alarm looks after it.
            if (tries < EAGER) awake(CONNECTING)
            val why = try {
                stay { tries = 0 }
            } catch (e: Throwable) {
                // Whatever it was: if this ended, the app would be deaf and look alive.
                currentCoroutineContext().ensureActive()
                Log.w("Link", "no connection", e)
                reason(e)
            }
            if (why == null) continue
            now_.value = State.Broken(why)
            val pause = if (why.stays) times.refused else times.pauses[tries.coerceAtMost(times.pauses.lastIndex)]
            tries++
            withTimeoutOrNull(pause) { pokes.receive() }
        }
    }

    /** One connection from beginning to end. Null when it was given up on purpose. */
    private suspend fun stay(connected: () -> Unit): Why? {
        // Not to be left half open.
        val way = withContext(Dispatchers.IO + NonCancellable) { road() } ?: return Why.NO_SERVER
        try {
            port = way.port
            val answer = withTimeoutOrNull(times.probe * 2) { runCatching { server.get("/health") } }
            answer?.exceptionOrNull()?.let { if (it !is Offline) throw it }
            if (answer?.isSuccess != true) return if (way.alive) Why.SILENT else Why.AWAY
            heard()
            connected()
            now_.value = State.On
            return coroutineScope {
                val listening = async {
                    if (!paired()) awaitCancellation()
                    try {
                        server.events("/updates?every=$HEARD_EVERY", times.silence / 1000, ::heard).collect {
                            awake(TELLING)
                            news.tryEmit(Unit)
                        }
                        Why.AWAY
                    } catch (_: TooOld) {
                        // The way stays open, or the new version could not come through it.
                        // Everybody else sees that there is no connection.
                        now_.value = State.Broken(Why.TOO_OLD)
                        withTimeoutOrNull(times.refused) { pokes.receive() }
                        null
                    }
                }
                val left = async {
                    while (true) {
                        holders.first { it.isEmpty() }
                        delay(times.leaving)
                        if (holders.value.isEmpty()) break
                    }
                }
                val broken = async { while (way.alive) delay(15_000) }
                news.tryEmit(Unit)
                try {
                    select {
                        listening.onAwait { it }
                        left.onAwait { null }
                        broken.onAwait { Why.AWAY }
                        drops.onReceive { null }
                    }
                } finally {
                    listOf(listening, left, broken).forEach { it.cancel() }
                }
            }
        } finally {
            port = null
            withContext(NonCancellable + Dispatchers.IO) { runCatching { way.close() } }
        }
    }

    private fun reason(e: Throwable): Why = when (e) {
        is Keys.Lost -> Why.KEY_LOST
        is SignedOut -> Why.SIGNED_OUT
        is TooOld -> Why.TOO_OLD
        is Refused, is Strange -> Why.SILENT
        is JSchHostKeyException -> Why.WRONG_SERVER
        is JSchException -> when {
            // Its own kind of exception is not used for a key that has changed.
            "HostKey" in e.message.orEmpty() -> Why.WRONG_SERVER
            e.message.orEmpty().startsWith("Auth ") -> Why.KEY_REFUSED
            else -> Why.AWAY
        }
        else -> Why.AWAY
    }

    private companion object {
        /** Each time wakes the phone's radio, so not more often than the networks between the
         * phone and the server need to keep a silent connection. */
        const val HEARD_EVERY = 120
        const val EAGER = 3
        const val CONNECTING = 20_000L
        const val TELLING = 10_000L
    }
}
