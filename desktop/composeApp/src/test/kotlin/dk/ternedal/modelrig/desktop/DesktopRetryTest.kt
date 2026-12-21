package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** U1-S3c-4 (owner decision 20/12): "Prøv igen" on the desktop, as on Android. */
class DesktopRetryTest {
    private val id = "aaaaaaaa-0000-4000-8000-000000000001"
    private fun user(cid: String? = id) = DesktopRetry.Row("user", "Hej", false, cid)
    private val failed = DesktopRetry.Row("assistant", "Fejl: x", true, null)
    private val answer = DesktopRetry.Row("assistant", "Goddag", false, null)

    @Test
    fun aFailedLastAnswerRetriesItsMessageUnderTheSavedId() {
        assertEquals(DesktopRetry.Target(1, "Hej", id), DesktopRetry.target(listOf(user(), failed), 1, false, false, false))
    }

    @Test
    fun noRetryWhereItCouldNotBeSafe() {
        val rows = listOf(user(), failed)
        assertNull(DesktopRetry.target(rows, 1, busy = true, cardOpen = false, rigDeleted = false), "a turn runs")
        assertNull(DesktopRetry.target(rows, 1, busy = false, cardOpen = true, rigDeleted = false), "a card waits")
        assertNull(DesktopRetry.target(rows, 1, busy = false, cardOpen = false, rigDeleted = true), "read-only")
        assertNull(DesktopRetry.target(listOf(user(), failed, user(), answer), 1, false, false, false), "not the last bubble")
        assertNull(DesktopRetry.target(listOf(user(), answer), 1, false, false, false), "not an error")
        assertNull(DesktopRetry.target(listOf(answer, failed), 1, false, false, false), "no message before it")
        assertNull(DesktopRetry.target(listOf(user(null), failed), 1, false, false, false), "no saved id")
        assertNull(DesktopRetry.target(listOf(user("not-a-uuid"), failed), 1, false, false, false), "no valid id")
        assertNull(DesktopRetry.target(listOf(failed), 0, false, false, false))
        assertNull(DesktopRetry.target(listOf(user(), failed), 5, false, false, false))
    }

    /** From the saved rows on the real database to the retry's id. */
    @Test
    fun aReopenedUnansweredMessageIsOfferedUnderItsSavedId() {
        val path = Files.createTempFile("modelrig-retry-", ".db").toString()
        DesktopChatDb(path).use { db ->
            val conv = db.newConversation("chat", "m", "t")
            db.addMessage(conv, "user", "Hej", clientId = "aaaaaaaa-0000-4000-8000-000000000003")
            db.addMessage(conv, "assistant", "Goddag", clientId = "aaaaaaaa-0000-4000-8000-000000000004")
            db.addMessage(conv, "user", "Slet model x", clientId = id)
            val shown = DesktopRetry.restore(db.loadMessages(conv), db.isRigDeleted(conv), now = 7)
            assertEquals(listOf("user", "assistant", "user", "assistant"), shown.map { it.role })
            assertEquals(listOf("aaaaaaaa-0000-4000-8000-000000000003", null, id, null), shown.map { it.clientMessageId })
            assertEquals(DesktopRetry.REOPEN_TEXT, shown.last().text)
            val rows = shown.map { DesktopRetry.Row(it.role, it.text, it.error, it.clientMessageId) }
            assertEquals(DesktopRetry.Target(3, "Slet model x", id), DesktopRetry.target(rows, 3, false, false, false))
            // The retry's store of the message is the same row, not a second one.
            assertTrue(db.addMessage(conv, "user", "Slet model x", clientId = id))
            assertEquals(2, db.loadMessages(conv).count { it.role == "user" })
            // Deleted on the rig: no offer.
            assertTrue(db.bindRig(conv, "rig-a"))
            assertTrue(db.markRigDeleted(conv, "rig-a"))
            assertEquals(false, DesktopRetry.restore(db.loadMessages(conv), db.isRigDeleted(conv), 7).last().error)
        }
    }

    @Test
    fun noOfferWithoutASavedIdOrAfterAnAnswer() {
        val path = Files.createTempFile("modelrig-retry-", ".db").toString()
        DesktopChatDb(path).use { db ->
            val conv = db.newConversation("chat", "m", "t")
            db.addMessage(conv, "user", "Gammel besked")
            assertEquals(false, DesktopRetry.restore(db.loadMessages(conv), false, 7).last().error, "no saved id")
            db.addMessage(conv, "assistant", "Svar")
            assertEquals(2, DesktopRetry.restore(db.loadMessages(conv), false, 7).size, "answered")
        }
    }

