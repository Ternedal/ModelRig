package dk.ternedal.modelrig.desktop.net

import java.io.File
import java.lang.reflect.Modifier
import kotlin.test.assertEquals
import kotlin.test.assertTrue
import kotlin.test.Test

/**
 * Source guard for the desktop trusted error types (#2522; twin of Android #2523).
 *
 * `desktopSafeErrorText` shows the message of Agent3Exception,
 * Agent3TaskHttpException and ToolsException verbatim, so:
 *  (a) the hierarchy is closed: Agent3Exception is sealed (compiler-enforced)
 *      with the leaves Agent3ClientException and Agent3ProtocolException,
 *      all leaves are final, and the source scan agrees;
 *  (b) every argument of every trusted constructor call is on an explicit
 *      allow-list: string literals may interpolate only reviewed client
 *      identifiers, and each non-literal argument is pinned per file. A new
 *      `Agent3Exception(serverDetail)` or `"x: ${e.message}"` fails.
 * The scanner is whitespace/line-break insensitive and is mutation-tested
 * below against concrete bypasses.
 */
class DesktopTrustedErrorSourceGuardTest {
    private val root = File("src/main/kotlin/dk/ternedal/modelrig/desktop")
    private val trusted = listOf("Agent3Exception", "Agent3ClientException", "Agent3ProtocolException", "Agent3TaskHttpException", "ToolsException")

    /** Identifiers a trusted message literal may interpolate (all client-authored, reviewed in #2520/#2521). */
    private val allowedInterpolations = setOf(
        "context", "field", "label", "name", "operation", "original", "recovery",
        "response.statusCode()",
    )

    /** Non-literal arguments, pinned per file (`File.kt: expression`). */
    private val allowedNonLiterals = setOf(
        "Agent3Client.kt: message",
        "Agent3ReadonlyTaskClient.kt: reasonCode",
        "Agent3ReadonlyTaskClient.kt: response.statusCode()",
        "ToolsClient.kt: ToolsClientErrors.INTERRUPTED",
        "ToolsClient.kt: resp.statusCode()",
        "ToolsClient.kt: ToolsClientErrors.http(\"pair/claim\", claimResp.statusCode())",
        "ToolsClient.kt: ToolsClientErrors.http(\"pair/start\", resp.statusCode())",
        "ToolsClient.kt: ToolsClientErrors.http(\"pair/start\", startResp.statusCode())",
        "ToolsClient.kt: ToolsClientErrors.http(\"tools audit\", resp.statusCode())",
        "ToolsClient.kt: ToolsClientErrors.http(\"tools chat\", resp.statusCode())",
        "ToolsClient.kt: ToolsClientErrors.http(\"tools confirm\", resp.statusCode())",
        "ToolsClient.kt: ToolsClientErrors.invalidResponse(\"pair/claim\")",
        "ToolsClient.kt: ToolsClientErrors.invalidResponse(\"pair/start\")",
        "ToolsClient.kt: ToolsClientErrors.remote(\"tools chat\")",
    )

    private fun sources(): List<File> {
        assertTrue(root.isDirectory, root.absolutePath)
        return root.walkTopDown().filter { it.isFile && it.extension == "kt" }.toList()
    }

    // ---- scanner -------------------------------------------------------

    /** End index (exclusive) of the string literal starting at [start]; handles escapes and `${...}`. */
    private fun skipString(s: String, start: Int): Int {
        if (s.startsWith("\"\"\"", start)) {
            val end = s.indexOf("\"\"\"", start + 3)
            return if (end < 0) s.length else end + 3
        }
        var i = start + 1
        while (i < s.length) {
            when {
                s[i] == '\\' -> i += 2
                s.startsWith("\${", i) -> i = skipBlock(s, i + 1)
                s[i] == '"' -> return i + 1
                else -> i++
            }
        }
        return i
    }

    /** End index (exclusive) of the bracketed block opening at [open]. */
    private fun skipBlock(s: String, open: Int): Int {
        val close = when (s[open]) { '(' -> ')'; '{' -> '}'; else -> ']' }
        var depth = 0
        var i = open
        while (i < s.length) {
            when (s[i]) {
                '"' -> { i = skipString(s, i); continue }
                s[open] -> depth++
                close -> { depth--; if (depth == 0) return i + 1 }
            }
            i++
        }
        return i
    }

