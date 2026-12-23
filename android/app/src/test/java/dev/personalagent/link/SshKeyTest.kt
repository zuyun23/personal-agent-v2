package dev.personalagent.link

import com.jcraft.jsch.JSch
import com.jcraft.jsch.KeyPair
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.security.KeyPairGenerator
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.util.Base64

class SshKeyTest {
    private val pair = KeyPairGenerator.getInstance("EC").apply {
        initialize(ECGenParameterSpec("secp256r1"))
    }.generateKeyPair()
    private val public = pair.public as ECPublicKey

    @Test
    fun publicKeyLineIsWhatOpenSshReads() {
        val line = SshWire.publicKeyLine(public, "phone")
        assertTrue(line.startsWith("ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABB"))
        // JSch parses it back as the same key.
        val parsed = KeyPair.load(JSch(), null, line.toByteArray())
        assertEquals(KeyPair.ECDSA, parsed.keyType)
        assertEquals(line.split(" ")[1], Base64.getEncoder().encodeToString(parsed.publicKeyBlob))
    }

    @Test
    fun signatureIsTypeThenRAndS() {
        val der = Signature.getInstance("SHA256withECDSA").run {
            initSign(pair.private)
            update("data".toByteArray())
            sign()
        }
        val ssh = SshWire.signature(der)
        val type = "ecdsa-sha2-nistp256".toByteArray()
        assertEquals(type.size, ssh.copyOfRange(0, 4).fold(0) { n, b -> (n shl 8) or (b.toInt() and 0xff) })
        assertTrue(ssh.copyOfRange(4, 4 + type.size).contentEquals(type))
    }

    @Test
    fun fingerprintIsOpenSshs() {
        val blob = ByteArrayOutputStream().apply { write("abc".toByteArray()) }.toByteArray()
        assertEquals("SHA256:ungWv48Bz+pBQUDeXa4iI7ADYaOWF3qctBD/YfIAFa0", SshWire.fingerprint(blob))
    }
}
