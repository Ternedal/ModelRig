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
        assertTrue(src.contains("streaming = false, error = said.text.isEmpty(),"), "a failed chat turn offers it")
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

    private fun sql(path: String, vararg statements: String) =
        java.sql.DriverManager.getConnection("jdbc:sqlite:$path").use { c -> c.createStatement().use { st -> statements.forEach { st.executeUpdate(it) } } }

    /** Rev. 2 (P2.2a): a row is split by how it was saved, never by what it says. */
    @Test
    fun anInterruptedReplyIsReopenedWithoutItsStatusLineInTheText() {
        val path = Files.createTempFile("modelrig-retry-", ".db").toString()
        val legit = "Statusbetegnelsen er:\n[afbrudt]"
        val legitOld = "Den gamle linje så sådan ud:\n[afbrudt: Connection reset]"
        val conv = DesktopChatDb(path).use { db ->
            val c = db.newConversation("chat", "m", "t")
            db.addMessage(c, "user", legit, clientId = id)
            db.addMessage(c, "assistant", "Halvt svar", provisional = true)
            db.addMessage(c, "assistant", legitOld, provisional = true)
            db.addMessage(c, "assistant", "Gammelt svar\n[afbrudt: Connection reset]")
            db.addMessage(c, "assistant", legit)
            db.addMessage(c, "assistant", legitOld)
            c
        }
        sql(path, "UPDATE message SET provisional=1 WHERE content LIKE 'Gammelt svar%'") // as saved before this PR
        DesktopChatDb(path).use { db ->
            val shown = DesktopRetry.restore(db.loadMessages(conv), false, 7)
            assertEquals(listOf(legit, "Halvt svar", legitOld, "Gammelt svar", legit, legitOld), shown.map { it.text })
            assertEquals(listOf(null, "[afbrudt]", "[afbrudt]", "[afbrudt: Connection reset]", null, null), shown.map { it.note })
            val md = db.conversationAsMarkdown(conv)
            assertTrue("Halvt svar\n[afbrudt]\n" in md && "Gammelt svar\n[afbrudt: Connection reset]\n" in md, md)
        }
    }

    /** P2.1, N5: only the named message in the named conversation is marked, and nothing in a read-only one. */
    @Test
    fun aMessageMarkedNotRepeatableIsNeverOffered() {
        DesktopChatDb(":memory:").use { db ->
            fun offered(c: Long) = DesktopRetry.restore(db.loadMessages(c), false, 7).last().error
            val conv = db.newConversation("tools", "m", "t")
            val other = db.newConversation("tools", "m", "t2")
            val first = "aaaaaaaa-0000-4000-8000-000000000009"
            db.addMessage(conv, "user", "Hej", clientId = first)
            db.addMessage(conv, "user", "Slet model x", clientId = id)
            db.addMessage(other, "user", "Slet model x", clientId = id)
            assertTrue(offered(conv) && offered(other))
            assertTrue(db.markNotRepeatable(conv, id))
            assertEquals(listOf(true, false), db.loadMessages(conv).map { it.repeatable })
            assertEquals(false, offered(conv))
            assertTrue(offered(other), "the same id in another conversation")
            // Storing it again does not make it repeatable.
            assertTrue(db.addMessage(conv, "user", "Slet model x", clientId = id))
            assertEquals(false, offered(conv))
            assertEquals(false, db.markNotRepeatable(conv, "aaaaaaaa-0000-4000-8000-000000000010"), "no such row")
            assertTrue(db.bindRig(other, "rig-a") && db.markRigDeleted(other, "rig-a"))
            assertEquals(false, db.markNotRepeatable(other, id), "read-only")
            assertEquals(listOf(true), db.loadMessages(other).map { it.repeatable }, "unchanged")
        }
    }

    /**
     * Rev. 2 (P2.1a): a database from before the mark. Its messages have ids, whichever route
     * they took and whether the rig recorded them or not: kept and shown, never offered.
     */
    @Test
    fun aMessageFromBeforeTheMarkIsNeverOffered() {
        val path = Files.createTempFile("modelrig-retry-", ".db").toString()
        val chatId = "aaaaaaaa-0000-4000-8000-000000000011"
        val conv = DesktopChatDb(path).use { db ->
            val c = db.newConversation("chat", "m", "t")
            db.addMessage(c, "user", "Hej", clientId = chatId)
            db.addMessage(c, "assistant", "Goddag")
            db.addMessage(c, "user", "Slet model x", clientId = id)
            c
        }
        sql(path, "ALTER TABLE message DROP COLUMN repeatable")
        DesktopChatDb(path).use { db ->
            val shown = DesktopRetry.restore(db.loadMessages(conv), false, 7)
            assertEquals(listOf("Hej", "Goddag", "Slet model x"), shown.map { it.text }, "kept, and no offer")
            assertEquals(listOf(chatId, null, id), db.loadMessages(conv).map { it.clientId }, "the ids stay for the sync")
            // A message sent from now on is offered as usual.
            db.addMessage(conv, "user", "Ny", clientId = "aaaaaaaa-0000-4000-8000-000000000012")
            assertTrue(DesktopRetry.restore(db.loadMessages(conv), false, 7).last().error)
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

    /** P2.1 on #2679: what follows a save runs whatever the save did, and the failure is given back. */
    @Test
    fun aReplyThatCannotBeStoredDoesNotStopTheTurn() {
        val order = mutableListOf<String>()
        val refused = saveReply(save = { order += "save"; requireSaved(false) { true } }, afterwards = { order += "route" })
        assertEquals("beskeden kunne ikke skrives i databasen", refused?.message)
        val broken = saveReply(save = { error("disk") }, afterwards = { order += "route" })
        assertEquals("disk", broken?.message)
        assertNull(saveReply(save = {}, afterwards = { order += "route" }))
        assertEquals(listOf("save", "route", "route", "route"), order)
        // The chat turn: the failure is shown, and the rig's record of a cloud answer (O5) follows unconditionally.
        val lines = sendBody(File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText()).lines().map { it.trim() }.filter { it.isNotEmpty() && !it.startsWith("//") }
        val shown = lines.indexOf("if (notSaved != null) endTurnAfterFailure(assistantIdx, notSaved)")
        assertEquals("val notSaved = withContext(Dispatchers.IO) {", lines.subList(0, shown).last { it.startsWith("val notSaved") })
        assertEquals("if (err == null && !useRag && answeredSource == ChatResult.Source.CLOUD) {", lines[shown + 1])
    }

    /**
     * Rev. 4 (P2.3a): every update a turn launches for its bubble runs only while the turn is
     * open, and the turn is ended first thing after its request, before anything reads the answer.
     */
    @Test
    fun everyLaunchedUpdateBelongsToItsTurn() {
        val send = sendBody(File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText())
        val launched = send.split("scope.launch {").drop(1).map { it.trim().lines().first().trim() }
        assertEquals(2, launched.count { it.startsWith("try {") }, "the two turns: $launched")
        assertEquals(3, launched.count { it == "streamed.whileOpen(::publish) }" }, "sources and both deltas: $launched")
        assertEquals(1, launched.count { it.startsWith("streamed.whileOpen { messages[assistantIdx] = ") })
        assertEquals(1, launched.count { it.startsWith("toolTurn.whileOpen { messages[assistantIdxT] = ") })
        assertEquals(1, launched.count { it == "if (convId == cid) rigDeleted = true }" })
        assertEquals(8, launched.size, "nothing else is launched: $launched")
        val lines = send.lines().map { it.trim() }.filter { it.isNotEmpty() && !it.startsWith("//") }
        assertEquals(listOf("}.exceptionOrNull()", "}", "val said = streamed.end()", "publish(said)"),
            lines.subList(lines.indexOf("val said = streamed.end()") - 2, lines.indexOf("val said = streamed.end()") + 2))
        assertTrue(lines.indexOf("toolTurn.end()") in 0 until lines.indexOf("res.onSuccess { turn ->"))
        // What is saved and judged empty is the turn's own answer.
        assertTrue("val finalText = said.text" in lines && "if (said.text.isNotEmpty()) {" in lines)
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