    private fun splitArgs(args: String): List<String> {
        val out = mutableListOf<String>()
        var i = 0
        var start = 0
        while (i < args.length) {
            when (args[i]) {
                '"' -> { i = skipString(args, i); continue }
                '(', '{', '[' -> { i = skipBlock(args, i); continue }
                ',' -> { out += args.substring(start, i); start = i + 1 }
            }
            i++
        }
        out += args.substring(start)
        return out.map { it.trim().replace(Regex("\\s+"), " ") }.filter { it.isNotEmpty() }
    }

    private fun isSingleLiteral(arg: String): Boolean =
        arg.startsWith("\"") && skipString(arg, 0) == arg.length

    /**
     * The string literals an argument consists of: one literal, or both branches
     * of `if (cond) "a" else "b"`. Null for anything else.
     */
    private fun literalBranches(arg: String): List<String>? {
        concatenatedLiterals(arg)?.let { return it }
        if (!arg.startsWith("if (")) return null
        val condEnd = skipBlock(arg, 3)
        val rest = arg.substring(condEnd).trim()
        if (!rest.startsWith("\"")) return null
        val thenEnd = skipString(rest, 0)
        val thenLit = rest.substring(0, thenEnd)
        val tail = rest.substring(thenEnd).trim()
        if (!tail.startsWith("else ")) return null
        val elseLit = tail.removePrefix("else ").trim()
        return if (isSingleLiteral(elseLit)) listOf(thenLit, elseLit) else null
    }

    /** `"a" + "b" + ...` made only of string literals, else null. */
    private fun concatenatedLiterals(arg: String): List<String>? {
        val parts = mutableListOf<String>()
        var rest = arg.trim()
        while (true) {
            if (!rest.startsWith("\"")) return null
            val end = skipString(rest, 0)
            parts += rest.substring(0, end)
            rest = rest.substring(end).trim()
            if (rest.isEmpty()) return parts
            if (!rest.startsWith("+")) return null
            rest = rest.removePrefix("+").trim()
        }
    }

    private fun interpolations(literal: String): List<String> =
        Regex("""\$\{([^}]*)\}|\$([A-Za-z_]\w*)""").findAll(literal)
            .map { (it.groupValues[1].ifEmpty { it.groupValues[2] }).trim() }.toList()

    /**
     * Kotlin treats `Name` and Name as the same identifier, so backtick-quoted
     * plain identifiers are unquoted before every scan (otherwise
     * `import ...X as \`Alias\`` or a call to \`X\`(...) would slip by).
     */
    internal fun normalize(s: String): String = stripComments(s).replace(Regex("`(\\w+)`"), "$1")

