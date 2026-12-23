package dev.personalagent.payments

import android.app.Notification
import android.content.ComponentName
import android.content.Context
import android.provider.Settings
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import java.time.Instant

/** What the listener needs, given by the app: the system makes the listener, not we. */
interface PaymentsAt {
    /** Whether the user wants it, and somebody is signed in. */
    val paymentsWanted: Boolean
    fun payment(app: String, title: String?, text: String?, at: Instant)
}

/** Hears every notification, because Android has no smaller permission. All but those of WeChat
 * and Alipay are dropped here unread, and [PaymentNotice.mayBe] drops WeChat's chats. */
class PaymentListener : NotificationListenerService() {
    private val home get() = applicationContext as PaymentsAt

    /** What came while the system had ended the app is still in the shade. */
    override fun onListenerConnected() {
        connected = this
        scan()
    }

    override fun onListenerDisconnected() {
        connected = null
        // Some phones do not come back by themselves after an update or a cleaning up.
        rebind(this)
    }

    private fun scan() {
        if (!home.paymentsWanted) return
        runCatching { activeNotifications }.getOrNull().orEmpty().sortedBy { it.postTime }.forEach(::read)
    }

    override fun onNotificationPosted(sbn: StatusBarNotification) {
        if (home.paymentsWanted) read(sbn)
    }

    private fun read(sbn: StatusBarNotification) {
        val app = sbn.packageName
        if (app != PaymentNotice.WECHAT && app != PaymentNotice.ALIPAY) return
        val extras = sbn.notification.extras
        val title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString()
        val text = extras.getCharSequence(Notification.EXTRA_BIG_TEXT) ?: extras.getCharSequence(Notification.EXTRA_TEXT)
        // When the app says it happened; some leave it out.
        val said = sbn.notification.`when`
        val at = if (said in sbn.postTime - HOUR..sbn.postTime + 60_000) said else sbn.postTime
        home.payment(app, title, text?.toString(), Instant.ofEpochMilli(at))
    }

    companion object {
        private const val HOUR = 3_600_000L

        @Volatile
        private var connected: PaymentListener? = null

        /** Reads what is in the shade already: the user has just turned it on. */
        fun look() = connected?.scan() ?: Unit

        /** Asks the system for the connection, if it is allowed and not there. */
        fun rebind(context: Context) {
            if (connected == null && allowed(context)) runCatching { requestRebind(name(context)) }
        }

        fun name(context: Context) = ComponentName(context, PaymentListener::class.java)

        /** Allowed for this very service: under the same app name there may have been another. */
        fun allowed(context: Context): Boolean =
            Settings.Secure.getString(context.contentResolver, "enabled_notification_listeners").orEmpty()
                .split(':').mapNotNull(ComponentName::unflattenFromString).any { it == name(context) }
    }
}
