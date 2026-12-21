package dk.ternedal.modelrig.logic

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** U1-S3c-3 (owner decision 19/12): "Prøv igen" for an unanswered message after a reopen. */
class ReopenRetryTest {
    @Test
    fun onlyAnUnansweredLastMessageIsOfferedARetry() {
        val id = "aaaaaaaa-0000-4000-8000-000000000001"
        assertTrue(ReopenRetry.offers(listOf("user"), busy = false, rigDeleted = false, lastUserId = id))
        assertTrue(ReopenRetry.offers(listOf("user", "assistant", "user"), busy = false, rigDeleted = false, lastUserId = id))
        assertFalse("answered", ReopenRetry.offers(listOf("user", "assistant"), busy = false, rigDeleted = false, lastUserId = id))
        assertFalse("empty", ReopenRetry.offers(emptyList(), busy = false, rigDeleted = false, lastUserId = id))
        assertFalse("a turn is running", ReopenRetry.offers(listOf("user"), busy = true, rigDeleted = false, lastUserId = id))
        assertFalse("deleted on the rig", ReopenRetry.offers(listOf("user"), busy = false, rigDeleted = true, lastUserId = id))
        // Rev. 2 (P2.2): no saved id, no offer.
        assertFalse("no saved id", ReopenRetry.offers(listOf("user"), busy = false, rigDeleted = false, lastUserId = null))
        assertFalse("no valid id", ReopenRetry.offers(listOf("user"), busy = false, rigDeleted = false, lastUserId = "not-a-uuid"))
    }

    /** The screen: one pure step from the saved rows (rev. 1, N2), and the retry reuses the id. */
    @Test
    fun theChatScreenRestoresIdsAndOffersTheRetry() {
        val ui = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val load = ui.indexOf("dk.ternedal.modelrig.logic.ReopenRetry.restore(msgs, busy, deletedOnRig, ::stripEmojis).forEach { r ->")
        assertTrue(load > 0)
        assertTrue(ui.substring(load, load + 300)
            .contains("Msg(r.role, r.text, at = null, mediaJobs = r.mediaJobs, clientMessageId = r.clientMessageId, error = r.error),"))
        assertEquals("one restore", 1, Regex("""ReopenRetry\.restore\(""").findAll(ui).count())
        assertEquals("no second offer", 0, Regex("""ReopenRetry\.offers\(""").findAll(ui).count())
        // The bubble is an error bubble: it offers retry, and retry sends under the saved id.
        assertTrue(ui.contains("onRetry = if (dk.ternedal.modelrig.logic.ReopenRetry.canRetry(m.error, messages.getOrNull(i - 1)?.role, messages.getOrNull(i - 1)?.clientMessageId)) ({ retry(i) }) else null,"))
        assertTrue(ui.contains("Triple(db.conversationMeta(openConvId), db.loadMessagesWithMedia(openConvId), db.isRigDeleted(openConvId))"))
    }

    /**
     * Rev. 2 (P2.2): a retry sends only a saved id, never a fresh one, so the message is
     * recorded once however often it is retried and reopened. No id, no retry: neither the
     * arrow nor the reopen offer.
     */
    @Test
    fun aRetryNeedsASavedId() {
        val id = "aaaaaaaa-0000-4000-8000-000000000001"
        assertEquals(id, ReopenRetry.retryId(id))
        assertEquals(null, ReopenRetry.retryId(null))
        assertEquals(null, ReopenRetry.retryId(""))
        assertEquals(null, ReopenRetry.retryId("not-a-uuid"))
        assertTrue(ReopenRetry.canRetry(error = true, previousRole = "user", previousId = id))
        assertFalse("not an error", ReopenRetry.canRetry(false, "user", id))
        assertFalse("not after a message", ReopenRetry.canRetry(true, "assistant", id))
        assertFalse("nothing before", ReopenRetry.canRetry(true, null, null))
        assertFalse("no saved id", ReopenRetry.canRetry(true, "user", null))
        assertFalse("no valid id", ReopenRetry.canRetry(true, "user", "x"))
        // The retry itself: only the saved id, and nothing generated on the way.
        val ui = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val body = retryBody(ui)
        assertTrue(body.contains("val userMessageId = dk.ternedal.modelrig.logic.ReopenRetry.retryId(userMsg.clientMessageId) ?: return@retry\n"))
        assertEquals("no fresh id in the retry", 0, Regex("""newMessageId\(\)""").findAll(body).count())
        // A statement that sets the id (not a named argument): the declaration only.
        assertEquals("one id, never reassigned", 1, Regex("""^\s*(?:val\s+|var\s+)?userMessageId\s*=(?!=)""", RegexOption.MULTILINE).findAll(body).count())
    }

    /**
     * Rev. 2 (P2.1a): each route's own call gets the saved id, read from that call's own
     * arguments (balanced parentheses), not from text any route could hold.
     */
    @Test
    fun eachRouteSendsTheRetriedMessagesId() {
        val body = retryBody(java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText())
        for (route in listOf("tools", "rag", "run")) {
            val calls = callArgs(body, "dk.ternedal.modelrig.logic.RecordedRigTurn.$route(")
            assertEquals("one $route call in the retry", 1, calls.size)
            // Rev. 3 (P2.1a): the whole value of each named argument, up to its end.
            val named = namedArgs(calls[0])
            assertEquals("$route: the id, unchanged", "userMessageId", named["userMessageId"])
            assertEquals("$route: the same conversation", "convRef", named["conversationRef"])
        }
    }

