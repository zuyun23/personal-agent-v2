package dev.personalagent.link

import org.json.JSONException
import org.json.JSONObject
import java.io.IOException
import kotlin.coroutines.cancellation.CancellationException

/** Why something asked of the server did not work, in words for the user. */
sealed class Trouble(val words: String, cause: Throwable? = null) : IOException(words, cause) {
    /** Whether the very same request may work later without anybody doing anything. */
    open val passes: Boolean get() = false
}

/** No answer. With a [cause] the request may have arrived, and only the answer got lost. */
class Offline(cause: Throwable? = null) : Trouble("连不上服务器", cause) {
    override val passes get() = true
    val sent: Boolean get() = cause != null
}

/** The server's answer to a request it did not carry out. */
class Refused(val status: Int, words: String, val body: JSONObject? = null) : Trouble(words) {
    override val passes get() = broken || status == 408 || status == 429

    /** The fault is the server's, and it may be with this one request only. */
    val broken get() = status >= 500
}

/** The server does not know this phone any more. */
class SignedOut : Trouble("这台手机的配对已经失效，要重新配对")

/** The server no longer speaks with a version this old. */
class TooOld : Trouble("这个版本太旧了，先更新才能继续用")

/** An answer this version cannot read. A newer one may. */
class Strange(cause: Throwable) : Trouble("服务器的回答这个版本看不懂，更新后再试", cause)

/** Reads an answer: whatever in it is not as expected is a [Trouble] like any other. */
inline fun <T> reading(read: () -> T): T = try {
    read()
} catch (e: CancellationException) {
    throw e
} catch (e: JSONException) {
    throw Strange(e)
} catch (e: RuntimeException) {
    throw Strange(e)
}
