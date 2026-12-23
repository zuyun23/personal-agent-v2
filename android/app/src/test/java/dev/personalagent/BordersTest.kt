package dev.personalagent

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** Which part of the app may use which: read from the imports, so that a shortcut taken in a
 * hurry does not stay. No two parts use each other, directly or round a corner. */
class BordersTest {
    private val may = mapOf(
        "core" to emptySet(),
        "ui" to setOf("core"),
        "link" to setOf("core"),
        "tray" to emptySet(),
        "chat" to setOf("core", "link", "ui"),
        "pages" to setOf("core", "link", "ui"),
        "payments" to setOf("core", "link", "ui"),
        "system" to setOf("core", "link"),
        "setup" to setOf("core", "link", "ui"),
        "notify" to setOf("core", "link", "ui", "chat", "tray"),
    )
    private val root = File("src/main/java/dev/personalagent")

    private fun uses(file: File) = Regex("""(?m)^import dev\.personalagent\.([a-z]+)\.""").findAll(file.readText()).map { it.groupValues[1] }.toSet()

    @Test
    fun partsUseOnlyWhatIsBelowThem() {
        val parts = root.listFiles()!!.filter { it.isDirectory }
        assertEquals(may.keys, parts.map { it.name }.toSet())
        for (part in parts) for (file in part.walk().filter { it.extension == "kt" }) {
            val wrong = uses(file) - part.name - may.getValue(part.name)
            assertTrue("${file.name} in ${part.name} uses $wrong", wrong.isEmpty())
            // Names written out in full would slip past the imports.
            val full = Regex("""(?m)^(?!import|package).*?dev\.personalagent\.([a-z]+)\.[A-Za-z]+[.(<]""").find(file.readText())
            assertTrue("${file.name}: ${full?.value}", full == null || full.groupValues[1] in may.getValue(part.name) + part.name)
        }
    }

    @Test
    fun thePagesDoNotKnowEachOther() {
        for (page in File(root, "pages").listFiles()!!.filter { it.isDirectory }) for (file in page.listFiles()!!) {
            val others = Regex("""import dev\.personalagent\.pages\.([a-z]+)\.""").findAll(file.readText()).map { it.groupValues[1] }.toSet() - page.name
            assertTrue("${file.name} uses $others", others.isEmpty())
        }
    }

    @Test
    fun nothingGoesRound() {
        fun below(part: String, seen: Set<String> = emptySet()): Set<String> {
            check(part !in seen) { "$seen comes back to $part" }
            return may.getValue(part).flatMap { below(it, seen + part) + it }.toSet()
        }
        may.keys.forEach { below(it) }
    }
}
