package dk.ternedal.modelrig.desktop.net

import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction

/**
 * All of [body] as one JSON object, exactly as RFC 8259 writes it, or an [IllegalStateException].
 *
 * The same reader as Android's `StrictJson.kt` (#2722), with plain Kotlin values: Map, List, String,
 * Double, Boolean and null. An answer decides whether a memory is said to be gone, so a spoiled body
 * must not pass for one. A name given twice is refused too: it says two things.
 */
internal fun strictJsonObject(body: ByteArray): Map<String, Any?> {
    val text = try {
        Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(body)).toString()
    } catch (e: CharacterCodingException) {
        error("not UTF-8")
    }
    return StrictJson(text).root()
}

private class StrictJson(private val text: String) {
    private var at = 0

    fun root(): Map<String, Any?> {
        space()
        val root = value(LEVELS)
        space()
        check(at == text.length && root is Map<*, *>) { "not one JSON object" }
        @Suppress("UNCHECKED_CAST") // objectAt makes the only maps, and their names are strings
        return root as Map<String, Any?>
    }

    /** [room]: levels left; without a limit a body could use up the stack. */
    private fun value(room: Int): Any? {
        check(room > 0) { "too deep" }
        return when (peek()) {
            '{' -> objectAt(room)
            '[' -> arrayAt(room)
            '"' -> string()
            't' -> word("true", true)
            'f' -> word("false", false)
            'n' -> word("null", null)
            else -> number()
        }
    }

    private fun objectAt(room: Int): Map<String, Any?> {
        val made = LinkedHashMap<String, Any?>()
        list('{', '}') {
            val name = string()
            check(name !in made) { "a name twice" }
            space()
            take(':')
            space()
            made[name] = value(room - 1)
        }
        return made
    }

    private fun arrayAt(room: Int): List<Any?> {
        val made = mutableListOf<Any?>()
        list('[', ']') { made += value(room - 1) }
        return made
    }

    private fun list(open: Char, close: Char, one: () -> Unit) {
        take(open)
        space()
        if (peek() != close) {
            while (true) {
                one()
                space()
                if (peek() != ',') break
                at++
                space()
            }
        }
        take(close)
    }

    private fun string(): String {
        take('"')
        val made = StringBuilder()
        while (true) {
            when (val c = next()) {
                '"' -> return made.toString()
                '\\' -> made.append(escaped())
                else -> {
                    check(c >= ' ') { "a control character" }
                    made.append(c)
                }
            }
        }
    }

    private fun escaped(): Char = when (val c = next()) {
        '"', '\\', '/' -> c
        'b' -> '\b'
        'f' -> '\u000c'
        'n' -> '\n'
        'r' -> '\r'
        't' -> '\t'
        'u' -> {
            var code = 0
            repeat(4) {
                val digit = "0123456789abcdef".indexOf(next().let { if (it in 'A'..'F') it + 32 else it })
                check(digit >= 0) { "not a \\u escape" }
                code = code * 16 + digit
            }
            code.toChar()
        }
        else -> error("unknown escape")
    }

    private fun number(): Double {
        val from = at
        while (at < text.length && (text[at] in '0'..'9' || text[at] in "+-.eE")) at++
        val written = text.substring(from, at)
        check(NUMBER.matches(written)) { "not a value" }
        return written.toDouble().also { check(it.isFinite()) { "too large" } }
    }

    private fun word(word: String, means: Any?): Any? {
        check(text.startsWith(word, at)) { "not a value" }
        at += word.length // what follows must be a comma, an end or space, and is checked as such
        return means
    }

    private fun space() {
        while (at < text.length && text[at] in " \t\n\r") at++
    }

    private fun peek(): Char? = text.getOrNull(at)
    private fun next(): Char = checkNotNull(peek()) { "ended early" }.also { at++ }
    private fun take(c: Char) = check(next() == c) { "expected $c" }

    private companion object {
        const val LEVELS = 8 // the rig uses three
        val NUMBER = Regex("-?(0|[1-9][0-9]*)(\\.[0-9]+)?([eE][+-]?[0-9]+)?")
    }
}
