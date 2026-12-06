package dk.ternedal.modelrig.net

import java.io.File
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Source guard for the trusted error types (#2519/#2520/#2521 follow-up).
 *
 * `safeErrorText` shows the message of ModelRigException, UserFacingException
 * and Agent3TaskHttpException verbatim, so (a) the hierarchy is closed -- the
 * only permitted subclass is ModelRigProtocolException, whose message is
 * bounded by construction -- and (b) no constructor call may interpolate a
 * caught throwable, a response body or a server detail/error field.
 */
class TrustedErrorSourceGuardTest {
    private val root = File("src/main/java/dk/ternedal/modelrig")
    private val trusted = listOf("ModelRigException", "UserFacingException", "Agent3TaskHttpException")
    private val untrustedArg = Regex(
        """\$\{?(it|e|err|ex|t|failure|cause|body|text|detail|upstream|upstreamDetail|raw|errorBody)\b(?!\s*\.code)""" +
            """|\.message\b|\.localizedMessage\b|response\.body|resp\.body""",
    )

    private fun sources(): List<File> {
        assertTrue(root.absolutePath, root.isDirectory)
        return root.walkTopDown().filter { it.isFile && it.extension == "kt" }.toList()
    }

    @Test
    fun trustedHierarchyIsClosed() {
        val subclass = Regex("""class\s+(\w+)[^{\n]*?(?:\)\s*)?:\s*(${trusted.joinToString("|")})\s*\(""")
        val found = sources().flatMap { f ->
            subclass.findAll(f.readText()).map { it.groupValues[1] to it.groupValues[2] }.toList()
        }.toSet()
        assertTrue(found.toString(), found == setOf("ModelRigProtocolException" to "ModelRigException"))
    }

    @Test
    fun trustedConstructorsNeverInterpolateUntrustedText() {
        val call = Regex("""\b(?:throw\s+|=\s*|\()\s*(?:dk\.ternedal\.modelrig\.net\.)?(${trusted.joinToString("|")})\(""")
        val offenders = mutableListOf<String>()
        sources().forEach { f ->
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
                if (untrustedArg.containsMatchIn(args)) {
                    val line = s.substring(0, m.range.first).count { it == '\n' } + 1
                    offenders += "${f.name}:$line ${args.trim().take(120)}"
                }
            }
        }
        assertTrue(offenders.joinToString("\n"), offenders.isEmpty())
    }
}
