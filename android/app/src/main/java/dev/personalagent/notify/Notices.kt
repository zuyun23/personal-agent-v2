package dev.personalagent.notify

import dev.personalagent.chat.Answered
import dev.personalagent.chat.Markdown
import dev.personalagent.core.Disk
import dev.personalagent.core.Store
import dev.personalagent.core.json
import dev.personalagent.core.list
import dev.personalagent.core.text
import dev.personalagent.link.Link
import dev.personalagent.link.Server
import dev.personalagent.link.Workers
import dev.personalagent.link.oneByOne
import dev.personalagent.link.reading
import dev.personalagent.tray.Tray
import dev.personalagent.ui.Receipt
import org.json.JSONObject
import java.io.File
import java.time.Duration
import java.time.Instant
import java.time.OffsetDateTime

/** A sort of notice, by the name the server gives it. */
class Kind(
    /** What opens when it is touched. */
    val page: String,
    /** What can be done with it right there. */
    val buttons: List<Button> = emptyList(),
    /** Whether it can be answered. */
    val reply: Boolean = false,
)

/** [ask] says it to the server. The answer may get lost and it is then asked again, so it has
 * to be safe to do twice; the number of the notice is there for that. */
class Button(val key: String, val label: String, val ask: suspend (Server, ref: String, notice: Long) -> JSONObject)

/** What the server tells unasked, as notifications of the phone; what is pressed on them; and
 * the answers to what was asked while the app was away. It does not know what the notices are
 * about: that is in [kinds]. */
class Notices(
    private val server: Server,
    private val link: Link,
    private val store: Store,
    private val tray: Tray,
    private val kinds: Map<String, Kind>,
    folder: File,
    workers: Workers,
    /** Whether the user is looking at the chat right now. */
    private val watched: () -> Boolean,
    /** Says something in the chat, typed in that notification. */
    private val say: (text: String, notification: Int) -> Unit,
) {
    /** Pressed and not yet known to the server. */
    private val pressed = Disk(File(folder, "pressed.json"))

    // Apart: a button the server breaks over must not hold up what it has to tell.
    private val telling = workers.worker(::read)
    private val pressing = workers.worker(::send)

    /** There may be something new, or it may be possible now to show it. */
    fun look() {
        telling.ask()
        pressing.ask()
    }

    /** Suspends until everything is told and sent. */
    suspend fun finished() {
        telling.finished()
        pressing.finished()
    }

    private suspend fun read() {
        // A phone paired just now does not want to hear of everything there ever was.
        if (store.lastNotice < 0) store.lastNotice = server.get("/notices").let { reading { it.getLong("last") } }
        val missed = mutableListOf<Kind>()
        // What cannot be shown is not marked as shown.
        while (tray.allowed) {
            val told = server.get("/notices?after=${store.lastNotice}").list("notices")
            if (told.isEmpty()) break
            for (notice in told) {
                val kind = kinds[notice.optString("kind")] ?: OTHER
                if (!show(notice, kind)) missed += kind
                store.lastNotice = notice.getLong("id")
            }
            if (missed.isNotEmpty()) tell(missed)
        }
    }

    /** After days without a connection: not one by one, but not without a word either. */
    private fun tell(missed: List<Kind>) {
        val page = missed.map { it.page }.distinct().singleOrNull() ?: OTHER.page
        tray.show(Tray.MISSED, "断开的时候错过了 ${missed.size} 条提醒和消息", "都是一天以前的，点开看看", page)
    }

    /** False when it is too old to be shown by itself. */
    private fun show(notice: JSONObject, kind: Kind): Boolean {
        val number = notice.getLong("id")
        val at = runCatching { OffsetDateTime.parse(notice.getString("at")).toInstant() }.getOrNull()
        if (at != null && Duration.between(at, Instant.now()) > TOO_OLD) return false
        // The user is reading it.
        if (kind.page == kinds[CHAT]?.page && watched()) return true
        val ref = notice.text("ref")
        val presses = if (ref == null) emptyList() else kind.buttons.map {
            Tray.Press(PRESS, it.label, mapOf(KIND to notice.getString("kind"), BUTTON to it.key, REF to ref, NOTICE to "$number"))
        }
        tray.show(
            Tray.of(number), notice.optString("title"), notice.optString("body"), kind.page,
            presses = presses + listOfNotNull(REPLY_PRESS.takeIf { kind.reply }), at = at,
        )
        return true
    }

    // --- buttons ---

    /** One of [Kind.buttons]. Kept in a file first: it must not get lost with the connection. */
    fun press(notification: Int, extras: (String) -> String?) {
        val one = json(
            "notification" to notification, KIND to (extras(KIND) ?: return), BUTTON to (extras(BUTTON) ?: return),
            REF to (extras(REF) ?: return), NOTICE to (extras(NOTICE)?.toLongOrNull() ?: return),
        )
        pressed.change { it + one }
        if (!link.on) tray.show(notification, "收到，连上服务器后处理", page = page(one), quiet = true)
        pressing.ask()
    }

    private fun page(one: JSONObject) = (kinds[one.optString(KIND)] ?: OTHER).page

    private suspend fun send() {
        oneByOne(pressed.read(), refused = { one, trouble -> over(one, trouble.words) }) { one ->
            // An older version may have had buttons this one has not.
            val button = kinds[one.optString(KIND)]?.buttons?.firstOrNull { it.key == one.optString(BUTTON) }
            val answer = button?.ask?.invoke(server, one.getString(REF), one.getLong(NOTICE))
            over(one, answer?.optJSONObject("receipt")?.let { reading { Receipt.of(it) }.text } ?: "好了")
        }
    }

    private fun over(one: JSONObject, words: String) {
        tray.show(one.getInt("notification"), words, page = page(one), quiet = true, goesAfter = 15_000)
        pressed.change { all -> all.filterNot { it.toString() == one.toString() } }
    }

    // --- the chat ---

    /** Said in the notification, and answered there. [about]: what it is said about. */
    fun reply(notification: Int, text: String, about: String?) {
        say(about.orEmpty() + text, notification)
        tray.show(notification, "我：$text", if (link.on) "正在回复…" else "连上服务器后发送", quiet = true)
    }

    fun answered(answer: Answered) {
        val id = answer.notification ?: Tray.ANSWER
        if (watched()) {
            if (answer.notification != null) tray.remove(id)
            return
        }
        // It did not get as far as an answer: where it was typed it has to be said.
        if (answer.turn == null) tray.show(id, "没有发出去", "点开看看，可以改了再发", quiet = false)
        else if (answer.text == null) tray.show(id, "没能回答", "点开看看，可以重试", quiet = false)
        else tray.show(id, "回复", Markdown.plain(answer.text), presses = listOf(REPLY_PRESS))
    }

    companion object {
        const val PRESS = "dev.personalagent.PRESS"
        const val REPLY = "dev.personalagent.REPLY"

        /** With [REPLY]: goes before what is typed. */
        const val ABOUT = "about"

        /** The kind that is the chat itself. */
        const val CHAT = "chat"
        private const val KIND = "kind"
        private const val BUTTON = "button"
        private const val REF = "ref"
        private const val NOTICE = "notice"
        private val OTHER = Kind(Tray.FIRST_PAGE)
        private val REPLY_PRESS = Tray.Press(REPLY, "回复", reply = "说点什么")
        private val TOO_OLD = Duration.ofDays(1)
    }
}
