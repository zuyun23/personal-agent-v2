package dev.personalagent.chat

import dev.personalagent.core.Disk
import dev.personalagent.core.json
import dev.personalagent.core.list
import dev.personalagent.core.strings
import dev.personalagent.core.text
import dev.personalagent.link.Link
import dev.personalagent.link.Offline
import dev.personalagent.link.Refused
import dev.personalagent.link.Server
import dev.personalagent.link.SignedOut
import dev.personalagent.link.Strange
import dev.personalagent.link.TooOld
import dev.personalagent.link.Trouble
import dev.personalagent.link.Workers
import dev.personalagent.link.reading
import dev.personalagent.ui.Receipt
import dev.personalagent.ui.Said
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.firstOrNull
import kotlinx.coroutines.flow.getAndUpdate
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap

/** An answer being worked on: what happens now, the steps done, the text so far. */
data class Live(
    val label: String = "已收到",
    /** By this phone's clock since it was switched on. */
    val since: Long = 0,
    val steps: List<Step> = emptyList(),
    val text: String = "",
    val lost: Boolean = false,
)

/** What became of a question of this phone. [notification]: the one it was typed in. */
data class Answered(
    /** Null when the server did not take the question, and it now waits for the user. */
    val turn: String?,
    /** Null when there is no answer. */
    val text: String?,
    val notification: Int?,
)

/** The chat, once for the whole app: what was said, what waits to be sent, and the answers
 * being written. The page only draws it, and a reply typed in a notification goes the same way
 * as one typed on the page. */