    /**
     * Removes `//` and (nested) `/* */` comments outside string literals,
     * replacing each with a space, so a comment between tokens cannot split
     * a name, a call or an alias from the scan.
     */
    internal fun stripComments(s: String): String {
        val out = StringBuilder(s.length)
        var i = 0
        while (i < s.length) {
            when {
                s[i] == '"' -> { val end = skipString(s, i); out.append(s, i, end); i = end }
                s.startsWith("//", i) -> { while (i < s.length && s[i] != '\n') i++; out.append(' ') }
                s.startsWith("/*", i) -> {
                    var depth = 0
                    while (i < s.length) {
                        if (s.startsWith("/*", i)) { depth++; i += 2; continue }
                        if (s.startsWith("*/", i)) { depth--; i += 2; if (depth == 0) break; continue }
                        i++
                    }
                    out.append(' ')
                }
                else -> { out.append(s[i]); i++ }
            }
        }
        return out.toString()
    }

    /** Violations in one file's source text. */
    internal fun violations(fileName: String, source: String): List<String> {
        val s = normalize(source)
        val out = mutableListOf<String>()
        val call = Regex("""\b(${trusted.joinToString("|")})\s*\(""")
        call.findAll(s).forEach { m ->
            val before = s.substring(0, m.range.first).trimEnd()
            if (before.endsWith("class")) return@forEach // declaration header
            val open = m.range.last
            val args = splitArgs(s.substring(open + 1, skipBlock(s, open) - 1))
            args.forEachIndexed { idx, rawArg ->
                // Named argument: bind by parameter name, not position.
                val named = Regex("""^(\w+)\s*=(?!=)\s*(.*)$""", RegexOption.DOT_MATCHES_ALL).find(rawArg)
                val paramName = named?.groupValues?.get(1)
                val arg = named?.groupValues?.get(2)?.trim() ?: rawArg
                // Agent3ProtocolException(operation, diagnostic): only the diagnostic parameter is exempt (never displayed).
                val isDiagnostic = m.groupValues[1] == "Agent3ProtocolException" &&
                    (if (paramName != null) paramName == "diagnostic" else idx == 1)
                if (isDiagnostic) return@forEachIndexed
                val literals = literalBranches(arg)
                if (literals != null) {
                    literals.flatMap { interpolations(it) }.filterNot { it in allowedInterpolations }
                        .forEach { out += "$fileName: interpolates `$it` in ${m.groupValues[1]}($arg)" }
                } else if ("$fileName: $arg" !in allowedNonLiterals) {
                    out += "$fileName: non-literal argument `$arg` in ${m.groupValues[1]}(...)"
                }
            }
        }
        return out
    }

    /** Names of classes/objects whose supertype list contains a trusted type. */
    internal fun subclasses(s: String): Set<String> {
        val flat = normalize(s).replace(Regex("\\s+"), " ")
        val sup = Regex("""[:,]\s*(?:[\w.]+\.)?(${trusted.joinToString("|")})\s*\(""")
        return sup.findAll(flat).mapNotNull { m ->
            Regex("""\b(?:class|object)\s+(\w+)""").findAll(flat.substring(0, m.range.first)).lastOrNull()?.groupValues?.get(1)
        }.toSet()
    }

    /** Import aliases and typealiases of trusted types; any alias would hide calls and supertypes from the scan. */
    internal fun aliases(s: String): List<String> {
        val flat = normalize(s).replace(Regex("\\s+"), " ")
        val names = trusted.joinToString("|")
        val importAlias = Regex("""\bimport\s+(?:[\w.]+\.)?($names)\s+as\s+\w+""")
        val typeAlias = Regex("""\btypealias\s+\w+\s*(?:<[^=]*>)?\s*=\s*(?:[\w.]+\.)?($names)\b""")
        return (importAlias.findAll(flat) + typeAlias.findAll(flat)).map { it.value }.toList()
    }

    // ---- guards over src/main ------------------------------------------

    @Test
    fun trustedHierarchyIsClosedAndLeavesAreFinal() {
        val subs = sources().flatMap { subclasses(it.readText()) }.toSet()
        assertEquals(setOf("Agent3ClientException", "Agent3ProtocolException"), subs)
        listOf(
            Agent3ClientException::class.java,
            Agent3ProtocolException::class.java,
            Agent3TaskHttpException::class.java,
            ToolsException::class.java,
        ).forEach { assertTrue(Modifier.isFinal(it.modifiers), "${it.simpleName} must be final") }
        // Sealed base: abstract with no public constructor, so no subclass outside this package/module.
        val base = Agent3Exception::class.java
        assertEquals(
            setOf("Agent3ClientException", "Agent3ProtocolException"),
            base.permittedSubclasses?.map { it.simpleName }?.toSet(),
        )
        assertTrue(Modifier.isAbstract(base.modifiers), "Agent3Exception must be sealed/abstract")
        assertTrue(base.declaredConstructors.none { Modifier.isPublic(it.modifiers) && !it.isSynthetic }, "Agent3Exception constructors must not be public")
    }

    @Test
    fun trustedConstructorArgumentsAreAllowListed() {
        val offenders = sources().flatMap { violations(it.name, it.readText()) }
        assertTrue(offenders.isEmpty(), offenders.joinToString("\n"))
    }

    @Test
    fun trustedTypesAreNeverAliased() {
        val found = sources().flatMap { f -> aliases(f.readText()).map { "${f.name}: $it" } }
        assertTrue(found.isEmpty(), found.joinToString("\n"))
    }

    // ---- mutation tests: concrete bypasses must be caught ----------------

    @Test
    fun scannerCatchesKnownBypasses() {
        val bypasses = listOf(
            "fun f(serverDetail: String) = run { return Agent3Exception(serverDetail) }",
            "throw Agent3Exception(\"x: \${e.message}\")",
            "throw Agent3Exception(\n    body\n)",
            "val ex = ToolsException(\"bad \$detail\")",
            "listOf(Agent3Exception(text))",
            "throw Agent3TaskHttpException(code, reason, \"failed: \$upstream\")",
            "throw Agent3ProtocolException(\"op \$serverValue\", message)",
            "throw Agent3Exception(\"a\" + raw)",
            "throw Agent3Exception(\"a\" + \"b \$detail\")",
            "throw Agent3Exception(if (x) \"ok\" else serverText)",
            "throw Agent3Exception(if (x) \"ok\" else \"bad \${e.message}\")",
        )
        bypasses.forEach { src ->
            assertTrue(violations("Synthetic.kt", src).isNotEmpty(), "not caught: $src")
        }
        assertTrue(violations("Synthetic.kt", "throw Agent3Exception(\"x failed (\${response.statusCode()})\")").isEmpty())
        assertTrue(violations("Synthetic.kt", "throw Agent3ProtocolException(\"op\", \"unknown \$schema\")").isEmpty())
    }

    @Test
    fun subclassScanIsLineBreakInsensitive() {
        val multiLine = "internal class Sneaky(\n    message: String,\n) :\n    Agent3Exception(\n        message,\n    )"
        assertEquals(setOf("Sneaky"), subclasses(multiLine))
        assertEquals(setOf("Two"), subclasses("class Two(x: Int)\n    : Foo(), \n  ToolsException(\"m\")"))
    }

    @Test
    fun aliasAndQualifiedBypassesAreCaught() {
        val importAlias = "import dk.ternedal.modelrig.desktop.net.Agent3Exception as TrustedFailure\nfun leak(raw: String) = TrustedFailure(raw)\nclass Leaky(raw: String) : TrustedFailure(raw)"
        assertTrue(aliases(importAlias).isNotEmpty())
        assertTrue(aliases("typealias TF = dk.ternedal.modelrig.desktop.net.Agent3Exception").isNotEmpty())
        assertTrue(aliases("typealias TF =\n    Agent3Exception").isNotEmpty())
        assertTrue(aliases("import dk.ternedal.modelrig.desktop.net.Agent3Exception").isEmpty())
        assertEquals(setOf("Q"), subclasses("class Q(m: String) :\n  dk.ternedal.modelrig.desktop.net.Agent3Exception(m)"))
        assertTrue(violations("Synthetic.kt", "throw dk.ternedal.modelrig.desktop.net.Agent3Exception(raw)").isNotEmpty())
    }

    @Test
    fun backtickBypassesAreCaught() {
        val quotedAlias = "import dk.ternedal.modelrig.desktop.net.Agent3ClientException as `TrustedFailure`\nfun leak(raw: String) = TrustedFailure(raw)"
        assertTrue(aliases(quotedAlias).isNotEmpty())
        assertTrue(aliases("import dk.ternedal.modelrig.desktop.net.`Agent3ClientException` as TF").isNotEmpty())
        assertTrue(aliases("typealias `TF` = `Agent3Exception`").isNotEmpty())
        assertTrue(violations("Synthetic.kt", "throw `Agent3Exception`(raw)").isNotEmpty())
        assertEquals(setOf("Q"), subclasses("class `Q`(m: String) : `Agent3Exception`(m)"))
    }

    @Test
    fun commentAndNamedArgumentBypassesAreCaught() {
        listOf(
            "throw Agent3Exception/* hidden */(raw)",
            "throw Agent3Exception( // note\n    raw)",
            "throw Agent3Exception(/* a /* nested */ b */ raw)",
            "throw Agent3ProtocolException(diagnostic = \"ok\", operation = \"op \$raw\")",
            "throw Agent3ProtocolException(diagnostic = \"ok\", operation = serverText)",
        ).forEach { assertTrue(violations("Synthetic.kt", it).isNotEmpty(), "not caught: $it") }
        assertTrue(violations("Synthetic.kt", "throw Agent3ProtocolException(operation = \"op\", diagnostic = \"x \$raw\")").isEmpty())
        assertTrue(violations("Synthetic.kt", "throw Agent3Exception(\"see http://x/y // not a comment\")").isEmpty())
        assertTrue(aliases("import dk.ternedal.modelrig.desktop.net.Agent3Exception /* c */ as TF").isNotEmpty())
        assertTrue(aliases("import dk.ternedal.modelrig.desktop.net.Agent3Exception // c\n as TF").isNotEmpty())
        assertEquals(setOf("Q"), subclasses("class Q(m: String) : /* c */ Agent3Exception(m)"))
    }
}
