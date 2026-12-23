package dev.personalagent.chat

import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.font.FontWeight
import dev.personalagent.chat.Markdown.Block
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class MarkdownTest {
    /** One line for each block, to compare at a glance. */
    private fun shape(text: String) = Markdown.blocks(text).map {
        when (it) {
            is Block.Words -> (if (it.level > 0) "h${it.level} " else "") + it.text.text
            is Block.Item -> "-".repeat(it.depth + 1) + it.marker + " " + it.text.text
            is Block.Quote -> "> " + it.text.text
            is Block.Code -> "code " + it.text
            is Block.Table -> (listOf(it.header) + it.rows).joinToString(" / ") { row -> row.joinToString("|") { cell -> cell.text } }
            Block.Line -> "---"
        }
    }

    @Test
    fun everyKindOfBlock() = assertEquals(
        listOf(
            "h2 本月", "-• 餐饮 1200 元", "--• 外卖 600\n包括奶茶", "-1. 先看", "-2. 再说", "看这里\n和这里", "> 引用\n两行", "---",
            "code a | b\n**不变**", "完",
        ),
        shape("## 本月\n- 餐饮 **1200** 元\n  * 外卖 `600`\n    包括奶茶\n1. 先看\n2) 再说\n\n看这里\n和这里\n> 引用\n> 两行\n---\n```kotlin\na | b\n**不变**\n```\n完"),
    )

    private val plans = "两个方案：\n\n| 方案 | 花销 |\n|---|:---:|\n| 在家过 | **约300元** |\n| 出去吃 |\n| a \\| b | 1 |\n\n你选哪个？"

    @Test
    fun tables() {
        assertEquals(listOf("两个方案：", "方案|花销 / 在家过|约300元 / 出去吃| / a | b|1", "你选哪个？"), shape(plans))
        assertEquals(listOf("A | B 都行\n下一行"), shape("A | B 都行\n下一行"))
        assertEquals("两个方案：\n\n• 在家过，约300元\n• 出去吃\n• a | b，1\n\n你选哪个？", Markdown.plain(plans))
    }

    /** While it is being written it ends anywhere, and must never fail or lose a letter. */
    @Test
    fun cutOffAnywhere() {
        val whole = "$plans\n\n```\ncode\n```\n- [x](https://a.example) **粗"
        for (end in whole.indices) Markdown.blocks(whole.substring(0, end))
        assertTrue(shape(whole).last().endsWith("**粗"))
    }

    @Test
    fun onlyWebLinksOpen() {
        val text = Markdown.styled("约202元（[店家](https://a.example/food/1.html#1)），看 [账本](/data)，[坏](javascript:x)，https://b.example/路径。完")
        assertEquals("约202元（店家），看 账本，坏，https://b.example/路径。完", text.text)
        val links = text.getLinkAnnotations(0, text.length).map { text.text.substring(it.start, it.end) to (it.item as LinkAnnotation.Url).url }
        assertEquals(listOf("店家" to "https://a.example/food/1.html#1", "https://b.example/路径" to "https://b.example/路径"), links)
    }

    @Test
    fun whatIsNoMarkdownStays() {
        assertEquals("2*3*4 和 snake_case_name", Markdown.styled("2*3*4 和 snake_case_name").text)
        val bold = Markdown.styled("**一** 二").spanStyles.single()
        assertEquals(0 to 1, bold.start to bold.end)
        assertEquals(FontWeight.SemiBold, bold.item.fontWeight)
    }

    @Test
    fun widthsOfColumns() {
        assertEquals(listOf(50, 80), columnWidths(listOf(50, 80), 300, 64))
        assertEquals("the long one takes what the short ones leave", listOf(50, 90, 160), columnWidths(listOf(50, 90, 900), 300, 64))
        assertEquals("none under the narrowest", listOf(64, 40, 64, 64, 64), columnWidths(listOf(500, 40, 500, 500, 500), 200, 64))
    }
}