class Chat(
    private val scope: CoroutineScope,
    private val server: Server,
    private val link: Link,
    private val workers: Workers,
    folder: File,
    private val clock: () -> Long,
    /** The pictures of a message that was just sent, to be drawn without fetching them. */
    private val sent: (Unsent, Message) -> Unit = { _, _ -> },
    /** Called once for each question of this phone. */
    private val answered: suspend (Answered) -> Unit = {},
    private val pause: Long = 1_000,
) {
    data class State(
        val messages: List<Message> = emptyList(),
        /** By turn. */
        val live: Map<String, Live> = emptyMap(),
        val more: Boolean = false,
        val loadingOlder: Boolean = false,
        /** Whether the server was asked at all since the app was started. */
        val loaded: Boolean = false,
        val problem: String? = null,
    )

    private val now = MutableStateFlow(State())
    val state: StateFlow<State> = now

    @OptIn(ExperimentalCoroutinesApi::class)
    private val writing = Dispatchers.IO.limitedParallelism(1)
    val outbox = Outbox(folder) { job -> scope.launch(writing) { job() } }

    /** Something to tell the user about what they just did. */
    val said = MutableStateFlow<Said?>(null)

    private val cache = Disk(File(folder, "chat.json"))

    /** Questions of this phone whose answer nobody has seen, and the notification to tell. */
    private val awaited = Disk(File(folder, "awaited.json"))

    private lateinit var looks: Workers.Worker
    private lateinit var sends: Workers.Worker
    private val following = ConcurrentHashMap<String, Job>()

    /** How often the server broke over a message, by its id. */
    private val broken = ConcurrentHashMap<String, Int>()

    /** Whether the chat is on screen. Only then it is read again at once. */
    private val visible = MutableStateFlow(false)
    val watched: Boolean get() = visible.value

    /** Reads what was kept, and only then begins. Reads files. */
    fun open() {
        outbox.load()
        outbox.draft()?.let { draft.value = it }
        outbox.tidy(draft.value.pictures)
        // Written by an older version it may not be readable; it is only a copy.
        runCatching { cache.read().map(Message::of) }.onSuccess { kept -> now.update { it.copy(messages = kept) } }
        looks = workers.worker {
            visible.first { it }
            read()
        }
        sends = workers.worker(::sendAll)
        workers.whenever(link.changed) { awaited.read().forEach { follow(it.getString("turn")) } }
    }

    /** After everything here has ended: what was written and not sent stays. */
    fun close() = outbox.close(draft.value)

    fun show(on: Boolean) {
        visible.value = on
    }

    // --- reading ---

    private suspend fun read() {
        val (rows, fresh, more) = try {
            val page = server.get("/messages")
            reading { page.list("messages").let { Triple(it, it.map(Message::of), page.getBoolean("more")) } }
        } catch (trouble: Trouble) {
            // The connection speaks for itself.
            now.update { it.copy(problem = if (trouble is Offline) null else trouble.words) }
            throw trouble
        }
        now.update { was ->
            val known = was.messages.map { it.id }.toSet()
            // So much was said meanwhile that some is missing in between: begin at the end again.
            val gap = more && fresh.none { it.id in known }
            was.copy(
                messages = merged(if (gap) emptyList() else was.messages, fresh),
                more = if (gap || !was.loaded) more else was.more,
                loaded = true,
                problem = null,
            )
        }
        runCatching { cache.write(rows) }
        fresh.forEach { message -> message.turn?.takeIf { !it.over }?.let { follow(it.id) } }
    }

    fun older() {
        val first = now.value.messages.firstOrNull()?.place ?: return
        if (now.value.loadingOlder || !now.value.more) return
        now.update { it.copy(loadingOlder = true) }
        scope.launch {
            val older = try {
                val page = server.get("/messages?before=${first.first}-${first.second}")
                reading { page.list("messages").map(Message::of) to page.getBoolean("more") }
            } catch (_: Trouble) {
                null  // The page asks again when it is touched.
            }
            now.update { was ->
                if (older == null) was.copy(loadingOlder = false)
                else was.copy(messages = merged(was.messages, older.first), more = older.second, loadingOlder = false)
            }
        }
    }

    /** What is over stays over: an answer read before it ended may come after its end. */
    private fun merged(old: List<Message>, new: List<Message>): List<Message> {
        val all = old.associateBy { it.id }.toMutableMap()
        for (message in new) {
            val was = all[message.id]
            all[message.id] = if (was?.turn?.status == "done" && message.turn?.over == false) was else message
        }
        return all.values.sortedBy { it.place }
    }

    private fun put(message: Message) = now.update { it.copy(messages = merged(it.messages, listOf(message))) }

    private fun setTurn(turn: Turn) = now.update { was ->
        was.copy(messages = was.messages.map { if (it.turn?.id == turn.id) it.copy(turn = turn) else it })
    }

    // --- saying ---

    /** On screen at once, then on the disk, and sent as soon as the server can be reached. */
    fun say(text: String, pictures: List<Chosen> = emptyList(), notification: Int? = null) {
        val words = text.trim()
        if (words.isEmpty() && pictures.isEmpty()) return
        val one = Unsent(UUID.randomUUID().toString(), words, pictures, notification = notification)
        outbox.change { it + one }
        sends.ask()
    }

    /** What is being written. It stays while the app shows something else, and is kept with
     * [keepDraft] for when the system ends the app. */
    val draft = MutableStateFlow(Draft())

    fun keepDraft() = outbox.keepDraft(draft.value)

    fun unpick(chosen: Chosen) {
        draft.update { it.copy(pictures = it.pictures - chosen) }
        keepDraft()
    }

    fun sendDraft() {
        val was = draft.getAndUpdate { it.with("", emptyList()) }
        say(was.text, was.pictures)
        keepDraft()
    }

    fun edit(id: String) {
        val one = outbox.waiting.value.firstOrNull { it.id == id } ?: return
        if (one.pictures.size + draft.value.pictures.size > MOST_PICTURES) {
            said.value = Said("一条消息最多 $MOST_PICTURES 张图片，先把正在写的发掉", problem = true)
            return
        }
        // First into the one file, then out of the other.
        draft.update { it.with(listOf(one.text, it.text).filter(String::isNotBlank).joinToString("\n"), one.pictures + it.pictures) }
        keepDraft()
        outbox.take(id)
    }

    /** Once more what the server had not taken. */
    fun again(id: String) {
        broken.remove(id)
        outbox.replace(id) { it.copy(problem = null) }
        sends.ask()
    }

    private suspend fun sendAll() {
        while (true) {
            val next = outbox.waiting.value.firstOrNull { it.problem == null } ?: return
            try {
                deliver(next)
            } catch (refused: Refused) {
                if (refused.passes) {
                    // One that the server breaks over must not hold up all the others for ever.
                    if (!refused.broken || broken.merge(next.id, 1, Int::plus)!! < MOST_TRIES) throw refused
                    // Unless it is not about this one: then nothing works, and it waits.
                    server.get("/messages")
                }
                setAside(next, refused.words)
            }
        }
    }

    /** It is not sent any more by itself. The user can change it, or send it once more. */
    private suspend fun setAside(one: Unsent, why: String) {
        outbox.replace(one.id) { it.copy(problem = why) }
        if (one.notification != null) answered(Answered(null, null, one.notification))
    }

    private suspend fun deliver(one: Unsent) {
        for (picture in one.pictures.filter { !it.uploaded }) {
            val bytes = runCatching { picture.file.readBytes() }.getOrNull()
                ?: return setAside(one, "图片已经不在手机上了")
            server.upload("/pictures?id=${picture.id}", bytes)
            outbox.replace(one.id) { was ->
                was.copy(pictures = was.pictures.map { if (it.id == picture.id) it.copy(uploaded = true) else it })
            }
        }
        val body = json("client_id" to one.id, "text" to one.text, "pictures" to JSONArray(one.pictures.map { it.id }))
        val answer = try {
            server.post("/messages", body)
        } catch (refused: Refused) {
            val missing = refused.body?.optJSONArray("missing")?.strings()
            if (missing == null || broken.merge(one.id, 1, Int::plus)!! >= MOST_TRIES) throw refused
            // Waited here so long that the server has let go of them: up again, under new names.
            outbox.replace(one.id) { was ->
                was.copy(
                    pictures = was.pictures.map {
                        if (it.id in missing) it.copy(id = UUID.randomUUID().toString(), uploaded = false) else it
                    },
                )
            }
            return
        }
        val message = try {
            reading { Message.of(answer) }
        } catch (_: Strange) {
            // The server has it. How it looks is seen with the next look.
            outbox.remove(one.id)
            return looks.ask()
        }
        // In this order: seen twice for a moment is better than not at all.
        message.turn?.let { turn ->
            awaited.change { it + json("turn" to turn.id, "notification" to one.notification) }
        }
        put(message)
        sent(one, message)
        outbox.remove(one.id)
        message.turn?.let { follow(it.id) }
    }

    fun retry(turn: Turn) {
        scope.launch {
            try {
                val again = server.post("/turns/${turn.id}/retry").let { reading { Message.turn(it) } }
                setTurn(again)
                awaited.change { all -> all.filter { it.getString("turn") != turn.id } + json("turn" to turn.id) }
                follow(turn.id)
            } catch (trouble: Trouble) {
                now.update { it.copy(problem = trouble.words) }
                looks.ask()
            }
        }
    }

    /** Returns what went wrong, if anything did. */
    suspend fun undo(receipt: Receipt): String? = try {
        val after = server.post("/changes/${receipt.id}/undo").let { reading { Receipt.of(it) } }
        now.update { was ->
            was.copy(
                messages = was.messages.map { message ->
                    if (message.receipts.none { it.id == after.id }) message
                    else message.copy(receipts = message.receipts.map { if (it.id == after.id) after else it })
                },
            )
        }
        null
    } catch (trouble: Trouble) {
        trouble.words
    }

    // --- the answers ---

    private fun follow(turn: String) {
        following.compute(turn) { _, job -> if (job?.isActive == true) job else scope.launch { listen(turn) } }
    }

    private suspend fun listen(turn: String) = coroutineScope {
        val waiting = now.value.live.isNotEmpty()
        val live = MutableStateFlow(Live(if (waiting) "等前面的先答完" else "已收到", clock()))
        // What came in the meantime is drawn once.
        val drawing = launch {
            live.collect { latest ->
                now.update { it.copy(live = it.live + (turn to latest)) }
                delay(DRAWN_EVERY)
            }
        }
        var last = 0
        var tries = 0
        try {
            while (true) {
                try {
                    // The model may be thinking for a long time; that is not a lost connection.
                    val back = {
                        tries = 0
                        live.update { it.copy(lost = false) }
                    }
                    val end = server.events("/turns/$turn/events?after=$last", SILENCE, back).firstOrNull { event ->
                        last = event.id?.toIntOrNull() ?: last
                        reading { live.update { next(it, event.type, JSONObject(event.data)) } }
                        event.type == "done" || event.type == "failed"
                    } ?: throw Offline()
                    drawing.cancelAndJoin()
                    val told = JSONObject(end.data)
                    if (end.type == "done") {
                        ended(turn, reading { Message.of(told.getJSONObject("message")) })
                    } else {
                        failed(reading { Turn(turn, "failed", told.text("error"), Message.until(told)) })
                    }
                    break
                } catch (trouble: Trouble) {
                    // Followed again when that is mended.
                    if (trouble is SignedOut || trouble is TooOld) break
                    // Not there any more, or nothing this version understands.
                    if (!trouble.passes) {
                        forget(turn)
                        looks.ask()
                        break
                    }
                    live.update { it.copy(lost = true) }
                    delay(pause shl tries.coerceAtMost(6))
                    tries++
                    link.awaitOn()
                }
            }
        } finally {
            drawing.cancel()
            now.update { it.copy(live = it.live - turn) }
        }
    }

    private fun next(live: Live, kind: String, data: JSONObject): Live = when (kind) {
        "status" -> live.copy(label = data.getString("label"), since = clock() - data.optLong("age"))
        "step" -> live.copy(steps = live.steps + Step.of(data))
        "text" -> live.copy(text = live.text + data.getString("add"))
        "text_is" -> live.copy(text = data.getString("text"))
        // A newer server may say more than this version knows.
        else -> live
    }

    private suspend fun ended(turn: String, message: Message) {
        // The answer takes the place of the text that was being written, in one step.
        now.update { was ->
            was.copy(
                messages = merged(was.messages, listOf(message)).map {
                    if (it.turn?.id == turn) it.copy(turn = Turn(turn, "done", null)) else it
                },
                live = was.live - turn,
            )
        }
        told(turn, message.text)
    }

    private suspend fun failed(turn: Turn) {
        setTurn(turn)
        told(turn.id, null)
    }

    private suspend fun told(turn: String, text: String?) {
        val one = awaited.read().firstOrNull { it.getString("turn") == turn } ?: return
        answered(Answered(turn, text, if (one.isNull("notification")) null else one.getInt("notification")))
        forget(turn)
    }

    private fun forget(turn: String) = awaited.change { all -> all.filter { it.getString("turn") != turn } }

    private companion object {
        const val DRAWN_EVERY = 100L
        const val MOST_TRIES = 4

        /** The server says something at least every 15 seconds. */
        const val SILENCE = 45L
    }
}
