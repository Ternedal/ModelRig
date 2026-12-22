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
        assertEquals(DesktopRetry.Target(1, 1, "Hej", id), DesktopRetry.target(1, listOf(user(), failed), 1, false, false, false))
    }

    @Test
    fun noRetryWhereItCouldNotBeSafe() {
        val rows = listOf(user(), failed)
        assertNull(DesktopRetry.target(1, rows, 1, busy = true, cardOpen = false, rigDeleted = false), "a turn runs")
        assertNull(DesktopRetry.target(1, rows, 1, busy = false, cardOpen = true, rigDeleted = false), "a card waits")
        assertNull(DesktopRetry.target(1, rows, 1, busy = false, cardOpen = false, rigDeleted = true), "read-only")
        assertNull(DesktopRetry.target(1, listOf(user(), failed, user(), answer), 1, false, false, false), "not the last bubble")
        assertNull(DesktopRetry.target(1, listOf(user(), answer), 1, false, false, false), "not an error")
        assertNull(DesktopRetry.target(1, listOf(answer, failed), 1, false, false, false), "no message before it")
        assertNull(DesktopRetry.target(1, listOf(user(null), failed), 1, false, false, false), "no saved id")
        assertNull(DesktopRetry.target(1, listOf(user("not-a-uuid"), failed), 1, false, false, false), "no valid id")
        assertNull(DesktopRetry.target(null, rows, 1, false, false, false), "no conversation")
        assertNull(DesktopRetry.target(1, listOf(failed), 0, false, false, false))
        assertNull(DesktopRetry.target(1, listOf(user(), failed), 5, false, false, false))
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
            assertEquals(DesktopRetry.Target(1, 3, "Slet model x", id), DesktopRetry.target(1, rows, 3, false, false, false))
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
        assertTrue(src.contains("if (retry != null && DesktopRetry.target(convId, retryRows(messages), retry.errorIndex, busy, pendingCard != null, rigDeleted) != retry) return"))
        assertTrue(src.contains("val turnMessageId = retry?.clientMessageId ?: dk.ternedal.modelrig.desktop.net.ConversationClient.newMessageId()"))
        assertEquals(1, Regex("""ConversationClient\.newMessageId\(\)""").findAll(src).count(), "one fresh id, in send only")
        assertTrue(src.contains("val toolUserMessageId = turnMessageId"), "tools")
        assertTrue(src.contains("val userMessageId = turnMessageId"), "chat and document")
        assertTrue(src.contains("messages.add(UiMessage(\"user\", text, clientMessageId = turnMessageId))"))
        assertTrue(src.contains("if (retry != null) messages.removeAt(retry.errorIndex)"))
        assertEquals(2, Regex("""&& !it\.error\b""").findAll(src).count(), "no error bubble as history, on either route")
        assertTrue(src.contains("streaming = false, error = true,"), "a failed tool turn offers it")
        assertTrue(src.contains("streaming = false, error = cur.text.isEmpty(),"), "a failed chat turn offers it")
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
        assertEquals("retry != null", named(only(send, "DesktopToolTurn.run("))["retry"])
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

    /** Rev. 1 (P2.2): an interrupted reply's text and this pc's line about it come back apart. */
    @Test
    fun anInterruptedReplyIsReopenedWithoutItsStatusLineInTheText() {
        DesktopChatDb(":memory:").use { db ->
            val conv = db.newConversation("chat", "m", "t")
            db.addMessage(conv, "user", "Citat:\n[afbrudt]", clientId = id)
            db.addMessage(conv, "assistant", "Halvt svar", provisional = true)
            db.addMessage(conv, "assistant", "Gammelt svar\n[afbrudt: Connection reset]") // saved before rev. 1
            db.addMessage(conv, "assistant", "Helt svar")
            val shown = DesktopRetry.restore(db.loadMessages(conv), false, 7)
            assertEquals(listOf("Citat:\n[afbrudt]", "Halvt svar", "Gammelt svar", "Helt svar"), shown.map { it.text })
            assertEquals(listOf(null, "[afbrudt]", "[afbrudt: Connection reset]", null), shown.map { it.note })
            val md = db.conversationAsMarkdown(conv)
            assertTrue("Halvt svar\n[afbrudt]\n" in md && "Gammelt svar\n[afbrudt: Connection reset]\n" in md, md)
        }
    }

    /** Rev. 1 (P2.1): the id an unrecorded tool turn gave up is gone for good; other rows keep theirs. */
    @Test
    fun aForgottenIdIsNeverOffered() {
        DesktopChatDb(":memory:").use { db ->
            val conv = db.newConversation("tools", "m", "t")
            val first = "aaaaaaaa-0000-4000-8000-000000000009"
            db.addMessage(conv, "user", "Hej", clientId = first)
            db.addMessage(conv, "user", "Slet model x", clientId = id)
            assertTrue(db.forgetClientId(conv, id))
            assertEquals(listOf(first, null), db.loadMessages(conv).map { it.clientId })
            assertEquals(false, DesktopRetry.restore(db.loadMessages(conv), false, 7).last().error)
            assertEquals(false, db.forgetClientId(conv, id), "no such row")
        }
    }

    /** Every bubble that only says a turn failed is an error bubble: never history, and retried where it can be. */
    @Test
    fun everyFailureLineIsAnErrorBubble() {
        val src = File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText()
        val end = SourceReader.block(src, "fun endTurnAfterFailure(bubble: Int?, e: Exception) {")
        assertEquals("cur.error || cur.text.isEmpty()", SourceReader.named(SourceReader.only(end, "cur.copy("))["error"])
        assertEquals("true", SourceReader.named(SourceReader.only(end, "UiMessage("))["error"])
        val refusals = SourceReader.calls(sendBody(src), "UiMessage(").filter { "refusalText(result)" in it }
        assertEquals(2, refusals.size, "a refused retry and a refused new message")
        refusals.forEach { assertEquals("true", SourceReader.named(it)["error"], it) }
    }

    /** The shared readers are not fooled by comments, strings or duplicates. */
    @Test
    fun theReadersAreStrict() {
        val R = SourceReader
        val code = R.scan("f(\n  // userMessageId = userMessageId,\n  userMessageId = userMessageId.uppercase(), s = \"a) // \\\" (b\"\n)", 0, false)
        val args = R.calls(code, "f(")
        assertEquals("userMessageId.uppercase()", R.named(args.single())["userMessageId"])
        assertTrue(runCatching { R.scan("f(a = b /* , a = c */)", 0, false) }.isFailure, "a block comment is refused")
        assertTrue(runCatching { R.named("a = b, a = c") }.isFailure, "a name given twice fails")
        assertEquals(listOf("q = 2"), R.calls("s = \"g(q = 1)\"; g(q = 2)", "g("), "a call in a string is not a call")
        assertEquals(listOf("x", "y.z()", "w"), R.positional("x, y.z(), k = 1, w"))
    }

    private fun sendBody(src: String): String = SourceReader.block(src, "fun send(retry: DesktopRetry.Target? = null) {")
    private fun callArgs(src: String, call: String) = SourceReader.calls(src, call)
    private fun only(src: String, call: String) = SourceReader.only(src, call)
    private fun named(args: String) = SourceReader.named(args)
    private fun positional(args: String) = SourceReader.positional(args)
}
