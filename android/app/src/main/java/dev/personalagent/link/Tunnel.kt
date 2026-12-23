package dev.personalagent.link

import com.jcraft.jsch.HostKey
import com.jcraft.jsch.Identity
import com.jcraft.jsch.JSch
import com.jcraft.jsch.JSchException
import com.jcraft.jsch.Session
import java.io.Closeable
import java.io.File
import java.util.Base64

/** Where the server can be reached for now: a port on this phone. */
interface Way : Closeable {
    val port: Int
    val alive: Boolean
}

/** The way through SSH. Only the server key the user has compared is accepted; it is kept in
 * [knownHosts] in OpenSSH's format. The port on the phone is open to the other apps on it too,
 * so the server must not answer anything of worth without a token. */
class Tunnel(private val knownHosts: File, private val user: String = USER, private val serverPort: Int = SERVER_PORT) {
    data class Probe(val host: String, val port: Int, val type: String, val key: String) {
        val entry get() = if (port == 22) host else "[$host]:$port"
        val fingerprint: String get() = SshWire.fingerprint(Base64.getDecoder().decode(key))
    }

    /** The server's key, for the user to compare with what the server itself printed. Nothing
     * is trusted here, and nobody signs in. */
    fun probe(host: String, port: Int): Probe {
        val session = JSch().getSession(user, host, port)
        session.setConfig("StrictHostKeyChecking", "no")
        session.setConfig("PreferredAuthentications", "none")
        try {
            session.connect(CONNECT_MS)
        } catch (_: JSchException) {
            // As expected: no way to sign in was offered. The keys were exchanged before that.
        } finally {
            session.disconnect()
        }
        val key: HostKey = session.hostKey ?: throw Offline()
        return Probe(host, port, key.type, key.key)
    }

    /** The key of the server that is trusted. */
    fun trusted(): String = runCatching { knownHosts.readText().trim().substringAfterLast(' ') }.getOrDefault("")

    fun trust(probe: Probe) = knownHosts.writeText("${probe.entry} ${probe.type} ${probe.key}\n")

    /** Blocks until connected. The port on the phone is any free one. */
    fun open(host: String, port: Int, identity: Identity): Way {
        val jsch = JSch()
        jsch.setKnownHosts(knownHosts.path)
        jsch.addIdentity(identity, null)
        val session = jsch.getSession(user, host, port)
        session.setConfig("StrictHostKeyChecking", "yes")
        session.setConfig("PreferredAuthentications", "publickey")
        // The updates come more often than this, so it only speaks when they do not.
        session.setServerAliveInterval(ALIVE_MS)
        session.setServerAliveCountMax(2)
        session.connect(CONNECT_MS)
        try {
            return Forwarded(session, session.setPortForwardingL("127.0.0.1", 0, "127.0.0.1", serverPort))
        } catch (e: JSchException) {
            session.disconnect()
            throw e
        }
    }

    private class Forwarded(private val session: Session, override val port: Int) : Way {
        override val alive get() = session.isConnected
        override fun close() = session.disconnect()
    }

    companion object {
        /** Made on the server by scripts/allow-phone.sh; it may reach this one port. */
        const val USER = "agentphone"
        const val SERVER_PORT = 8100
        private const val CONNECT_MS = 20_000
        private const val ALIVE_MS = 150_000
    }
}
