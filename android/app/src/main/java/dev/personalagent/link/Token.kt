package dev.personalagent.link

import dev.personalagent.core.Store

/** What the server knows this phone by. On the disk it is sealed by [Keys]. */
class Token(private val store: Store, private val keys: Keys) {
    @Volatile
    private var open: String? = null
    val value: String? get() = open

    /** One that cannot be read now may be readable later; that is not the same as none. */
    @Synchronized
    fun read() {
        val sealed = store.sealed ?: return
        if (open == null) open = runCatching { keys.open(sealed) }.getOrElse { throw Keys.Lost() }
    }

    @Synchronized
    fun set(given: String) {
        store.sealed = keys.seal(given)
        open = given
    }

    /** Gone, here and on the disk. With [only]: if it is still this one. */
    @Synchronized
    fun clear(only: String? = open): Boolean {
        if (only != open) return false
        open = null
        store.sealed = null
        return true
    }
}
