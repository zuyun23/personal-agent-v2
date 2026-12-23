package dev.personalagent.chat

import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle

/** The Markdown the assistant writes, cut into blocks that are drawn one below the other. What
 * is not recognised stays as it was written. Nothing in it is ever run or loaded: links open
 * only when tapped, and pictures are shown as links. */
object Markdown {
    sealed interface Block {
        /** [level] of a heading, or 0. */
        data class Words(val text: AnnotatedString, val level: Int = 0) : Block

        /** One line of a list, [depth] steps in. */
        data class Item(val marker: String, val text: AnnotatedString, val depth: Int) : Block
        data class Quote(val text: AnnotatedString) : Block
        data class Code(val text: String) : Block

        /** Every row has as many cells as the header. */
        data class Table(val header: List<AnnotatedString>, val rows: List<List<AnnotatedString>>) : Block
        data object Line : Block
    }

    private val INLINE = Regex(
        """\*\*(.+?)\*\*|`([^`]+)`|!?\[([^\]]*)]\(([^)\s]+)(?:\s+"[^"]*")?\)|(?<![\w/])(https?://[^\s<>）)】，。；、]+)|(?<![*\w])\*([^*\s][^*]*)\*(?![*\w])""",
    )
    private val HEADING = Regex("""^#{1,6}\s+(.*?)\s*#*$""")
    private val ITEM = Regex("""^(\s*)([-*+•]|\d{1,3}[.)、])\s+(.*)$""")
    private val LINE = Regex("""^\s*([-*_])(\s*\1){2,}\s*$""")
    private val PIPE = Regex("""(?<!\\)\|""")
    private val UNDER = Regex("""^:?-+:?$""")
    private const val FENCE = "```"

    fun blocks(text: String): List<Block> {
        val lines = text.replace("\r\n", "\n").trimEnd().split('\n')
        val blocks = mutableListOf<Block>()
        val words = mutableListOf<String>()
        fun flush() {
            if (words.isNotEmpty()) blocks += Block.Words(styled(words.joinToString("\n")))
            words.clear()
        }
        var at = 0
        while (at < lines.size) {
            val line = lines[at]
            val header = cells(line)
            val under = lines.getOrNull(at + 1)?.let(::cells)
            when {
                line.trimStart().startsWith(FENCE) -> {
                    flush()
                    val code = lines.drop(at + 1).takeWhile { !it.trimStart().startsWith(FENCE) }
                    blocks += Block.Code(code.joinToString("\n"))
                    at += code.size + 1
                }
                header != null && under != null && under.size == header.size && under.all(UNDER::matches) -> {
                    flush()
                    val rows = lines.drop(at + 2).map(::cells).takeWhile { it != null }.map { row ->
                        List(header.size) { styled(row!!.getOrElse(it) { "" }) }
                    }
                    blocks += Block.Table(header.map(::styled), rows)
                    at += rows.size + 1
                }
                line.isBlank() -> flush()
                LINE.matches(line) -> flush().also { blocks += Block.Line }
                HEADING.matches(line.trim()) -> {
                    flush()
                    val level = line.trim().takeWhile { it == '#' }.length
                    blocks += Block.Words(styled(HEADING.matchEntire(line.trim())!!.groupValues[1]), level)
                }
                line.trimStart().startsWith(">") -> {
                    flush()
                    val quoted = lines.drop(at).takeWhile { it.trimStart().startsWith(">") }
                    blocks += Block.Quote(styled(quoted.joinToString("\n") { it.trimStart().removePrefix(">").trim() }.trim()))
                    at += quoted.size - 1
                }
                ITEM.matches(line) -> {
                    flush()
                    val (space, marker, what) = ITEM.matchEntire(line)!!.destructured
                    val sign = if (marker[0].isDigit()) marker.dropLast(1) + "." else "•"
                    blocks += Block.Item(sign, styled(what), (space.replace("\t", "  ").length / 2).coerceAtMost(3))
                }
                // The rest of a list's line, set in under it.
                line.startsWith("  ") && words.isEmpty() && blocks.lastOrNull() is Block.Item -> {
                    val item = blocks.removeAt(blocks.lastIndex) as Block.Item
                    blocks += item.copy(text = AnnotatedString("\n").let { item.text + it + styled(line.trim()) })
                }
                else -> words += line
            }
            at++
        }
        flush()
        return blocks
    }

    /** For a notification, which can show nothing but text. */
    fun plain(text: String): String {
        val out = StringBuilder()
        var last: Block? = null
        for (block in blocks(text)) {
            val piece = when (block) {
                is Block.Words -> block.text.text
                is Block.Item -> "  ".repeat(block.depth) + block.marker + " " + block.text.text
                is Block.Quote -> block.text.text
                is Block.Code -> block.text
                is Block.Table -> block.rows.joinToString("\n") { row ->
                    "• " + row.map { it.text }.filter { it.isNotBlank() }.joinToString("，")
                }
                Block.Line -> continue
            }
            if (last != null) out.append(if (last is Block.Item && block is Block.Item) "\n" else "\n\n")
            out.append(piece)
            last = block
        }
        return out.toString()
    }

    private fun cells(line: String): List<String>? {
        val row = line.trim()
        if (!PIPE.containsMatchIn(row)) return null
        val parts = row.split(PIPE).toMutableList()
        if (parts.first().isBlank()) parts.removeAt(0)
        if (parts.size > 1 && parts.last().isBlank()) parts.removeAt(parts.lastIndex)
        return parts.map { it.trim().replace("\\|", "|") }
    }

    fun styled(text: String): AnnotatedString = buildAnnotatedString { spans(text) }

    private fun AnnotatedString.Builder.spans(text: String) {
        var at = 0
        for (match in INLINE.findAll(text)) {
            append(text.substring(at, match.range.first))
            val (bold, code, label, url, bare, slanted) = match.destructured
            when {
                bold.isNotEmpty() -> withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { spans(bold) }
                code.isNotEmpty() -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace)) { append(code) }
                bare.isNotEmpty() -> web(bare, bare)
                slanted.isNotEmpty() -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { spans(slanted) }
                url.startsWith("https://") || url.startsWith("http://") -> web(url, label.ifBlank { url })
                else -> append(label)
            }
            at = match.range.last + 1
        }
        append(text.substring(at))
    }

    /** Underlined, in the colour of the text around it, so that it can be read on any ground. */
    private val LINK = TextLinkStyles(SpanStyle(textDecoration = TextDecoration.Underline))

    private fun AnnotatedString.Builder.web(url: String, label: String) =
        withLink(LinkAnnotation.Url(url, LINK)) { append(label) }
}
