package dev.personalagent.core

import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/** A list of things in one file. The app may be ended at any moment, so the file is written
 * beside the old one and put in its place in one step: it is always whole. */
class Disk(private val file: File) {
    @Synchronized
    fun read(): List<JSONObject> = runCatching { JSONArray(file.readText()).objects() }.getOrDefault(emptyList())

    @Synchronized
    fun write(items: List<JSONObject>) {
        file.parentFile?.mkdirs()
        val fresh = File(file.path + ".new")
        fresh.outputStream().use {
            it.write(JSONArray(items).toString().toByteArray())
            it.fd.sync()
        }
        check(fresh.renameTo(file)) { "could not replace ${file.name}" }
    }

    @Synchronized
    fun change(how: (List<JSONObject>) -> List<JSONObject>) = write(how(read()))

    @Synchronized
    fun clear() {
        file.delete()
    }
}