    /** The screen: one path for send and retry, the saved id on both routes, errors never history. */
    @Test
    fun theChatScreenRetriesOnTheSendPath() {
        val src = File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText()
        assertTrue(src.contains("fun send(retry: DesktopRetry.Target? = null) {"))
        assertTrue(src.contains("if (retry != null && DesktopRetry.target(retryRows(messages), retry.errorIndex, busy, pendingCard != null, rigDeleted) != retry) return"))
        assertTrue(src.contains("val turnMessageId = retry?.clientMessageId ?: dk.ternedal.modelrig.desktop.net.ConversationClient.newMessageId()"))
        assertEquals(1, Regex("""ConversationClient\.newMessageId\(\)""").findAll(src).count(), "one fresh id, in send only")
        assertTrue(src.contains("val toolUserMessageId = turnMessageId"), "tools")
        assertTrue(src.contains("val userMessageId = turnMessageId"), "chat and document")
        assertTrue(src.contains("messages.add(UiMessage(\"user\", text, clientMessageId = turnMessageId))"))
        assertTrue(src.contains("if (retry != null) messages.removeAt(retry.errorIndex)"))
        assertEquals(2, Regex("""&& !it\.error\b""").findAll(src).count(), "no error bubble as history, on either route")
        assertTrue(src.contains("streaming = false, error = true,"), "a failed tool turn offers it")
        assertTrue(src.contains("streaming = false, error = err != null && cur.text.isEmpty())"), "a failed chat turn offers it")
        assertTrue(src.contains("MessageBubble(m, mediaSource, onRetry = target?.let { t -> { send(t) } })"))
        assertEquals(2, Regex("""restoredMessages\(loaded, """).findAll(src).count(), "startup and open")
        assertEquals(2, Regex("""runCatching \{ db\.isRigDeleted\((latest|id)\) \}\.getOrDefault\(true\)""").findAll(src).count())
    }

    /**
     * Each route's own call sends the turn's id unchanged (lesson of #2650 P2.1a-c): the
     * arguments are read from the code without comments, whole value by whole value, named or
     * positional. Block comments are refused, not guessed.
     */
    @Test
    fun eachRouteSendsTheTurnsOwnId() {
        val send = sendBody(File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText())
        fun statements(name: String) = Regex("""^\s*(?:val\s+|var\s+)?$name\s*=(?!=)\s*(.*?)\s*$""", RegexOption.MULTILINE)
            .findAll(send).map { it.groupValues[1] }.toList()
        assertEquals(listOf("retry?.clientMessageId ?: dk.ternedal.modelrig.desktop.net.ConversationClient.newMessageId()"), statements("turnMessageId"))
        assertEquals(listOf("turnMessageId"), statements("toolUserMessageId"))
        assertEquals(listOf("turnMessageId"), statements("userMessageId"))
        // Tools: the user row and the recorded turn carry the tool id.
        assertEquals("toolUserMessageId", named(only(send, "DesktopToolTurn.run("))["userMessageId"])
        assertEquals("convRef", named(only(send, "DesktopToolTurn.run("))["conversationRef"])
        // Document: the recorded document turn.
        assertEquals("userMessageId", named(only(send, "DesktopRagTurn.run("))["userMessageId"])
        assertEquals("convRef", named(only(send, "DesktopRagTurn.run("))["conversationRef"])
        // Chat (positional: config, conversation, id, ...) and the cloud record (O5).
        assertEquals(listOf("turnConfig", "convRef", "userMessageId"), positional(only(send, "DesktopChatTurn.run(")).take(3))
        assertEquals(listOf("rigConversations", "localIsRig", "ref", "userMessageId"), positional(only(send, "ConversationRecording.recordCloudTurn(")).take(4))
        // Both user rows are stored under the turn's id.
        val stores = callArgs(send, "db.addMessage(id, ")
        assertEquals(listOf("\"user\", text, clientId = toolUserMessageId", "\"user\", text, clientId = userMessageId"), stores.map { it.trim() })
    }

    /** The readers are not fooled by comments, strings or duplicates. */
    @Test
    fun theReadersAreStrict() {
        val code = scan("f(\n  // userMessageId = userMessageId,\n  userMessageId = userMessageId.uppercase(), s = \"a) // \\\" (b\"\n)", 0, false)
        val args = callArgs(code, "f(")
        assertEquals("userMessageId.uppercase()", named(args.single())["userMessageId"])
        assertTrue(runCatching { scan("f(a = b /* , a = c */)", 0, false) }.isFailure, "a block comment is refused")
        assertTrue(runCatching { named("a = b, a = c") }.isFailure, "a name given twice fails")
        assertEquals(listOf("q = 2"), callArgs("s = \"g(q = 1)\"; g(q = 2)", "g("), "a call in a string is not a call")
        assertEquals(listOf("x", "y.z()", "w"), positional("x, y.z(), k = 1, w"))
    }

    private fun sendBody(src: String): String {
        val start = src.indexOf("fun send(retry: DesktopRetry.Target? = null) {")
        assertTrue(start > 0)
        return scan(src, start, toClosingBrace = true)
    }

    /** Comments blanked out, literals kept; block comments refused (Kotlin nests them). */
    private fun scan(src: String, start: Int, toClosingBrace: Boolean): String {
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

    private fun callArgs(src: String, call: String): List<String> {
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

    private fun only(src: String, call: String): String = callArgs(src, call).also { assertEquals(1, it.size, "one $call") }.single()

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
        return parts.map { it.trim() }.filter { it.isNotEmpty() }
    }

    private val namedArg = Regex("""^(\w+)\s*=(?!=)\s*(.*)$""", RegexOption.DOT_MATCHES_ALL)

    private fun named(args: String): Map<String, String> {
        val pairs = split(args).mapNotNull { namedArg.find(it)?.let { m -> m.groupValues[1] to m.groupValues[2].trim() } }
        val names = pairs.map { it.first }
        assertEquals(names.distinct(), names, "a named argument given twice")
        return pairs.toMap()
    }

    private fun positional(args: String): List<String> = split(args).filter { namedArg.find(it) == null }
}
