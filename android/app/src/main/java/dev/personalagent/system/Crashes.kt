package dev.personalagent.system

import android.os.Build
import dev.personalagent.core.json
import dev.personalagent.link.Server
import dev.personalagent.link.oneByOne
import org.json.JSONObject
import java.io.File
import java.time.Instant
import java.util.UUID

/** Notes where in the code something went wrong that should not, to tell the user's own server
 * when it is next connected: what ended the app, and what it survived. */
class Crashes(filesDir: File) {
    private val folder = File(filesDir, "crashes")

    /** Also called while the process is dying: short, and never throws. */
    fun note(error: Throwable, version: String) {
        runCatching {
            folder.mkdirs()
            val id = UUID.randomUUID().toString()
            val report = json(
                "id" to id,
                "at" to Instant.now().toString(),
                "version" to version.take(40),
                "system" to "Android ${Build.VERSION.RELEASE}, ${Build.MANUFACTURER} ${Build.MODEL}".take(80),
                "trace" to trace(error),
            )
            File(folder, "$id.json").writeText(report.toString())
            waiting().dropLast(KEPT).forEach { it.delete() }
        }
    }

    /** Oldest first. */
    fun waiting(): List<File> = folder.listFiles { f -> f.name.endsWith(".json") }.orEmpty().sortedBy { it.lastModified() }

    suspend fun send(server: Server) {
        oneByOne(waiting(), refused = { file, _ -> file.delete() }) { file ->
            // Cut short by the dying process: nothing can be read from it.
            val report = runCatching { JSONObject(file.readText()) }.getOrNull()
            if (report != null) server.post("/phone/crashes", report)
            file.delete()
        }
    }

    fun clear() {
        folder.deleteRecursively()
    }

    companion object {
        private const val KEPT = 10
        private const val FRAMES = 40
        private const val LONGEST = 8000

        /** Class names and places in the code. A message may quote what the user was doing, so
         * it stays out, except of a missing class or method, which only names that. */
        fun trace(error: Throwable): String {
            val lines = mutableListOf<String>()
            generateSequence(error) { it.cause }.take(5).forEachIndexed { depth, at ->
                val said = if (at is LinkageError) ": ${at.message?.take(300)}" else ""
                lines += (if (depth == 0) "" else "Caused by: ") + at.javaClass.name + said
                lines += at.stackTrace.take(FRAMES).map { "  at $it" }
            }
            return lines.joinToString("\n").take(LONGEST)
        }
    }
}
