package dev.personalagent.system

import android.content.Context
import android.os.PowerManager
import android.os.SystemClock

/** Keeps the phone from falling asleep in the middle of something: what comes in wakes it for
 * a moment only. Never for longer than asked, whatever goes wrong. */
class Awake(context: Context) {
    private val power = context.getSystemService(PowerManager::class.java)
    private val lock = made()
    private var until = 0L

    @Synchronized
    fun keep(millis: Long) {
        val end = SystemClock.elapsedRealtime() + millis
        if (end <= until) return
        until = end
        lock.acquire(millis)
    }

    /** For something with an end: what comes back is to be called then. */
    fun during(most: Long): () -> Unit {
        val own = made()
        own.acquire(most)
        return { if (own.isHeld) runCatching { own.release() } }
    }

    private fun made() = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "personalagent:work").apply { setReferenceCounted(false) }
}
