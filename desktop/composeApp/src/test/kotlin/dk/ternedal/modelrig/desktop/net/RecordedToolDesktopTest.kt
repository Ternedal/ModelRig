package dk.ternedal.modelrig.desktop.net

import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.CARD_ANSWERED_TEXT
import dk.ternedal.modelrig.desktop.ConversationRecording.Binding
import dk.ternedal.modelrig.desktop.ConversationSync
import dk.ternedal.modelrig.desktop.DesktopToolSave
import dk.ternedal.modelrig.desktop.DesktopToolTurn
import dk.ternedal.modelrig.desktop.chatCardFailure
import java.net.InetSocketAddress
import java.util.Collections
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * U1-S3f-2 (desktop): the rig records the desktop's tool turn with the rules the Android slice
 * was accepted with (#2649): the binding before and after the preflight, O6 as source "tools",
 * the headers with the body unchanged, typed answers, a rig that does not record the turn
 * showing no answer, the card confirmed with the turn's headers, the rig's card refusals
 * classified, and the reply id only for the rig's answer.
 */
class RecordedToolDesktopTest {
    private val conv = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    private val idA = "11111111-2222-4333-8444-555555555555"
    private val card = "99999999-8888-4777-8666-555555555555"
    private val keyA = ConversationSync.rigKey("t")!!
    private val gone = """{"error":"conversation deleted"}"""

    private class Seen(val method: String, val path: String, val headers: Map<String, String>, val body: String)

    private class Rig(
        var probe: Int = 200,
        var tools: () -> Triple<Int, String, String?> = { Triple(200, "", "1") },
        var confirm: () -> Pair<Int, String> = { 200 to """{"status":"executed","answer":"Slettet."}""" },
        var onCreate: () -> Unit = {},
        var onProbe: () -> Unit = {},
    ) : AutoCloseable {
        val seen: MutableList<Seen> = Collections.synchronizedList(mutableListOf())
        private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/") { ex ->
                val body = ex.requestBody.readAllBytes().toString(Charsets.UTF_8)
                val path = ex.requestURI.toString()
                seen.add(Seen(ex.requestMethod, path, ex.requestHeaders.entries.associate { it.key.lowercase() to it.value.first() }, body))
                val answer: Triple<Int, String, String?> = when {
                    ex.requestMethod == "GET" && path.startsWith("/api/v1/conversations?") -> {
                        onProbe()
                        Triple(probe, """{"conversations":[],"has_more":false,"next_cursor":""}""", null)
                    }
                    ex.requestMethod == "PUT" -> {
                        onCreate()
                        Triple(201, "{}", null)
                    }
                    path == "/api/v1/tools/chat/stream" -> tools()
                    path == "/api/v1/tools/confirm" -> {
                        val c = confirm()
                        Triple(c.first, c.second, null)
                    }
                    else -> Triple(404, "", null)
                }
                val (status, out, seq) = answer
                seq?.let { ex.responseHeaders.add("X-Kaliv-Conversation-User-Seq", it) }
                val bytes = out.toByteArray()
                ex.sendResponseHeaders(status, if (bytes.isEmpty()) -1 else bytes.size.toLong())
                if (bytes.isNotEmpty()) ex.responseBody.use { it.write(bytes) } else ex.close()
            }
            start()
        }
        val base get() = "http://127.0.0.1:${server.address.port}"
        fun toolRequests() = seen.filter { it.path == "/api/v1/tools/chat/stream" }
        fun confirmRequests() = seen.filter { it.path == "/api/v1/tools/confirm" }
        fun creates() = seen.filter { it.method == "PUT" }
        override fun close() = server.stop(0)
    }

    private fun answered(text: String) = """{"phase":"thinking"}""" + "\n" + """{"result":{"status":"answered","answer":"$text"}}""" + "\n"
    private fun parked() = """{"phase":"thinking"}""" + "\n" +
        """{"result":{"status":"confirmation_required","confirmation_id":"$card","summary":"Slet model x"}}""" + "\n"

    private var lastRecord: RecordedTurn? = null

    private fun turn(
        rig: Rig,
        binding: () -> Binding = { Binding.Unbound },
        stillWritable: () -> Boolean = { true },
        bind: () -> Boolean = { true },
        retry: Boolean = false,
        markNotRepeatable: () -> Boolean = { true },
        undoMark: () -> Boolean = { true },
    ): ToolTurn = DesktopToolTurn.run(
        "Tænd lampen", "qwen", stillWritable = stillWritable,
        conversations = ConversationClient(rig.base, "t"), localIsRig = true,
        conversationRef = conv, userMessageId = idA, rigKey = keyA, binding = binding, bind = bind,
        retry = retry, markNotRepeatable = markNotRepeatable, undoMark = undoMark,
    ) { record ->
        lastRecord = record
        ToolsClient(rig.base, "t").toolsChatStream("Tænd lampen", "qwen", emptyList(), null, record = record)
    }

    private fun refused(reason: String, block: () -> Unit) {
        val e = assertFailsWith<ConversationTurnRefusedException> { block() }
        assertEquals(reason, e.reason)
    }

    @Test
    fun aToolTurnIsRecordedWithTheSameBody() = Rig(tools = { Triple(200, answered("Lampen er tændt."), "1") }).use { rig ->
        assertEquals("Lampen er tændt.", turn(rig).answer)
        val sent = rig.toolRequests().single()
        assertEquals(conv, sent.headers["x-kaliv-conversation-id"])
        assertEquals(idA, sent.headers["x-kaliv-client-message-id"])
        assertTrue(rig.creates().single().body.contains("\"source\":\"tools\""))
        assertEquals(RecordedTurn(conv, idA), lastRecord)
        // The rig keeps no conversations: unrecorded, the same body, no headers.
        rig.probe = 404
        rig.tools = { Triple(200, answered("Lampen er tændt."), null) }
        assertEquals("Lampen er tændt.", turn(rig).answer)
        val plain = rig.toolRequests().last()
        assertNull(plain.headers["x-kaliv-conversation-id"])
        assertNull(lastRecord)
        assertEquals(sent.body, plain.body)
    }

    @Test
    fun theRigsAnswersAreTypedAndAnUnrecordedTurnIsNotShown() = Rig().use { rig ->
        rig.tools = { Triple(200, answered("Ja"), null) }
        refused(ConversationTurnRefusedException.NOT_RECORDED) { turn(rig) }
        val cases = listOf(
            Triple(409, """{"reason":"turn_already_recorded"}""", ConversationTurnRefusedException.ALREADY_RECORDED),
            Triple(409, """{"reason":"turn_in_progress"}""", ConversationTurnRefusedException.IN_PROGRESS),
            Triple(409, """{"reason":"confirmation_in_progress"}""", ConversationTurnRefusedException.CONFIRMING),
            Triple(400, """{"reason":"unrecordable_turn"}""", ConversationTurnRefusedException.UNRECORDABLE),
            Triple(503, "{}", ConversationTurnRefusedException.STORE_UNAVAILABLE),
            Triple(502, "{}", ConversationTurnRefusedException.UNCERTAIN),
        )
        for ((status, body, reason) in cases) {
            rig.tools = { Triple(status, body, null) }
            refused(reason) { turn(rig) }
        }
        rig.tools = { Triple(410, gone, null) }
        assertTrue(assertFailsWith<ConversationGoneException> { turn(rig) }.fromRig)
        // A stream without its result: unknown fate. An error line keeps its own text.
        rig.tools = { Triple(200, """{"phase":"thinking"}""" + "\n", "1") }
        refused(ConversationTurnRefusedException.UNCERTAIN) { turn(rig) }
        rig.tools = { Triple(200, """{"phase":"thinking"}""" + "\n" + """{"error":"boom"}""" + "\n", "1") }
        val e = assertFailsWith<RuntimeException> { turn(rig) }
        assertFalse(e is ConversationTurnRefusedException, "an error line is not typed as uncertain")
    }

    @Test
    fun theBindingAndThePreflightComeBeforeTheTurn() = Rig(tools = { Triple(200, answered("x"), "1") }).use { rig ->
        assertFailsWith<ConversationGoneException> { turn(rig, stillWritable = { false }) }
        refused(ConversationTurnRefusedException.OTHER_RIG) { turn(rig, binding = { Binding.Bound("rig-b") }) }
        refused(ConversationTurnRefusedException.OTHER_RIG) { turn(rig, bind = { false }) }
        // Marked deleted while the preflight ran: the mark is read again after it.
        var writable = true
        rig.onCreate = { writable = false }
        assertFailsWith<ConversationGoneException> { turn(rig, stillWritable = { writable }) }
        assertTrue(rig.toolRequests().isEmpty(), "no turn was sent")
    }

    @Test
    fun aParkedTurnsCardIsConfirmedWithItsHeaders() = Rig(tools = { Triple(200, parked(), "1") }).use { rig ->
        assertEquals("confirmation_required", turn(rig).status)
        val record = lastRecord!!
        val client = ToolsClient(rig.base, "t")
        assertEquals("Slettet.", client.toolsConfirm(card, approve = true, record = record).answer)
        val sent = rig.confirmRequests().single()
        assertEquals(conv, sent.headers["x-kaliv-conversation-id"])
        assertEquals(idA, sent.headers["x-kaliv-client-message-id"])
        client.toolsConfirm(card, approve = false)
        assertNull(rig.confirmRequests().last().headers["x-kaliv-conversation-id"])
    }

    @Test
    fun theRigsCardRefusalsAreTypedClassifiedAndTheWorkersKeepTheirStatus() = Rig().use { rig ->
        val client = ToolsClient(rig.base, "t")
        val record = RecordedTurn(conv, idA)
        val typed = listOf(
            Triple(409, """{"reason":"confirmation_not_bound"}""", ConversationTurnRefusedException.CARD_NOT_BOUND),
            Triple(409, """{"reason":"turn_already_recorded"}""", ConversationTurnRefusedException.ALREADY_RECORDED),
            Triple(409, """{"reason":"turn_in_progress"}""", ConversationTurnRefusedException.IN_PROGRESS),
            Triple(409, """{"reason":"confirmation_in_progress"}""", ConversationTurnRefusedException.CONFIRMING),
            Triple(409, """{"reason":"confirmation_bound_to_turn"}""", ConversationTurnRefusedException.CARD_BOUND_TO_TURN),
            Triple(503, """{"reason":"confirmation_capacity"}""", ConversationTurnRefusedException.CARD_UNAVAILABLE),
            Triple(503, """{"reason":"confirmation_unverifiable"}""", ConversationTurnRefusedException.CARD_UNAVAILABLE),
            Triple(400, """{"reason":"unrecordable_turn"}""", ConversationTurnRefusedException.UNRECORDABLE),
        )
        for ((status, body, reason) in typed) {
            rig.confirm = { status to body }
            refused(reason) { client.toolsConfirm(card, approve = true, record = record) }
        }
        rig.confirm = { 410 to gone }
        assertTrue(assertFailsWith<ConversationGoneException> { client.toolsConfirm(card, true, record) }.fromRig)
        for (status in listOf(410, 409, 503)) {
            rig.confirm = { status to """{"detail":"x"}""" }
            val e = assertFailsWith<ToolsException> { client.toolsConfirm(card, true, record) }
            assertEquals(status, e.status)
        }
        // What the card does with them.
        val R = ConversationTurnRefusedException
        for (busy in listOf(R.IN_PROGRESS, R.CONFIRMING, R.CARD_UNAVAILABLE, R.STORE_UNAVAILABLE)) {
            assertTrue(chatCardFailure(ConversationTurnRefusedException(busy), emptyList()).keepCard, busy)
        }
        assertEquals(CARD_ANSWERED_TEXT, chatCardFailure(ConversationTurnRefusedException(R.ALREADY_RECORDED), emptyList()).message)
        assertEquals(ConversationGoneException.TEXT, chatCardFailure(ConversationGoneException(), emptyList()).message)
        val noLonger = chatCardFailure(ToolsException("x", 409), emptyList()).message
        for (gone in listOf(R.CARD_NOT_BOUND, R.CARD_BOUND_TO_TURN, R.UNRECORDABLE)) {
            val f = chatCardFailure(ConversationTurnRefusedException(gone), emptyList())
            assertFalse(f.keepCard, gone)
            assertEquals(noLonger, f.message, gone)
        }
    }

    @Test
    fun theReplyIdIsOnlyForTheRigsAnswer() {
        val reply = ConversationClient.replyMessageId(idA)
        assertEquals(DesktopToolSave.Plan("Svar", reply, "Linje"), DesktopToolSave.plan("Svar\n\nLinje", true, "Svar", "Linje", reply))
        assertEquals(DesktopToolSave.Plan("Svar", reply, null), DesktopToolSave.plan("Svar", true, "Svar", null, reply))
        assertEquals(DesktopToolSave.Plan("Svar\n\nLinje", null, null), DesktopToolSave.plan("Svar\n\nLinje", false, "Svar", "Linje", reply))
        // A blank answer: the rig records none, so nothing takes its id.
        assertEquals(DesktopToolSave.Plan("Udført.", null, null), DesktopToolSave.plan("Udført.", true, "", null, reply))
    }

    // ---- #2663 rev. 1 ---------------------------------------------------------------------

    private val rec = RecordedTurn("aaaaaaaa-0000-4000-8000-000000000001", "bbbbbbbb-0000-4000-8000-000000000002")

    /**
     * P2.3: the card chain carries the turn's record from the first card, through a chained card,
     * to the final answer, which is saved under the turn's reply id with the refusal line as a
     * note; the chain lets go of the record then. A released card drops it.
     */
    @Test
    fun aRecordedCardChainEndsUnderTheTurnsReplyId() {
        val chain = dk.ternedal.modelrig.desktop.DesktopCardChain()
        chain.park(rec)
        assertEquals(rec, chain.record, "the first card is confirmed with the turn's record")
        assertEquals(null, chain.answered(anotherCard = true), "a chained card keeps the record")
        assertEquals(rec, chain.record, "and is confirmed with it")
        val final = chain.answered(anotherCard = false)
        assertEquals(rec, final, "the final answer takes the record")
        assertEquals(null, chain.record, "and the chain lets go of it")
        val plan = dk.ternedal.modelrig.desktop.DesktopCardChain.finalPlan(final, shown = "Udført.\n\nLinje", answer = "Udført.", followUp = "Linje")
        assertEquals(DesktopToolSave.Plan("Udført.", ConversationClient.replyMessageId(rec.clientMessageId), "Linje"), plan)
        // Saved on the real database: the rig's answer under the reply id, the line a note without one.
        val path = java.nio.file.Files.createTempFile("modelrig-chain-", ".db").toString()
        dk.ternedal.modelrig.desktop.data.DesktopChatDb(path).use { db ->
            val conv = db.newConversation("tools", "m", "t")
            dk.ternedal.modelrig.desktop.requireSaved(db.addReplyAndNote(conv, plan.replyText, "", plan.replyId, false, plan.note)) { true }
        }
        java.sql.DriverManager.getConnection("jdbc:sqlite:$path").use { c ->
            val rows = c.prepareStatement("SELECT content, client_id FROM message WHERE role='assistant' ORDER BY id").use { ps ->
                ps.executeQuery().use { rs -> generateSequence { if (rs.next()) rs.getString(1) to rs.getString(2) else null }.toList() }
            }
            assertEquals(listOf("Udført." to ConversationClient.replyMessageId(rec.clientMessageId), "Linje" to null), rows)
        }
        // An unrecorded chain saves the shown words without an id; a released card drops the record.
        val plain = dk.ternedal.modelrig.desktop.DesktopCardChain()
        plain.park(null)
        assertEquals(DesktopToolSave.Plan("Udført.", null, null),
            dk.ternedal.modelrig.desktop.DesktopCardChain.finalPlan(plain.answered(false), "Udført.", "Udført.", null))
        val released = dk.ternedal.modelrig.desktop.DesktopCardChain()
        released.park(rec)
        released.release()
        assertEquals(null, released.record)
        assertEquals(null, released.answered(false))
    }

    /** P2.2: a save that wrote nothing fails the turn's save; it is not a silent success. */
    @Test
    fun aRefusedSaveIsAFailure() {
        dk.ternedal.modelrig.desktop.requireSaved(true) { error("not asked") }
        assertFailsWith<dk.ternedal.modelrig.desktop.LocalSaveRefused> { dk.ternedal.modelrig.desktop.requireSaved(false) { true } }
        val path = java.nio.file.Files.createTempFile("modelrig-refused-", ".db").toString()
        dk.ternedal.modelrig.desktop.data.DesktopChatDb(path).use { db ->
            val conv = db.newConversation("tools", "m", "t")
            assertTrue(db.bindRig(conv, "rig-a"))
            assertTrue(db.markRigDeleted(conv, "rig-a"))
            // Read-only: the write answers false, and requireSaved turns that into a failure.
            assertFailsWith<dk.ternedal.modelrig.desktop.LocalSaveRefused> {
                dk.ternedal.modelrig.desktop.requireSaved(db.addReplyAndNote(conv, "Svar", "", null, false, "Linje")) { db.takesMessages(conv) }
            }.also { assertTrue("skrivebeskyttet" in it.message.orEmpty(), it.message) }
            assertEquals(0, db.loadMessages(conv).size)
            // P2.2 on #2679: a write the database dropped is not the conversation's doing.
            val open = db.newConversation("tools", "m", "t2")
            java.sql.DriverManager.getConnection("jdbc:sqlite:$path").use { c -> c.createStatement().use {
                it.executeUpdate("CREATE TRIGGER dropped BEFORE INSERT ON message BEGIN SELECT RAISE(IGNORE); END")
            } }
            assertFailsWith<dk.ternedal.modelrig.desktop.LocalSaveRefused> {
                dk.ternedal.modelrig.desktop.requireSaved(db.addReplyAndNote(open, "Svar", "", null, false, null)) { db.takesMessages(open) }
            }.also { assertEquals("beskeden kunne ikke skrives i databasen", it.message) }
            assertEquals(listOf(false, true, false), listOf(conv, open, 999L).map { db.takesMessages(it) })
        }
    }

    /** P2.1: only the rig's own 410, confirmed on the given rig, marks; nothing else does. */
    @Test
    fun onlyAConfirmedRigDeletionIsMarked() {
        val marks = mutableListOf<String>()
        fun mark(err: Throwable?, ref: String? = "r", key: String? = "rig-a", confirmed: Boolean = true, confirmThrows: Boolean = false, markOk: Boolean = true) =
            dk.ternedal.modelrig.desktop.DesktopConfirmedDeletion.mark(err, ref, key,
                confirm = { if (confirmThrows) error("net") else confirmed },
                mark = { k -> marks += k; markOk })
        assertTrue(mark(ConversationGoneException(fromRig = true)))
        assertEquals(listOf("rig-a"), marks)
        marks.clear()
        assertFalse(mark(ConversationGoneException(fromRig = false)), "not the rig's")
        assertFalse(mark(ToolsException("expired", 410)), "a worker's 410: an expired card")
        assertFalse(mark(null), "no error")
        assertFalse(mark(ConversationGoneException(fromRig = true), ref = null), "no record: no ref")
        assertFalse(mark(ConversationGoneException(fromRig = true), key = null), "not on a rig")
        assertFalse(mark(ConversationGoneException(fromRig = true), confirmed = false), "not confirmed")
        assertFalse(mark(ConversationGoneException(fromRig = true), confirmThrows = true), "the read failed")
        assertEquals(emptyList(), marks)
        assertFalse(mark(ConversationGoneException(fromRig = true), markOk = false), "the mark refused")
    }

    /** P2.4: a tool turn outside the rig's own route is refused before anything is sent. */
    @Test
    fun aToolTurnNeedsTheRigsRoute() {
        var called = false
        assertFailsWith<dk.ternedal.modelrig.desktop.ToolsNeedRigException> {
            DesktopToolTurn.run("Tænd lampen", "qwen", stillWritable = { true }, localIsRig = false) { called = true }
        }
        assertFalse(called, "nothing was sent")
        // #2668 rev. 1: the chat shows the sentence itself, not the general one for unknown errors.
        listOf(dk.ternedal.modelrig.desktop.ToolsNeedRigException(), dk.ternedal.modelrig.desktop.ToolsRigUnreachableException(),
            dk.ternedal.modelrig.desktop.ToolRetryNeedsRecordException(), dk.ternedal.modelrig.desktop.ToolTurnNotMarkedException()).forEach {
            assertEquals(it.message, dk.ternedal.modelrig.desktop.ChatErrorText.of(it) { "ukendt" })
        }
        // On the rig's route, a rig that keeps no conversations still answers, unrecorded (O6).
        var record: RecordedTurn? = rec
        DesktopToolTurn.run("Tænd lampen", "qwen", stillWritable = { true }, localIsRig = true) { record = it }
        assertEquals(null, record)
    }

    /** #2668 rev. 1 (P2.1): only a recorded tool turn is protected against running twice. */
    @Test
    fun anUnrecordedToolTurnIsNeverSentTwice() = Rig(tools = { Triple(200, answered("Ja."), "1") }).use { rig ->
        val order = mutableListOf<String>()
        // A recorded turn keeps its id, a retry of it included.
        turn(rig, markNotRepeatable = { order += "forget"; true })
        turn(rig, retry = true, markNotRepeatable = { order += "forget"; true })
        assertEquals(emptyList(), order)
        assertEquals(2, rig.toolRequests().size)
        for (probe in listOf(404, 503, 401)) {
            rig.probe = probe
            val before = rig.toolRequests().size
            // A retry without a record is not sent.
            assertFailsWith<dk.ternedal.modelrig.desktop.ToolRetryNeedsRecordException> { turn(rig, retry = true) }
            // A first turn whose id cannot be given up is not sent either.
            assertFailsWith<dk.ternedal.modelrig.desktop.ToolTurnNotMarkedException> { turn(rig, markNotRepeatable = { false }) }
            assertEquals(before, rig.toolRequests().size, "nothing was sent ($probe)")
            // Otherwise it runs unrecorded (O6), its id given up before the request.
            var sentWhenForgotten = -1
            turn(rig, markNotRepeatable = { sentWhenForgotten = rig.toolRequests().size; true })
            assertEquals(before, sentWhenForgotten, "the id goes before the request ($probe)")
            assertEquals(before + 1, rig.toolRequests().size)
        }
    }

    /**
     * #2668 rev. 2 (P2.1b): a sync that marks the conversation deleted, or binds it to another rig,
     * during the probe or while the turn is marked: nothing is sent. One probe decides.
     */
    @Test
    fun aConversationThatChangesDuringAnUnrecordedPreflightIsNotSent() = Rig(tools = { Triple(200, answered("Ja."), null) }).use { rig ->
        rig.probe = 404
        for (during in listOf("probe", "mark")) {
            var writable = true
            rig.onProbe = { if (during == "probe") writable = false }
            assertFailsWith<ConversationGoneException> {
                turn(rig, stillWritable = { writable }, markNotRepeatable = { if (during == "mark") writable = false; true })
            }
            var binding: Binding = Binding.Unbound
            rig.onProbe = { if (during == "probe") binding = Binding.Bound("rig-b") }
            refused(ConversationTurnRefusedException.OTHER_RIG) {
                turn(rig, binding = { binding }, markNotRepeatable = { if (during == "mark") binding = Binding.Bound("rig-b"); true })
            }
        }
        assertEquals(0, rig.toolRequests().size)
        // A read-only conversation that refuses the mark is reported as deleted.
        rig.onProbe = {}
        var gone = false
        assertFailsWith<ConversationGoneException> { turn(rig, stillWritable = { !gone }, markNotRepeatable = { gone = true; false }) }
        assertEquals(0, rig.toolRequests().size)
        // N4: one probe per turn.
        val before = rig.seen.count { it.method == "GET" }
        turn(rig)
        assertEquals(before + 1, rig.seen.count { it.method == "GET" })
        assertEquals(1, rig.toolRequests().size)
    }

    /**
     * P2.1 on #2685: a read that fails after the mark was set, on the binding or the deletion.
     * Nothing was sent, so the mark is taken back; if it cannot be, the text does not offer a retry.
     * A refusal that was read keeps the mark, and so does a request that was sent.
     */
    @Test
    fun aReadThatFailsAfterTheMarkTakesTheMarkBack() = Rig(tools = { Triple(500, "{}", null) }).use { rig ->
        rig.probe = 404
        val unreadable = dk.ternedal.modelrig.desktop.ConversationUnreadableException
        for (broken in listOf("binding", "deletion")) for (undoWorks in listOf(true, false)) {
            var marked = false
            val e = assertFailsWith<dk.ternedal.modelrig.desktop.ConversationUnreadableException>("$broken $undoWorks") {
                turn(rig, binding = { if (marked && broken == "binding") error("disk") else Binding.Unbound },
                    stillWritable = { dk.ternedal.modelrig.desktop.writableOrUnreadable { if (marked && broken == "deletion") error("disk") else false } },
                    markNotRepeatable = { marked = true; true }, undoMark = { if (undoWorks) { marked = false; true } else error("disk") })
            }
            assertEquals(!undoWorks, marked, "$broken $undoWorks")
            assertEquals(if (undoWorks) unreadable.TEXT else unreadable.WRITE_AGAIN, e.message)
        }
        assertEquals(0, rig.toolRequests().size)
        var undone = 0
        var gone = false
        assertFailsWith<ConversationGoneException> { turn(rig, stillWritable = { !gone }, markNotRepeatable = { gone = true; true }, undoMark = { undone++; true }) }
        assertTrue(runCatching { turn(rig, undoMark = { undone++; true }) }.isFailure)
        assertEquals(1, rig.toolRequests().size, "sent, and failed there")
        assertEquals(0, undone, "neither a deletion nor a sent turn takes the mark back")
    }

    /** #2668 rev. 1 (P2.1): a rig that does not answer gets nothing, so the message keeps its id. */
    @Test
    fun anUnreachableRigLeavesTheMessageRetryable() {
        val dead = Rig().also { it.close() }
        var forgotten = false
        assertFailsWith<dk.ternedal.modelrig.desktop.ToolsRigUnreachableException> { turn(dead, markNotRepeatable = { forgotten = true; true }) }
        assertFalse(forgotten)
    }

    /** The desktop chat's wiring, read from its code without comments, argument by argument. */
    @Test
    fun theChatScreenRecordsToolTurnsAndTheirCards() {
        val R = dk.ternedal.modelrig.desktop.SourceReader
        val src = java.io.File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText()
        // The turn (send) and the card's decision (decide), each read whole; nothing else.
        val app = R.block(src, "        fun send(retry: DesktopRetry.Target? = null) {") + "\n" + R.block(src, "            fun decide(approve: Boolean) {")
        // P2.4: tools offered on the rig's own route only.
        assertEquals(listOf("localPath == DesktopChatTurn.RIG_CHAT_PATH && deviceToken.isNotBlank()"),
            R.statements(src.lines().filter { it.trimStart().startsWith("val toolsReady") }.joinToString("\n"), "toolsReady"))
        // The turn: recorded with the user row's id, on the conversation's ref.
        val run = R.named(R.only(app, "DesktopToolTurn.run("))
        assertEquals("toolUserMessageId", run["userMessageId"])
        assertEquals("convRef", run["conversationRef"])
        assertEquals("toolRigKey", run["rigKey"])
        assertEquals("turnConfig.localPath == \"/api/v1/chat\"", run["localIsRig"])
        assertEquals("record", R.named(R.only(app, ".toolsChatStream("))["record"])
        // P2.3: the card parks the turn's record; a decision is confirmed with the record captured
        // with it; the chain decides what the final answer is saved under.
        assertEquals(1, R.calls(app, "cardChain.park(").size)
        assertEquals("toolRecord", R.only(app, "cardChain.park(").trim())
        assertEquals(listOf("cardChain.record"), R.statements(app, "decisionRecord"))
        assertEquals("decisionRecord", R.named(R.only(app, ".toolsConfirm("))["record"])
        assertEquals(listOf("cardChain.answered(anotherCard = next.status == \"confirmation_required\")"), R.statements(app, "cardRecord"))
        val fin = R.only(app, "DesktopCardChain.finalPlan(")
        assertEquals(listOf("cardRecord"), R.positional(fin))
        assertEquals(mapOf("shown" to "text", "answer" to "next.answer", "followUp" to "next.refusalNotice()"), R.named(fin))
        assertEquals(1, R.calls(app, "cardChain.release(").size, "the released card drops its record")
        assertEquals(0, Regex("""pendingCardRecord""").findAll(app).count())
        // The tool turn's own save.
        val plan = R.named(R.only(app, "DesktopToolSave.plan("))
        assertEquals("ans", plan["shown"]); assertEquals("toolRecord != null", plan["recorded"])
        assertEquals("turn.answer", plan["answer"]); assertEquals("turn.refusalNotice()", plan["followUp"])
        assertEquals("dk.ternedal.modelrig.desktop.net.ConversationClient.replyMessageId(toolUserMessageId)", plan["replyId"])
        // P2.2: both saves in one transaction, and a refused one is a failure.
        val writes = R.calls(app, "db.addReplyAndNote(")
        assertEquals(2, writes.size)
        writes.forEach { assertEquals("cid, plan.replyText, DesktopMediaContract.encodeRefs(jobs), plan.replyId, false, plan.note", it.trim()) }
        assertEquals(2, R.calls(app, "requireSaved(db.addReplyAndNote(").size)
        // P2.2 on #2679: both, as the chat turn, ask the conversation why.
        assertEquals(2, app.split("plan.note)) { db.takesMessages(cid) }").size - 1)
        // P2.1: a confirmed deletion is marked from the tool turn and from the card, each on its own rig.
        val marks = R.calls(app, "DesktopConfirmedDeletion.mark(")
        assertEquals(3, marks.size, "the tool turn, the chat turn, the card")
        assertEquals(listOf("err", "convRef", "rigKey"), R.positional(marks[1]))
        assertEquals("{ ref -> rigConversations.confirmGone(ref) }", R.named(marks[1])["confirm"])
        assertEquals("{ key -> db.markRigDeleted(cid, key) }", R.named(marks[1])["mark"])
        assertEquals(listOf("e", "convRef", "toolRigKey"), R.positional(marks[0]))
        assertEquals("{ ref -> toolConversations.confirmGone(ref) }", R.named(marks[0])["confirm"])
        assertEquals("{ key -> db.markRigDeleted(cid, key) }", R.named(marks[0])["mark"])
        assertEquals(listOf("e", "decisionRecord?.conversationId", "DesktopChatTurn.rigKeyFor(confirmationConfig.localPath, confirmationConfig.deviceToken)"), R.positional(marks[2]))
        assertEquals("{ key -> ownerConv != null && db.markRigDeleted(ownerConv, key) }", R.named(marks[2])["mark"])
        assertTrue(R.named(marks[2])["confirm"]!!.contains("confirmationConfig.localUrl, confirmationConfig.deviceToken.ifBlank { null }") &&
            R.named(marks[2])["confirm"]!!.endsWith(".confirmGone(ref) }"))
        // Each mark sets the screen read-only right after it, for its own conversation.
        val toolMark = app.indexOf("DesktopConfirmedDeletion.mark(")
        val chatMark = app.indexOf("DesktopConfirmedDeletion.mark(", toolMark + 1)
        val cardMark = app.indexOf("DesktopConfirmedDeletion.mark(", chatMark + 1)
        fun next(at: Int) = app.substring(at, minOf(app.length, at + 2000)).lines().map { it.trim() }.first { it.startsWith("if (marked") }
        assertEquals("if (marked && convId == cid) rigDeleted = true", next(toolMark))
        assertEquals("if (marked && convId == cid) rigDeleted = true", next(chatMark))
        assertEquals("if (marked && convId == ownerConv) rigDeleted = true", next(cardMark))
    }
}
