package dev.personalagent

import java.io.File
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread

/** Between the SSH server and the backend: a way that can be closed, and that can swallow an
 * answer after the question went through, as a phone in a lift does. */
class Road(private val to: Int) {
    private val door = ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))
    private val open = CopyOnWriteArrayList<Socket>()
    val port = door.localPort

    @Volatile
    var closed = false
        set(value) {
            field = value
            if (value) open.forEach { runCatching { it.close() } }
        }

    /** Requests whose first line holds this get no answer, as often as [swallow] says. */
    @Volatile
    var swallowed = ""

    @Volatile
    var swallow = 0

    /** Over these the server breaks: it says 500 and does nothing. */
    @Volatile
    var fails: (String) -> Boolean = { false }

    /** How often that happened. */
    @Volatile
    var failed = 0

    init {
        thread(isDaemon = true) {
            while (true) {
                val here = runCatching { door.accept() }.getOrNull() ?: break
                if (closed) here.close() else runCatching { join(here, Socket("127.0.0.1", to)) }
            }
        }
    }

    private fun join(here: Socket, there: Socket) {
        open += listOf(here, there)
        var dropping = false
        thread(isDaemon = true) {
            copy(here, there) { bytes ->
                val asks = String(bytes, Charsets.ISO_8859_1)
                if (swallow > 0 && swallowed.isNotEmpty() && swallowed in asks.lineSequence().first()) {
                    swallow--
                    dropping = true
                }
                val broken = fails(asks)
                if (broken) failed++
                if (broken) runCatching { here.getOutputStream().write("HTTP/1.1 500 Broken\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}".toByteArray()) }
                !broken
            }
        }
        thread(isDaemon = true) { copy(there, here) { !dropping } }
    }

    private fun copy(from: Socket, to: Socket, pass: (ByteArray) -> Boolean) {
        runCatching {
            val buffer = ByteArray(16 * 1024)
            while (true) {
                val n = from.getInputStream().read(buffer)
                if (n < 0 || !pass(buffer.copyOf(n))) break
                to.getOutputStream().write(buffer, 0, n)
            }
        }
        runCatching { from.close() }
        runCatching { to.close() }
        open -= listOf(from, to).toSet()
    }

    fun shut() {
        closed = true
        door.close()
    }
}

/** An SSH server of its own in the build container, which lets phones in with the script the
 * user runs. */
object SshServer {
    const val PORT = 2290
    private var process: Process? = null

    fun run(vararg command: String, more: Map<String, String> = emptyMap()): String {
        val process = ProcessBuilder(*command).redirectErrorStream(true).apply { environment().putAll(more) }.start()
        val out = process.inputStream.bufferedReader().readText()
        check(process.waitFor() == 0) { out }
        return out
    }

    /** Runs the line the app shows, as the user does. Returns what it printed. */
    fun allow(line: String, port: Int): String {
        start()
        val key = Regex("sudo scripts/allow-phone.sh '(.+)'").matchEntire(line)!!.groupValues[1]
        val said = run("bash", "/scripts/allow-phone.sh", key, more = mapOf("AGENT_PORT" to "$port"))
        // Each test has a port of its own; for the user it is always the same one.
        val keys = File("/var/lib/agentphone/.ssh/authorized_keys")
        keys.writeText(keys.readText().replace(Regex("127\\.0\\.0\\.1:\\d+"), "127.0.0.1:$port"))
        restart()
        return said
    }

    /** There, and the phone is not known to it yet. */
    fun up() {
        start()
        restart()
    }

    private fun start() {
        File("/run/sshd").mkdirs()
        run("ssh-keygen", "-A")
    }

    private fun restart() {
        process?.destroy()
        process?.waitFor()
        process = ProcessBuilder("/usr/sbin/sshd", "-D", "-e", "-p", "$PORT", "-o", "ListenAddress=127.0.0.1")
            .redirectErrorStream(true).redirectOutput(File("/tmp/sshd.log")).start()
        repeat(50) {
            if (runCatching { Socket("127.0.0.1", PORT).close() }.isSuccess) return
            Thread.sleep(50)
        }
        error("sshd did not start: " + File("/tmp/sshd.log").readText())
    }

    fun cut() = run("sh", "-c", "pkill -u agentphone; true")

    fun stop() {
        process?.destroy()
        process?.waitFor()
    }
}
