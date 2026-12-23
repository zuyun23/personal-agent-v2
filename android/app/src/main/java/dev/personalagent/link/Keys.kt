package dev.personalagent.link

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.io.IOException
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** The phone's keys. They are made in the Android Keystore, used there, and never leave it. */
class Keys(name: String) {
    private val ssh = "$name-ssh"
    private val secrets = "$name-secrets"

    private fun store() = KeyStore.getInstance(STORE).apply { load(null) }

    fun exists(): Boolean = store().containsAlias(ssh)

    /** Only when the phone is set up. Anywhere else a missing key is a failure and must not be
     * replaced quietly: the server would not know the new one. */
    fun make() {
        if (exists()) return
        val generator = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, STORE)
        generator.initialize(
            KeyGenParameterSpec.Builder(ssh, KeyProperties.PURPOSE_SIGN)
                .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .build(),
        )
        generator.generateKeyPair()
    }

    private fun entry() = store().getEntry(ssh, null) as? KeyStore.PrivateKeyEntry ?: throw Lost()

    fun public(): ECPublicKey = entry().certificate.publicKey as ECPublicKey

    fun identity(): EcdsaIdentity {
        val entry = entry()
        return EcdsaIdentity(entry.certificate.publicKey as ECPublicKey) { data ->
            Signature.getInstance("SHA256withECDSA").run {
                initSign(entry.privateKey)
                update(data)
                sign()
            }
        }
    }

    private fun secret(): SecretKey {
        val store = store()
        if (!store.containsAlias(secrets)) {
            val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, STORE)
            generator.init(
                KeyGenParameterSpec.Builder(secrets, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .build(),
            )
            generator.generateKey()
        }
        return (store.getEntry(secrets, null) as KeyStore.SecretKeyEntry).secretKey
    }

    fun seal(plain: String): String {
        val cipher = Cipher.getInstance(AES)
        cipher.init(Cipher.ENCRYPT_MODE, secret())
        return Base64.encodeToString(cipher.iv + cipher.doFinal(plain.toByteArray()), Base64.NO_WRAP)
    }

    fun open(sealed: String): String {
        val bytes = Base64.decode(sealed, Base64.NO_WRAP)
        val cipher = Cipher.getInstance(AES)
        cipher.init(Cipher.DECRYPT_MODE, secret(), GCMParameterSpec(128, bytes, 0, 12))
        return String(cipher.doFinal(bytes, 12, bytes.size - 12))
    }

    class Lost : IOException("读不到这台手机的钥匙")

    private companion object {
        const val STORE = "AndroidKeyStore"
        const val AES = "AES/GCM/NoPadding"
    }
}