    /** N: the reader of call arguments takes the call's own arguments only. */
    @Test
    fun callArgsReadsOneCallsOwnArguments() {
        val src = "a.f(x = 1, g(y = 2)) ; a.f(z = 3)\n a.h(userMessageId = q)"
        assertEquals(listOf("x = 1, g(y = 2)", "z = 3"), callArgs(src, "a.f("))
    }

    /**
     * Rev. 4 (P2.1b): a commented-out argument is not read, a string's parenthesis, quote or
     * comma is not structure, and a name given twice fails.
     */
    @Test
    fun theReaderIsNotFooledByCommentsStringsOrDuplicates() {
        val src = withoutComments(
            """a.f(
                // userMessageId = userMessageId,
                /* userMessageId = userMessageId, */
                userMessageId = userMessageId.uppercase(), s = "x) // \" (y", t = "${'$'}{n}"
            )""",
        )
        val args = callArgs(src, "a.f(")
        assertEquals(1, args.size)
        val named = namedArgs(args.single())
        assertEquals("userMessageId.uppercase()", named["userMessageId"])
        assertEquals("\"x) // \\\" (y\"", named["s"])
        val twice = runCatching { namedArgs("userMessageId = userMessageId, userMessageId = other") }
        assertTrue("a name given twice fails", twice.isFailure)
        assertTrue("a raw string is refused", runCatching { withoutComments("x = \"\"\"a\"\"\"") }.isFailure)
    }

    /** Rev. 3: named arguments with their whole values, split only at top-level commas. */
    @Test
    fun namedArgsReadsWholeValues() {
        val named = namedArgs(" t, userMessageId = userMessageId.uppercase(), ref = f(a, b), s = \"x, y\" , last = { c -> c }\n")
        assertEquals("userMessageId.uppercase()", named["userMessageId"])
        assertEquals("f(a, b)", named["ref"])
        assertEquals("\"x, y\"", named["s"])
        assertEquals("{ c -> c }", named["last"])
        assertEquals(null, named["t"])
    }

    /** Named arguments with their whole values; a name given twice fails (rev. 4, P2.1b). */
    private fun namedArgs(args: String): Map<String, String> {
        val parts = mutableListOf<String>()
        var depth = 0
        var k = 0
        var from = 0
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
        val pairs = parts.mapNotNull { part ->
            val m = Regex("""^\s*(\w+)\s*=(?!=)\s*(.*?)\s*$""", RegexOption.DOT_MATCHES_ALL).find(part) ?: return@mapNotNull null
            m.groupValues[1] to m.groupValues[2].trim()
        }
        val names = pairs.map { it.first }
        assertEquals("a named argument given twice: $names", names.distinct(), names)
        return pairs.toMap()
    }

    /**
     * Rev. 4 (P2.1b): the retry's code without its comments. A commented-out argument can never
     * stand in for the real one.
     */
    private fun retryBody(ui: String): String {
        val start = ui.indexOf("val retry: (Int) -> Unit = retry@{ i ->")
        assertTrue(start > 0)
        // Read from the retry's start to its closing brace only, comments blanked out.
        val out = StringBuilder()
        var depth = 0
        var k = start
        while (k < ui.length) {
            when {
                ui.startsWith("//", k) -> { val e = ui.indexOf('\n', k); repeat(e - k) { out.append(' ') }; k = e }
                ui.startsWith("/*", k) -> { val e = ui.indexOf("*/", k + 2) + 2; check(e >= 2) { "comment not closed" }; repeat(e - k) { out.append(' ') }; k = e }
                ui[k] == '"' || ui[k] == '\'' -> { val e = endOfLiteral(ui, k); out.append(ui, k, e); k = e }
                else -> {
                    val c = ui[k]
                    out.append(c)
                    k++
                    if (c == '{') depth++
                    if (c == '}') { depth--; if (depth == 0) return out.toString() }
                }
            }
        }
        error("retry not closed")
    }

    /**
     * The source with every `//` and `/* */` comment blanked out, literals kept. Bounded on
     * purpose: raw strings (three quotes) and a template with a quote inside are refused, not
     * guessed (the retry has neither).
     */
    private fun withoutComments(src: String): String {
        val out = StringBuilder(src.length)
        var k = 0
        while (k < src.length) {
            when {
                src.startsWith("//", k) -> { val e = src.indexOf('\n', k).let { if (it < 0) src.length else it }; repeat(e - k) { out.append(' ') }; k = e }
                src.startsWith("/*", k) -> { val e = src.indexOf("*/", k + 2) + 2; check(e >= 2) { "comment not closed" }; repeat(e - k) { out.append(' ') }; k = e }
                src[k] == '"' || src[k] == '\'' -> { val e = endOfLiteral(src, k); out.append(src, k, e); k = e }
                else -> { out.append(src[k]); k++ }
            }
        }
        return out.toString()
    }

    /** Index just past the string or char literal that starts at [k]; escapes and simple templates. */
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

    /** Each call's own arguments, read past literals (a parenthesis in a string is not one). */
    private fun callArgs(src: String, call: String): List<String> {
        val out = mutableListOf<String>()
        var from = 0
        while (true) {
            val at = src.indexOf(call, from)
            if (at < 0) return out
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
}
