package dev.personalagent

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.SystemClock
import dev.personalagent.payments.PaymentListener
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/** After the phone was switched on or the app was updated, and every quarter of an hour: is
 * the service there, does the connection still work, and was anything missed? Asleep, the
 * phone notices none of that by itself. */
class Waker : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val home = context.home
        if (!home.store.paired) return
        // Before anything else: the next time must not depend on this one going well.
        set(context)
        val sleep = home.awake.during(LONGEST)
        val pending = goAsync()
        home.scope.launch {
            try {
                withTimeoutOrNull(LONGEST) {
                    home.awaitReady() ?: return@withTimeoutOrNull
                    PushService.start(context)
                    if (home.store.payments) PaymentListener.rebind(context)
                    home.wake()
                }
            } finally {
                pending.finish()
                sleep()
            }
        }
    }

    companion object {
        private const val EVERY = 15 * 60_000L

        /** The system gives a receiver a minute at most. */
        private const val LONGEST = 25_000L

        fun set(context: Context) {
            val intent = PendingIntent.getBroadcast(
                context, 0, Intent(context, Waker::class.java), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            context.getSystemService(AlarmManager::class.java)
                .setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, SystemClock.elapsedRealtime() + EVERY, intent)
        }
    }
}
