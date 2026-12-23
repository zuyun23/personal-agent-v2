package dev.personalagent.link

import com.jcraft.jsch.Identity
import java.io.ByteArrayOutputStream
import java.math.BigInteger
import java.security.MessageDigest
import java.security.interfaces.ECPublicKey
import java.util.Base64

/** The phone's SSH key in OpenSSH's wire format: an ECDSA P-256 key whose private half stays
 * in the Android Keystore; signing goes through [sign], which returns a DER signature. */
const val KEY_TYPE = "ecdsa-sha2-nistp256"
private const val CURVE = "nistp256"

object SshWire {
    fun blob(vararg parts: ByteArray): ByteArray {
        val out = ByteArrayOutputStream()
        for (part in parts) {
            out.write(int(part.size))
            out.write(part)
        }
        return out.toByteArray()
    }

    private fun int(value: Int) = byteArrayOf(
        (value ushr 24).toByte(), (value ushr 16).toByte(), (value ushr 8).toByte(), value.toByte()
    )

    /** An unsigned big-endian integer as an SSH mpint (a leading zero when the top bit is set). */
    fun mpint(magnitude: ByteArray): ByteArray = BigInteger(1, magnitude).toByteArray()

    fun publicKeyBlob(key: ECPublicKey): ByteArray {
        val point = byteArrayOf(4) + fixed(key.w.affineX) + fixed(key.w.affineY)
        return blob(KEY_TYPE.toByteArray(), CURVE.toByteArray(), point)
    }

    private fun fixed(value: BigInteger): ByteArray {
        val bytes = value.toByteArray().dropWhile { it == 0.toByte() }.toByteArray()
        return ByteArray(32 - bytes.size) + bytes
    }

    fun publicKeyLine(key: ECPublicKey, comment: String): String =
        "$KEY_TYPE ${Base64.getEncoder().encodeToString(publicKeyBlob(key))} $comment"

    fun fingerprint(blob: ByteArray): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(blob)
        return "SHA256:" + Base64.getEncoder().withoutPadding().encodeToString(digest)
    }

    /** DER SEQUENCE { INTEGER r, INTEGER s } as SSH's string(type) + string(mpint r + mpint s). */
    fun signature(der: ByteArray): ByteArray {
        var at = 0
        fun length(): Int {
            val first = der[at++].toInt() and 0xff
            if (first < 0x80) return first
            var n = 0
            repeat(first and 0x7f) { n = (n shl 8) or (der[at++].toInt() and 0xff) }
            return n
        }
        fun integer(): ByteArray {
            require(der[at++] == 0x02.toByte()) { "not a DER integer" }
            val n = length()
            return der.copyOfRange(at, at + n).also { at += n }
        }
        require(der[at++] == 0x30.toByte()) { "not a DER sequence" }
        length()
        val r = integer()
        val s = integer()
        val inner = ByteArrayOutputStream()
        for (part in listOf(mpint(r), mpint(s))) inner.write(blob(part))
        return blob(KEY_TYPE.toByteArray(), inner.toByteArray())
    }
}

class EcdsaIdentity(
    private val publicKey: ECPublicKey,
    private val sign: (ByteArray) -> ByteArray,
) : Identity {
    override fun setPassphrase(passphrase: ByteArray?) = true
    override fun getPublicKeyBlob(): ByteArray = SshWire.publicKeyBlob(publicKey)
    override fun getSignature(data: ByteArray): ByteArray = SshWire.signature(sign(data))
    override fun getSignature(data: ByteArray, alg: String): ByteArray = getSignature(data)
    @Deprecated("JSch keeps it for old callers")
    override fun decrypt() = true
    override fun getAlgName() = KEY_TYPE
    override fun getName() = "phone"
    override fun isEncrypted() = false
    override fun clear() {}
}
