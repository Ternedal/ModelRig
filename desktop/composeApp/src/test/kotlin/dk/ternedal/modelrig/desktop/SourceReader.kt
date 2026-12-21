package dk.ternedal.modelrig.desktop

import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * A bounded reader of this app's own source for wiring tests (lessons of #2650 P2.1a-c): code
 * without comments, each call's own arguments, whole values, named or positional. It refuses what
 * it does not read (block comments, raw strings, templates holding a literal) instead of guessing,
 * so it can make a test fail but never pass one it should fail.
 */
internal object SourceReader {
    /** From [marker] to the brace closing the first block opened there, comments blanked out. */
    fun block(src: String, marker: String): String {
        val start = src.indexOf(marker)
        assertTrue(start >= 0, "not found: $marker")
        return scan(src, start, toClosingBrace = true)
    }

    fun scan(src: String, start: Int, toClosingBrace: Boolean): String {
        val out = StringBuilder()
        var depth = 0
        var k = start
        while (k < src.length) {
            when {
                src.startsWith("/*", k) -> error("block comments are not read here")
                src.startsWith("//", k) -> { val e = src.indexOf('\n', k).let { if (it < 0) src.length else it }; repeat(e - k) { out.append(' ') }; k = e }
                src[k] == '"' || src[k] == '\'' -> { val e = endOfLiteral(src, k); out.append(src, k, e); k = e }
                else -> {
                    val c = src[k]; out.append(c); k++
                    if (toClosingBrace && c == '{') depth++
                    if (toClosingBrace && c == '}') { depth--; if (depth == 0) return out.toString() }
                }
            }
        }
        check(!toClosingBrace) { "block not closed" }
        return out.toString()
    }

    private fun endOfLiteral(src: String, k: Int): Int {
        val q = src[k]
        if (q == '"') check(!src.startsWith("\"\"\"", k)) { "raw strings are not read here" }
        var i = k + 1
        while (src[i] != q) {
            when {
                src[i] == '\\' -> i += 2
                q == '"' && src.startsWith("\${", i) -> { val e = src.indexOf('}', i); check(src.substring(i, e).none { it == '"' || it == '\'' }) { "template with a literal" }; i = e + 1 }
                src[i] == '\n' -> error("literal not closed on its line")
                else -> i++
            }
        }
        return i + 1
    }

    /** Each call's own arguments; a call written inside a literal is not one. */
    fun calls(src: String, call: String): List<String> {
        val out = mutableListOf<String>()
        var from = 0
        while (true) {
            var at = from
            while (at < src.length && !src.startsWith(call, at)) at = if (src[at] == '"' || src[at] == '\'') endOfLiteral(src, at) else at + 1
            if (at >= src.length) return out
            var depth = 1
            var k = at + call.length
            while (depth > 0) {
                if (src[k] == '"' || src[k] == '\'') { k = endOfLiteral(src, k); continue }
                when (src[k]) { '(' -> depth++; ')' -> depth-- }
                k++
            }
            out += src.substring(at + call.length, k - 1)
            from = k
        }
    }

    fun only(src: String, call: String): String = calls(src, call).also { assertEquals(1, it.size, "one $call") }.single()

    private fun split(args: String): List<String> {
        val parts = mutableListOf<String>()
        var depth = 0; var k = 0; var from = 0
        while (k < args.length) {
            val c = args[k]
            when {
                c == '"' || c == '\'' -> { k = endOfLiteral(args, k); continue }
                c == '(' || c == '{' || c == '[' -> depth++
                c == ')' || c == '}' || c == ']' -> depth--
                c == ',' && depth == 0 -> { parts += args.substring(from, k); from = k + 1 }
            }
            k++
        }
        parts += args.substring(from)
        return parts.map { it.trim().replace(Regex("""\s+"""), " ") }.filter { it.isNotEmpty() }
    }

    private val namedArg = Regex("""^(\w+)\s*=(?!=)\s*(.*)$""", RegexOption.DOT_MATCHES_ALL)

    /** Named arguments, whole values (whitespace collapsed); a name given twice fails. */
    fun named(args: String): Map<String, String> {
        val pairs = split(args).mapNotNull { namedArg.find(it)?.let { m -> m.groupValues[1] to m.groupValues[2].trim() } }
        val names = pairs.map { it.first }
        assertEquals(names.distinct(), names, "a named argument given twice")
        return pairs.toMap()
    }

    fun positional(args: String): List<String> = split(args).filter { namedArg.find(it) == null }

    /** The values a statement `[val|var] name = …` sets, whole line, in [code]. */
    fun statements(code: String, name: String): List<String> =
        Regex("""^\s*(?:val\s+|var\s+)?$name\s*=(?!=)\s*(.*?)\s*$""", RegexOption.MULTILINE).findAll(code).map { it.groupValues[1] }.toList()
}
