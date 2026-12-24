package dev.personalagent.core

import android.content.SharedPreferences
import java.io.File

/** The few single things the app remembers. Lists are kept in files, each by whoever needs it. */
class Store(
    /** Of the phone. */
    private val prefs: SharedPreferences,
    /** Of the account: all of it goes when that does. */
    private val mine: SharedPreferences,
    val folder: File,
) {
    /** The server's key, once the user has compared it. */
    val knownHosts = File(folder, "known_hosts")

    var host: String
        get() = prefs.getString("host", "").orEmpty()
        set(value) = prefs.edit().putString("host", value).apply()

    var port: Int
        get() = prefs.getInt("port", 22)
        set(value) = prefs.edit().putInt("port", value).apply()

    /** The device token as [dev.personalagent.link.Keys] sealed it. Written at once: a pairing
     * code works only one time. */
    var sealed: String?
        get() = mine.getString("token", null)
        set(value) {
            mine.edit().putString("token", value).commit()
        }

    /** Whom this phone belongs to. */
    var name: String
        get() = mine.getString("name", "").orEmpty()
        set(value) = mine.edit().putString("name", value).apply()

    /** The same, and on which server: what is kept on the phone is theirs. */
    var owner: String
        get() = mine.getString("owner", "").orEmpty()
        set(value) = mine.edit().putString("owner", value).apply()

    /** The last notice that was shown; -1 before the first look. */
    var lastNotice: Long
        get() = mine.getLong("last_notice", -1)
        set(value) = mine.edit().putLong("last_notice", value).apply()

    /** Whether payments are taken from notifications. Off until the user turns it on. */
    var payments: Boolean
        get() = mine.getBoolean("payments_on", false)
        set(value) = mine.edit().putBoolean("payments_on", value).apply()

    /** The newest version the user was told of, to say it once. */
    var toldVersion: Int
        get() = prefs.getInt("told_version", 0)
        set(value) = prefs.edit().putInt("told_version", value).apply()

    val knowsServer: Boolean get() = host.isNotEmpty() && knownHosts.exists()
    val paired: Boolean get() = knowsServer && sealed != null

    /** Under the same name an earlier app may have left things that mean nothing to this one.
     * The server and its key stay: they were compared once and are still right. True when this
     * is the first start. */
    fun settle(): Boolean {
        if (prefs.getInt("settled", 0) >= 1) return false
        val keep = host to port
        folder.listFiles().orEmpty().filter { it != knownHosts }.forEach { it.deleteRecursively() }
        // Pages of the web it showed, with who was signed in there.
        File(folder.parentFile, "app_webview").deleteRecursively()
        forget()
        prefs.edit().clear().putString("host", keep.first).putInt("port", keep.second).putInt("settled", 1).commit()
        return true
    }

    /** What belongs to the account goes with it; the server stays. */
    fun forget() {
        mine.edit().clear().commit()
    }
}
