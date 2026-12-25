package dev.personalagent

import android.app.Application
import android.content.Context
import android.net.ConnectivityManager
import android.os.Build
import android.os.SystemClock
import dev.personalagent.chat.Pictures
import dev.personalagent.core.Store
import dev.personalagent.core.json
import dev.personalagent.link.Gaps
import dev.personalagent.link.Keys
import dev.personalagent.link.Link
import dev.personalagent.link.Server
import dev.personalagent.link.Token
import dev.personalagent.link.Trouble
import dev.personalagent.link.Tunnel
import dev.personalagent.link.Way
import dev.personalagent.link.Workers
import dev.personalagent.link.reading
import dev.personalagent.payments.PaymentListener
import dev.personalagent.setup.Pairing
import dev.personalagent.system.Awake
import dev.personalagent.system.Crashes
import dev.personalagent.system.Updater
import dev.personalagent.tray.Tray
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.dropWhile
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull
import java.io.File
import java.time.Instant
import java.util.concurrent.ConcurrentHashMap

/** What the app has whether or not somebody is signed in: the way to the server, the keys, the
 * notifications, and who is signed in. Everything that is theirs is in [Account]. Making it
 * touches neither the disk nor the keys: that happens in [begin], away from the screen. */
class Home(
    private val app: Application,
    /** Other ones only for the tests. */
    serverPort: Int = Tunnel.SERVER_PORT,
    times: Link.Times = Link.Times(),
    private val pace: Account.Pace = Account.Pace(),
) {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default + CoroutineExceptionHandler { _, error -> odd(error) })
    val store = Store(
        app.getSharedPreferences(BuildConfig.STORE, Context.MODE_PRIVATE),
        app.getSharedPreferences(BuildConfig.STORE + ".account", Context.MODE_PRIVATE),
        app.filesDir,
    )
    val tray = Tray(app, MainActivity::class.java, PushService::class.java)
    val crashes = Crashes(app.filesDir)
    val gaps = Gaps(app.filesDir)
    val awake = Awake(app)

    private val keys = Keys(BuildConfig.STORE)
    private val token = Token(store, keys)
    private val tunnel = Tunnel(store.knownHosts, serverPort = serverPort)
    val link = Link(scope, ::road, { token.value != null }, times, alive = { if (token.value != null) gaps.heard(it) }, awake = awake::keep)
    internal val server = Server({ link.port }, token::value, BuildConfig.VERSION_CODE.toString(), ::signedOut)
    private val workers = Workers(scope, link, odd = ::odd)
    val updater = Updater(server, BuildConfig.VERSION_CODE, app.filesDir)
    val pairing = Pairing(scope, store, keys, tunnel, link, ::pair)

    sealed interface Who {
        /** For the moment before that is known. */
        data object Unknown : Who
        data object Nobody : Who
        class One(val account: Account) : Who
    }

    private val now = MutableStateFlow<Who>(Who.Unknown)

    /** Who is signed in on this phone. */
    val who: StateFlow<Who> = now
    val account: Account? get() = (now.value as? Who.One)?.account

    /** Since the app was started. */
    @Volatile
    var askedNotifications = false

    /** Paired in this run of the app: what the system has to allow is still to be done. */
    val justPaired = MutableStateFlow(false)

    /** The user has asked for it, and the server is being told. */
    val leaving = MutableStateFlow(false)

    private val ready = CompletableDeferred<Unit>()

    /** One after the other: signing in and signing out. */
    private val changing = Mutex()

    fun begin() {
        scope.launch(Dispatchers.IO) {
            if (store.settle()) tray.clear()
            tray.channels()
            link.start(server)
            changing.withLock { if (store.paired) enter() else now.value = Who.Nobody }
            ready.complete(Unit)
        }
        workers.whenever(link.changed) { lookForUpdate() }
        workers.whenever(link.state) { if (it == Link.State.Broken(Link.Why.TOO_OLD)) lookForUpdate(urgent = true) }
    }

    /** Suspends until it is known who is signed in. Returns the account, if there is one. */
    suspend fun awaitReady(): Account? {
        ready.await()
        return account
    }

    /** Something that should never happen, and was survived. Noted once: it may come again
     * with every try. */
    private fun odd(error: Throwable) {
        if (known.add(Crashes.trace(error))) crashes.note(error, VERSION)
    }

    private val known = ConcurrentHashMap.newKeySet<String>()

    // --- the way to the server ---

    private fun road(): Way? {
        if (!store.knowsServer) return null
        token.read()
        return tunnel.open(store.host, store.port, keys.identity())
    }

    /** For the alarm clock in the background: is the way still there, and what is new? Also
     * asked when the connection is fine: what went wrong since is waiting for its next try, and
     * asleep the phone does not count the minutes. */
    suspend fun wake() {
        link.hold(ALARM)
        try {
            if (!link.fresh) link.probe()
            account?.notices?.run {
                look()
                finished()
            }
        } finally {
            link.release(ALARM)
        }
    }

    // --- signing in and out ---

    private val belongings = File(app.filesDir, "account")

    private fun enter() {
        now.value = Who.One(Account(app, belongings.apply { mkdirs() }, store, server, link, tray, crashes, pace, awake::keep, ::odd))
    }

    private suspend fun leave() {
        val account = account
        // First off the screen.
        now.value = Who.Nobody
        account?.close()
        link.restart()
    }

    private fun forget() {
        store.forget()
        belongings.deleteRecursively()
        Pictures.clear(app)
        tray.clear()
        crashes.clear()
        gaps.clear()
    }

    /** The server refused [which]. Only the pairing is over: the server, its key and what was
     * written stay, for when the phone is paired again. */
    private fun signedOut(which: String) {
        if (!token.clear(which)) return
        scope.launch { changing.withLock { if (token.value == null) leave() } }
    }

    /** Returns what went wrong, or null. The connection has to be held meanwhile. */
    private suspend fun pair(code: String): String? {
        // It may be resting for long: the key was refused until just now.
        if (!link.on) link.poke()
        val met = withTimeoutOrNull(CONNECT) { link.state.dropWhile { it is Link.State.Broken }.first { it == Link.State.On || it is Link.State.Broken && it.why.stays } }
        if (!link.on) {
            // Not what it is by now: it may be trying again already, and that says nothing.
            val why = ((met ?: link.state.value) as? Link.State.Broken)?.why ?: Link.Why.AWAY
            return why.words + if (why == Link.Why.KEY_REFUSED) "。点“上一步”回到第 1 步，把那行命令在服务器上运行一次" else ""
        }
        // The code works once. What comes back for it has to be kept, so that is tried first.
        runCatching { keys.seal("") }.onFailure { return Link.Why.KEY_LOST.words }
        val answer = try {
            server.post("/pair", json("code" to code.trim(), "device_name" to "${Build.MANUFACTURER} ${Build.MODEL}".take(60), "want_token" to true))
        } catch (trouble: Trouble) {
            return trouble.words
        }
        changing.withLock {
            val name = reading { answer.getString("name") }
            val owner = "$name ${tunnel.trusted()}"
            // What was written or seen here belongs to another account.
            if (store.owner != owner) forget()
            token.set(reading { answer.getString("token") })
            store.name = name
            store.owner = owner
            justPaired.value = true
            enter()
        }
        link.restart()
        PushService.start(app)
        // Paid since the last pairing ended, and still in the shade.
        PaymentListener.look()
        return null
    }

    suspend fun unpair() {
        leaving.value = true
        // Without a connection the server keeps a device that never comes back; it can be
        // removed there.
        withTimeoutOrNull(GOODBYE) { runCatching { server.post("/sign-out") } }
        changing.withLock {
            token.clear()
            leave()
            forget()
        }
        leaving.value = false
    }

    // --- from outside ---

    fun payment(app: String, title: String?, text: String?, at: Instant) {
        scope.launch { awaitReady()?.take { payments.take(app, title, text, at) } }
    }

    @Volatile
    private var lookedAt = 0L

    /** [urgent]: nothing else works any more with this version. */
    private suspend fun lookForUpdate(urgent: Boolean = false) {
        if (account == null) return
        if (!urgent && lookedAt != 0L && SystemClock.elapsedRealtime() - lookedAt < LOOK_EVERY) return
        val ready = updater.look(fetch = urgent || !app.getSystemService(ConnectivityManager::class.java).isActiveNetworkMetered)
        if (updater.state.value !is Updater.State.Failed) lookedAt = SystemClock.elapsedRealtime()
        if (ready == null || ready.code <= store.toldVersion) return
        store.toldVersion = ready.code
        tray.show(Tray.UPDATE, "新版本已经下载好", "点这里安装 ${ready.name}", open = Updater.installer(app, ready.file))
    }

    companion object {
        const val VERSION = "${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})"
        private const val ALARM = "alarm"
        private const val CONNECT = 30_000L
        private const val GOODBYE = 5_000L
        private const val LOOK_EVERY = 6 * 3_600_000L
    }
}
