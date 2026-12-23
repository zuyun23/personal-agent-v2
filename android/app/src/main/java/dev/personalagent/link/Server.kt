package dev.personalagent.link

import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.channels.trySendBlocking
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.ConnectionPool
import okhttp3.Dispatcher
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** Asks the server. The one place that knows of ports, tokens and status codes; everything
 * that goes wrong comes out as a [Trouble]. [port] and [token] are asked anew each time. */
class Server(
    private val port: () -> Int?,
    private val token: () -> String?,
    private val version: String,
    /** The server does not know this token any more. */
    private val signedOut: (token: String) -> Unit = {},
) {
    private val client = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .writeTimeout(60, TimeUnit.SECONDS)
        .callTimeout(90, TimeUnit.SECONDS)
        // Streams stay open, each on a thread of its own.
        .dispatcher(Dispatcher().apply { maxRequestsPerHost = 32 })
        .build()

    /** For changes. OkHttp would quietly send one again when a kept connection turns out to be
     * closed, and it could be made twice. A connection of its own is never an old one. */
    private val changing = client.newBuilder()
        .retryOnConnectionFailure(false)
        .connectionPool(ConnectionPool(0, 1, TimeUnit.SECONDS))
        .build()

    private val streaming = client.newBuilder().callTimeout(0, TimeUnit.SECONDS).build()

    suspend fun get(path: String): JSONObject = ask(client, request(path), ::parsed)

    suspend fun send(method: String, path: String, body: JSONObject = JSONObject()): JSONObject =
        ask(changing, request(path).method(method, body.toString().toRequestBody(JSON)), ::parsed)

    suspend fun post(path: String, body: JSONObject = JSONObject()): JSONObject = send("POST", path, body)

    suspend fun upload(path: String, bytes: ByteArray): JSONObject =
        ask(changing, request(path).post(bytes.toRequestBody("image/jpeg".toMediaType())), ::parsed)

    suspend fun bytes(path: String): ByteArray = ask(client, request(path)) { it.body!!.bytes() }

    suspend fun download(path: String, into: File) = ask(streaming, request(path)) { response ->
        into.outputStream().use { out -> response.body!!.byteStream().copyTo(out) }
        Unit
    }

    /** What the server says, line by line, until it ends or breaks. [silence]: the longest
     * wait for anything at all, in seconds; [heard] is told of every sign of life. */
    fun events(path: String, silence: Long, heard: () -> Unit = {}): Flow<SseReader.Event> = callbackFlow {
        val patient = streaming.newBuilder().readTimeout(silence, TimeUnit.SECONDS).build()
        val call = patient.newCall(request(path).build())
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                close(e as? Trouble ?: Offline(e))
            }

            override fun onResponse(call: Call, response: Response) {
                val end = runCatching {
                    response.use {
                        refusal(it)?.let { trouble -> throw trouble }
                        heard()
                        val reader = SseReader()
                        val source = it.body!!.source()
                        while (true) {
                            val line = source.readUtf8Line() ?: break
                            heard()
                            reader.line(line)?.let(::trySendBlocking)
                        }
                    }
                }.exceptionOrNull()
                close(if (end == null) null else end as? Trouble ?: Offline(end))
            }
        })
        awaitClose { call.cancel() }
    }

    private fun request(path: String): Request.Builder {
        val at = port() ?: throw Offline()
        return Request.Builder().url("http://127.0.0.1:$at/api$path").header("X-Phone-Version", version)
            .apply { token()?.let { header("Authorization", BEARER + it) } }
    }

    private suspend fun <T> ask(by: OkHttpClient, request: Request.Builder, read: (Response) -> T): T =
        suspendCancellableCoroutine { waiting ->
            val call = by.newCall(request.build())
            waiting.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) = waiting.resumeWithException(Offline(e))

                override fun onResponse(call: Call, response: Response) {
                    val came = runCatching {
                        response.use {
                            refusal(it)?.let { trouble -> throw trouble }
                            read(it)
                        }
                    }
                    came.fold(waiting::resume) { waiting.resumeWithException(it as? Trouble ?: Offline(it)) }
                }
            })
        }

    /** An empty answer, and `null` for "there is none", are an empty object. */
    private fun parsed(response: Response): JSONObject {
        val text = response.body!!.string().trim()
        return if (text.isEmpty() || text == "null") JSONObject() else reading { JSONObject(text) }
    }

    private fun refusal(response: Response): Trouble? = when {
        response.isSuccessful -> null
        response.code == 401 -> {
            response.request.header("Authorization")?.let { signedOut(it.removePrefix(BEARER)) }
            SignedOut()
        }
        response.code == 426 -> TooOld()
        else -> {
            val body = runCatching { JSONObject(response.body!!.string()) }.getOrNull()
            // A list of details is for programmers, and there is nothing the user could do.
            val words = body?.opt("detail").takeIf { it !is JSONArray } as? String
            Refused(response.code, words ?: "服务器没有接受（${response.code}）", body)
        }
    }

    private companion object {
        val JSON = "application/json".toMediaType()
        const val BEARER = "Bearer "
    }
}
