package dev.personalagent.tray

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.RemoteInput
import dev.personalagent.R
import java.time.Instant

/** The notifications of this app in the phone's shade: how they look, and what their buttons
 * send. What they mean is the business of those who put them there. */
class Tray(
    private val context: Context,
    /** What opens when a notification is touched, and what its buttons are sent to. */
    private val page: Class<out Activity>,
    private val worker: Class<out Service>,
) {
    enum class Channel(val key: String, val label: String, val importance: Int) {
        NOTICES("notices", "提醒和消息", NotificationManager.IMPORTANCE_HIGH),

        /** Without a sound: the payment itself has just made one. */
        PAYMENTS("payments", "自动记账", NotificationManager.IMPORTANCE_LOW),
        STATUS("status", "连接状态", NotificationManager.IMPORTANCE_MIN),
    }

    /** A button. [reply]: it takes a text, and this is the hint in its field. */
    data class Press(val action: String, val label: String, val extras: Map<String, String> = emptyMap(), val reply: String? = null)

    private val manager = NotificationManagerCompat.from(context)

    val allowed: Boolean get() = manager.areNotificationsEnabled()

    fun channels() {
        val system = context.getSystemService(NotificationManager::class.java)
        Channel.entries.forEach {
            system.createNotificationChannel(NotificationChannel(it.key, it.label, it.importance).apply { setShowBadge(it != Channel.STATUS) })
        }
    }

    /** [page]: which one opens when it is touched. */
    fun show(
        id: Int,
        title: String,
        text: String = "",
        page: String = FIRST_PAGE,
        channel: Channel = Channel.NOTICES,
        presses: List<Press> = emptyList(),
        /** Changes one that is there already, without a sound. */
        quiet: Boolean = false,
        goesAfter: Long? = null,
        /** When it happened, if that is not now. */
        at: Instant? = null,
        open: Intent? = null,
    ) {
        val builder = NotificationCompat.Builder(context, channel.key)
            .setSmallIcon(R.drawable.ic_notice)
            .setContentTitle(title)
            .setContentText(text.ifEmpty { null })
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setPriority(if (channel == Channel.NOTICES) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_LOW)
            .setAutoCancel(true)
            .setOnlyAlertOnce(quiet)
            .setSilent(quiet || channel != Channel.NOTICES)
            .setContentIntent(touched(id, page, open))
        goesAfter?.let(builder::setTimeoutAfter)
        at?.let { builder.setShowWhen(true).setWhen(it.toEpochMilli()) }
        presses.forEachIndexed { index, press -> builder.addAction(button(id, index, press)) }
        try {
            manager.notify(id, builder.build())
        } catch (_: SecurityException) {
            // Not allowed; the settings page says so.
        }
    }

    /** The one the system wants to see for as long as the app works in the background. */
    fun status(text: String): Notification = NotificationCompat.Builder(context, Channel.STATUS.key)
        .setSmallIcon(R.drawable.ic_notice)
        .setContentTitle(context.getString(R.string.app_name))
        .setContentText(text)
        .setOngoing(true)
        .setSilent(true)
        .setShowWhen(false)
        .setContentIntent(touched(STATUS, FIRST_PAGE, null))
        .build()

    fun say(status: String) {
        try {
            manager.notify(STATUS, status(status))
        } catch (_: SecurityException) {
            // Not allowed, and then nobody sees it.
        }
    }

    fun remove(id: Int) = manager.cancel(id)

    fun clear() = manager.cancelAll()

    private fun touched(id: Int, on: String, open: Intent?): PendingIntent {
        val intent = open ?: Intent(context, page).setAction(OPEN).putExtra(PAGE, on)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        return PendingIntent.getActivity(context, id, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }

    private fun button(id: Int, index: Int, press: Press): NotificationCompat.Action {
        val intent = Intent(context, worker).setAction(press.action).putExtra(ID, id)
        press.extras.forEach { (name, value) -> intent.putExtra(name, value) }
        // The system puts what was typed into the intent, so that one has to be changeable.
        val flags = PendingIntent.FLAG_UPDATE_CURRENT or (if (press.reply != null) PendingIntent.FLAG_MUTABLE else PendingIntent.FLAG_IMMUTABLE)
        val sent = PendingIntent.getForegroundService(context, id * BUTTONS + index, intent, flags)
        return NotificationCompat.Action.Builder(0, press.label, sent).setAllowGeneratedReplies(false).apply {
            press.reply?.let { addRemoteInput(RemoteInput.Builder(TYPED).setLabel(it).build()) }
        }.build()
    }

    companion object {
        /** Opens the app on a page. */
        const val OPEN = "dev.personalagent.OPEN"
        const val PAGE = "page"

        /** The one that opens when none is named. */
        const val FIRST_PAGE = ""

        /** Of the notification a button belongs to. */
        const val ID = "notification"
        private const val TYPED = "typed"
        private const val BUTTONS = 4

        const val STATUS = 1
        const val UPDATE = 2
        const val ANSWER = 3
        const val MISSED = 4

        /** Others have the number of what they tell of, above these. */
        private const val FIRST = 16

        fun of(number: Long): Int = (number % (Int.MAX_VALUE / BUTTONS - FIRST)).toInt() + FIRST

        fun typed(intent: Intent): String? = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(TYPED)?.toString()?.trim()?.ifEmpty { null }
    }
}
