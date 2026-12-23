package dev.personalagent

import android.security.keystore.KeyGenParameterSpec
import java.io.InputStream
import java.io.OutputStream
import java.security.Key
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.KeyPairGeneratorSpi
import java.security.KeyStore
import java.security.KeyStoreSpi
import java.security.Provider
import java.security.PublicKey
import java.security.SecureRandom
import java.security.Security
import java.security.cert.Certificate
import java.security.spec.AlgorithmParameterSpec
import java.util.Collections
import java.util.Date
import java.util.concurrent.ConcurrentHashMap
import javax.crypto.KeyGenerator
import javax.crypto.KeyGeneratorSpi
import javax.crypto.SecretKey

/** Android's keystore, which the simulated environment does not have. Keys lie open in memory. */
object FakeKeystore : Provider("AndroidKeyStore", 1.0, "for tests") {
    val kept = ConcurrentHashMap<String, KeyStore.Entry>()

    fun install() {
        if (Security.getProvider(name) == null) Security.addProvider(this)
    }

    init {
        serve("KeyStore", "AndroidKeyStore") { Store() }
        serve("KeyPairGenerator", "EC") { Pairs() }
        serve("KeyGenerator", "AES") { Secrets() }
    }

    private fun serve(type: String, algorithm: String, make: () -> Any) = putService(
        object : Service(this, type, algorithm, "made here", null, null) {
            override fun newInstance(parameter: Any?): Any = make()
        },
    )

    private class Store : KeyStoreSpi() {
        override fun engineLoad(stream: InputStream?, password: CharArray?) = Unit
        override fun engineLoad(param: KeyStore.LoadStoreParameter?) = Unit
        override fun engineContainsAlias(alias: String) = kept.containsKey(alias)
        override fun engineGetEntry(alias: String, protParam: KeyStore.ProtectionParameter?) = kept[alias]
        override fun engineGetKey(alias: String, password: CharArray?): Key? = null
        override fun engineGetCertificateChain(alias: String): Array<Certificate>? = null
        override fun engineGetCertificate(alias: String): Certificate? = null
        override fun engineGetCreationDate(alias: String) = Date()
        override fun engineSetKeyEntry(alias: String, key: Key?, password: CharArray?, chain: Array<out Certificate>?) = Unit
        override fun engineSetKeyEntry(alias: String, key: ByteArray?, chain: Array<out Certificate>?) = Unit
        override fun engineSetCertificateEntry(alias: String, cert: Certificate?) = Unit
        override fun engineDeleteEntry(alias: String) { kept.remove(alias) }
        override fun engineAliases() = Collections.enumeration(kept.keys)
        override fun engineSize() = kept.size
        override fun engineIsKeyEntry(alias: String) = kept.containsKey(alias)
        override fun engineIsCertificateEntry(alias: String) = false
        override fun engineGetCertificateAlias(cert: Certificate?): String? = null
        override fun engineStore(stream: OutputStream?, password: CharArray?) = Unit
    }

    private class Named(private val key: PublicKey) : Certificate("X.509") {
        override fun getPublicKey() = key
        override fun getEncoded() = ByteArray(0)
        override fun verify(key: PublicKey?) = Unit
        override fun verify(key: PublicKey?, provider: String?) = Unit
        override fun toString() = "test"
    }

    private class Pairs : KeyPairGeneratorSpi() {
        private lateinit var wanted: KeyGenParameterSpec
        override fun initialize(size: Int, random: SecureRandom?) = Unit
        override fun initialize(params: AlgorithmParameterSpec, random: SecureRandom?) {
            wanted = params as KeyGenParameterSpec
        }

        override fun generateKeyPair(): KeyPair {
            val pair = KeyPairGenerator.getInstance("EC", "SunEC").apply { initialize(wanted.algorithmParameterSpec) }.generateKeyPair()
            kept[wanted.keystoreAlias] = KeyStore.PrivateKeyEntry(pair.private, arrayOf(Named(pair.public)))
            return pair
        }
    }

    private class Secrets : KeyGeneratorSpi() {
        private lateinit var wanted: KeyGenParameterSpec
        override fun engineInit(random: SecureRandom?) = Unit
        override fun engineInit(size: Int, random: SecureRandom?) = Unit
        override fun engineInit(params: AlgorithmParameterSpec, random: SecureRandom?) {
            wanted = params as KeyGenParameterSpec
        }

        override fun engineGenerateKey(): SecretKey {
            val key = KeyGenerator.getInstance("AES", "SunJCE").apply { init(256) }.generateKey()
            kept[wanted.keystoreAlias] = KeyStore.SecretKeyEntry(key)
            return key
        }
    }
}
