package dev.personalagent

import android.app.Application
import android.os.SystemClock
import dev.personalagent.chat.Chat
import dev.personalagent.chat.Pictures
import dev.personalagent.core.Store
import dev.personalagent.link.Link
import dev.personalagent.link.Server
import dev.personalagent.link.Workers
import dev.personalagent.notify.Button
import dev.personalagent.notify.Kind
import dev.personalagent.notify.Notices
import dev.personalagent.pages.At
import dev.personalagent.pages.Changes
import dev.personalagent.pages.Page
import dev.personalagent.pages.money.Looking
import dev.personalagent.pages.money.Month
import dev.personalagent.pages.money.Findings
import dev.personalagent.pages.money.Overview
import dev.personalagent.pages.notes.Interests
import dev.personalagent.pages.notes.Known
import dev.personalagent.pages.plans.Plans
import dev.personalagent.pages.reminders.Reminder
import dev.personalagent.pages.sides.Sides
import dev.personalagent.payments.Payments
import dev.personalagent.system.Crashes
import dev.personalagent.tray.Tray
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.job
import kotlinx.coroutines.launch
import java.io.File
import java.time.YearMonth
import java.util.concurrent.ConcurrentHashMap

/** All that belongs to whoever is signed in on this phone, from then until they are not. It is
 * made anew each time and ends as a whole, so nothing of one person is left for the next. */
class Account(
    app: Application,
    /** Everything kept here belongs to the account, and goes with it. */
    folder: File,
    store: Store,
    server: Server,
    link: Link,
    tray: Tray,
    crashes: Crashes,
    pace: Pace,
    awake: (Long) -> Unit,
    /** Told of what should never happen. */
    odd: (Throwable) -> Unit,
) {
    /** How long is waited before something is tried again. Shorter in the tests. */
    class Pace(val pauses: List<Long>? = null, val follow: Long = 1_000)

    /** What was kept of the screen is found again by this number, also after the system has ended
     * the app. The usual one is another each time. */
    override fun hashCode() = 1

    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default + CoroutineExceptionHandler { _, error -> odd(error) })
    private val workers = if (pace.pauses == null) Workers(scope, link, awake = awake, odd = odd) else Workers(scope, link, pace.pauses, awake, odd)

    val pictures = Pictures(app, server)
    val chat: Chat = Chat(scope, server, link, workers, folder, SystemClock::elapsedRealtime, pictures::sent, { notices.answered(it) }, pace.follow)

    // One for each answer of the server: a page shows as many of them as it needs, and what is
    // wrong with one does not hold up the others.
    val sides = Page(workers) { Sides.read(server) }
    val known = Page(workers) { Known.read(server) }
    val plans = Page(workers) { Plans.read(server) }
    val reminders = Page(workers) { Reminder.read(server) }
    val overview = Page(workers) { Overview.read(server) }
    val findings = Page(workers) { Findings.read(server) }
    val interests = Page(workers) { Interests.read(server) }

    /** The month the user turned to. Null for the current one, whichever that is by then. */
    val month = MutableStateFlow<YearMonth?>(null)

    /** The only category to be seen of it. */
    val only = MutableStateFlow<String?>(null)
    val book = Page(workers) { Month.read(server, month.value ?: YearMonth.now()) }

    /** What can be in a side of the user's life, and what is where. */
    val things = listOf(sides, known, plans, reminders)
    val changes = Changes(scope, server) { (things + overview + book + findings + interests).forEach { it.again() } }

    /** The reminders that are just being ticked off. */
    private val ending = ConcurrentHashMap.newKeySet<String>()

    /** Touched twice, it is done once: until the list has been read again it still stands there. */
    fun tick(one: Reminder) {
        if (!ending.add(one.id)) return
        scope.launch {
            try {
                if (changes.told { Reminder.end(it, one.id, done = true, Reminder.Seen(told = one.toldAs)) }) reminders.state.first { it.fresh }
            } finally {
                ending.remove(one.id)
            }
        }
    }

    fun look(at: Looking) {
        only.value = at.only
        val other = at.month.takeIf { it != YearMonth.now() }
        if (other == month.value) return
        month.value = other
        book.empty()
    }

    /** The sorts of notices the server sends. A new one is only added here. */
    private val kinds = mapOf(
        Notices.CHAT to Kind(At.CHAT, reply = true),
        "day" to Kind(At.PEOPLE),
        "reminder" to Kind(
            At.REMINDERS,
            listOf(
                Button("done", "完成") { asked, ref, notice -> Reminder.end(asked, ref, done = true, Reminder.Seen(notice)) },
                Button("later", "一小时后再提醒") { asked, ref, notice -> Reminder.later(asked, ref, 60, Reminder.Seen(notice)) },
            ),
        ),
    )
    val notices: Notices = Notices(
        server, link, store, tray, kinds, folder, workers,
        watched = { chat.watched }, say = { text, notification -> chat.say(text, notification = notification) },
    )

    val payments = Payments(folder, server, workers) { one ->
        val reply = Tray.Press(Notices.REPLY, "说明是什么", mapOf(Notices.ABOUT to "刚才那笔${one.notice.name}是"), reply = "比如：午饭")
        tray.show(
            Tray.of(one.at.toEpochMilli()), "已记账：${one.notice.name}", one.notice.counterparty ?: "是什么钱？可以直接在这里说",
            At.BOOK, Tray.Channel.PAYMENTS, listOf(reply), at = one.at,
        )
    }

    init {
        workers.worker { crashes.send(server) }
        // Last: by now everybody it tells something is there.
        chat.open()
    }

    /** For what comes from outside, such as a button or a payment: it is part of the account
     * like everything else, so [close] waits for it. False when it came too late. */
    suspend fun take(what: suspend Account.() -> Unit): Boolean {
        var taken = false
        scope.launch {
            what()
            taken = true
        }.join()
        return taken
    }

    /** Suspends until nothing of it is going on any more. */
    suspend fun close() {
        scope.coroutineContext.job.cancelAndJoin()
        chat.close()
    }
}
