package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.Agent3Exception
import dk.ternedal.modelrig.desktop.net.Agent3ProtocolException
import dk.ternedal.modelrig.desktop.net.ToolsException
import dk.ternedal.modelrig.desktop.net.agent3AuthoredOr
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class DesktopSafeErrorTextTest {
    private val secret = "secret_token_abc123 C:\\Users\\an001\\x http://100.64.0.7:8080/?token=1"

    @Test
    fun clientAuthoredTypesAreShown() {
        assertEquals("Agent 3.0 failed (500)", desktopSafeErrorText(Agent3Exception("Agent 3.0 failed (500)"), "fb"))
        assertEquals("tools chat failed (403)", desktopSafeErrorText(ToolsException("tools chat failed (403)"), "fb"))
        assertEquals("fb", desktopSafeErrorText(Agent3Exception(""), "fb"))
    }

    @Test
    fun foreignExceptionTextIsNeverShown() {
        listOf(
            RuntimeException(secret),
            IllegalStateException(secret),
            IllegalArgumentException(secret),
            kotlinx.serialization.SerializationException(secret),
            Exception(secret),
        ).forEach { assertEquals("Fallback.", desktopSafeErrorText(it, "Fallback.")) }
        val io = desktopSafeErrorText(java.io.IOException(secret), "Kunne ikke hente")
        assertEquals("Kunne ikke hente — forbindelsen til rig'en fejlede.", io)
    }

    @Test
    fun protocolFailureKeepsServerValueInDiagnosticOnly() {
        val e = Agent3ProtocolException("Agent 3.0 capability graph", "unsupported schema: $secret")
        assertEquals("Agent 3.0 capability graph failed (invalid response)", e.message)
        assertTrue(e.diagnostic.contains("secret_token_abc123"))
        assertEquals(e.message, desktopSafeErrorText(e, "fb"))
    }

    @Test
    fun authoredOrNeverWrapsForeignText() {
        assertEquals("x failed (500)", agent3AuthoredOr(Agent3Exception("x failed (500)"), "fb"))
        assertEquals("fb", agent3AuthoredOr(IllegalStateException(secret), "fb"))
        assertEquals("fb (connection failed)", agent3AuthoredOr(java.io.IOException(secret), "fb"))
    }

    /** Source guard: trusted types stay closed and never interpolate caught/server text. */
    @Test
    fun trustedTypesSourceGuard() {
        val root = File("src/main/kotlin/dk/ternedal/modelrig/desktop")
        assertTrue(root.isDirectory, root.absolutePath)
        val trusted = listOf("Agent3Exception", "Agent3TaskHttpException", "ToolsException")
        val files = root.walkTopDown().filter { it.isFile && it.extension == "kt" }.toList()
        val subclass = Regex("""class\s+(\w+)[^{\n]*?(?:\)\s*)?:\s*(${trusted.joinToString("|")})\s*\(""")
        val subs = files.flatMap { f -> subclass.findAll(f.readText()).map { it.groupValues[1] }.toList() }.toSet()
        assertEquals(setOf("Agent3ProtocolException"), subs)
        val call = Regex("""\b(?:throw\s+|=\s*|\()\s*(${trusted.joinToString("|")})\(""")
        val untrusted = Regex(
            """\$\{?(it|e|err|ex|t|failure|cause|body|text|detail|upstream|raw)\b(?!\s*::)""" +
                """|\.message\b|\.localizedMessage\b|\.body\(\)""",
        )
        val offenders = mutableListOf<String>()
        files.forEach { f ->
            val s = f.readText()
            call.findAll(s).forEach { m ->
                var depth = 0
                var end = m.range.last
                for (i in m.range.last until s.length) {
                    when (s[i]) {
                        '(' -> depth++
                        ')' -> { depth--; if (depth == 0) { end = i; break } }
                    }
                }
                val args = s.substring(m.range.last + 1, end)
                if (untrusted.containsMatchIn(args)) offenders += "${f.name}: ${args.trim().take(120)}"
            }
        }
        assertTrue(offenders.isEmpty(), offenders.joinToString("\n"))
    }
}
