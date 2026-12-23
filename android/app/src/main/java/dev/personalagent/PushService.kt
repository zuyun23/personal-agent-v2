package dev.personalagent

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.Network
import android.os.Build
import android.os.IBinder
import android.util.Log
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import dev.personalagent.link.Link
import dev.personalagent.notify.Notices
import dev.personalagent.tray.Tray
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Keeps the app alive in the background, so that the connection stays and reminders come
 * through, and takes what is pressed on notifications. What there is to do is done elsewhere. */
class PushService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private lateinit var network: ConnectivityManager.NetworkCallback

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        val home = home
        home.tray.channels()
        // Android ends the app when this comes late, whatever the reason for the start was.
        foreground()
        network = object : ConnectivityManager.NetworkCallback() {
            // Also when the phone changes from one network to another.
            override fun onAvailable(network: Network) {
                home.scope.launch { home.link.probe() }
            }
        }
        getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(network)
        scope.launch {
            home.who.collect {
                when (it) {
                    is Home.Who.One -> home.link.hold(HOLDER)
                    // Not when it was just started once more: that start is still to be looked at.
                    Home.Who.Nobody -> stopSelf(latest)
                    Home.Who.Unknown -> {}
                }
            }
        }
        scope.launch { home.link.state.collect { home.tray.say(words(it)) } }
        Waker.set(this)
    }

    private var latest = 0

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        latest = startId
        // Android wants to see this after every start.
        foreground()
        scope.launch {
            // Stored before anything else happens to this service.
            withContext(NonCancellable + Dispatchers.Default) { act(intent) }
            if (home.account == null) stopSelf(startId)
        }
        return START_STICKY
    }

    private suspend fun act(intent: Intent?) {
        val account = home.awaitReady()
        if (intent?.action == null) return
        val id = intent.getIntExtra(Tray.ID, 0)
        val taken = account?.take {
            when (intent.action) {
                Notices.PRESS -> notices.press(id, intent::getStringExtra)
                Notices.REPLY -> Tray.typed(intent)?.let { notices.reply(id, it, intent.getStringExtra(Notices.ABOUT)) }
            }
        }
        if (taken != true) home.tray.show(id, "没有处理：这台手机没有配对", "打开应用，重新配对以后再说", quiet = true)
    }

    private fun words(state: Link.State) = when (state) {
        Link.State.On -> "已连接"
        Link.State.Off, Link.State.Connecting -> "正在连接…"
        is Link.State.Broken -> state.why.words
    }

    private fun foreground() {
        val type = if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_REMOTE_MESSAGING else 0
        try {
            ServiceCompat.startForeground(this, Tray.STATUS, home.tray.status(words(home.link.state.value)), type)
        } catch (e: IllegalStateException) {
            // Started again by the system at a moment when it does not allow this.
            Log.w("PushService", "not in the foreground", e)
        }
    }

    override fun onDestroy() {
        getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(network)
        home.link.release(HOLDER)
        scope.cancel()
        // What was said a moment ago may have come after the system took it away.
        home.tray.remove(Tray.STATUS)
        super.onDestroy()
    }

    companion object {
        private const val HOLDER = "service"

        fun start(context: Context) {
            try {
                ContextCompat.startForegroundService(context, Intent(context, PushService::class.java))
            } catch (e: IllegalStateException) {
                // Not allowed from the background. The next time the app is opened it is.
                Log.w("PushService", "not started", e)
            }
        }
    }
}
