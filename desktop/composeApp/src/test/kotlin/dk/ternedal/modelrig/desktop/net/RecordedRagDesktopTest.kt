package dk.ternedal.modelrig.desktop.net

import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.ConversationRecording.Binding
import dk.ternedal.modelrig.desktop.ConversationSync
import dk.ternedal.modelrig.desktop.DesktopRagTurn
import java.net.InetSocketAddress
import java.util.Collections
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * U1-S3d (desktop): the rig records the desktop's document (RAG) turn, with the rules the
 * Android slice was accepted with (#2275 comment 7845719802): the binding before and after the
 * preflight, the O6 preflight as source "rag", the headers with the body unchanged, typed
 * answers, a rig that does not record the turn showing no answer, and no cloud.
 */
class RecordedRagDesktopTest {
    private val conv = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    private val idA = "11111111-2222-4333-8444-555555555555"
    private val keyA = ConversationSync.rigKey("t")!!
    private val gone = """{"error":"conversation deleted"}"""

    private class Seen(val method: String, val path: String, val headers: Map<String, String>, val body: String)

    private class Rig(
        var probe: Int = 200,
        var rag: () -> Triple<Int, String, String?> = { Triple(200, "", "1") },
    ) : AutoCloseable {
        val seen: MutableList<Seen> = Collections.synchronizedList(mutableListOf())
        private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/") { ex ->
                val body = ex.requestBody.readAllBytes().toString(Charsets.UTF_8)
                val path = ex.requestURI.toString()
                seen.add(Seen(ex.requestMethod, path, ex.requestHeaders.entries.associate { it.key.lowercase() to it.value.first() }, body))
                val (status, out, seq) = when {
                    ex.requestMethod == "GET" && path.startsWith("/api/v1/conversations?") ->
                        Triple(probe, """{"conversations":[],"has_more":false,"next_cursor":""}""", null)
                    ex.requestMethod == "PUT" -> Triple(201, "{}", null)
                    path == "/api/v1/rag/chat" -> rag()
                    else -> Triple(404, "", null)
                }
                seq?.let { ex.responseHeaders.add("X-Kaliv-Conversation-User-Seq", it) }
                val bytes = out.toByteArray()
                ex.sendResponseHeaders(status, if (bytes.isEmpty()) -1 else bytes.size.toLong())
                if (bytes.isNotEmpty()) ex.responseBody.use { it.write(bytes) } else ex.close()
            }
            start()
        }
        val base get() = "http://127.0.0.1:${server.address.port}"
        fun rags() = seen.filter { it.path == "/api/v1/rag/chat" }
        override fun close() = server.stop(0)
    }

    private fun answer(text: String) =
        """{"phase":"retrieving"}""" + "\n" + """{"sources":[{"source":"a.pdf"}]}""" + "\n" +
            """{"message":{"content":"$text"},"done":false}""" + "\n" + """{"message":{"content":""},"done":true}""" + "\n"

    private fun turn(
        rig: Rig,
        binding: () -> Binding = { Binding.Unbound },
        stillWritable: () -> Boolean = { true },
        bind: () -> Boolean = { true },
        out: StringBuilder = StringBuilder(),
    ): String {
        DesktopRagTurn.run(
            RagClient(rig.base, "t"), "Hvad står der?", "qwen", null,
            stillWritable = stillWritable, onSources = {}, onPhase = {}, system = " PERSONA 4410\n",
            conversations = ConversationClient(rig.base, "t"), localIsRig = true,
            conversationRef = conv, userMessageId = idA, rigKey = keyA,
            binding = binding, bind = bind,
        ) { out.append(it) }
        return out.toString()
    }

    @Test
    fun aDocumentTurnIsRecordedWithTheSameBody() = Rig(rag = { Triple(200, answer("Svar"), "1") }).use { rig ->
        assertEquals("Svar", turn(rig))
        val recorded = rig.rags().single()
        assertEquals(conv, recorded.headers["x-kaliv-conversation-id"])
        assertEquals(idA, recorded.headers["x-kaliv-client-message-id"])
        assertTrue(rig.seen.single { it.method == "PUT" }.body.contains("\"source\":\"rag\""))
        assertTrue(recorded.body.contains("\"system\":\"PERSONA 4410\""), "who answers (U4-P2a): ${recorded.body}")
        // Higher sequence numbers are the rig's word too (the accepted Android slice's nit).
        for (seq in listOf("2", "42")) {
            rig.rag = { Triple(200, answer("Svar"), seq) }
            assertEquals("Svar", turn(rig))
        }
        // Without the conversation API: unrecorded, the same body byte for byte.
        rig.probe = 404
        rig.rag = { Triple(200, answer("Svar"), null) }
        assertEquals("Svar", turn(rig))
        val unrecorded = rig.rags().last()
        assertNull(unrecorded.headers["x-kaliv-conversation-id"])
        assertNull(unrecorded.headers["x-kaliv-client-message-id"])
        assertEquals(recorded.body, unrecorded.body)
    }

    @Test
    fun theRigsAnswersToARecordedDocumentTurnAreTyped() = Rig().use { rig ->
        for ((resp, reason) in listOf(
            Triple(409, """{"reason":"turn_already_recorded"}""", null) to ConversationTurnRefusedException.ALREADY_RECORDED,
            Triple(409, """{"reason":"turn_in_progress"}""", null) to ConversationTurnRefusedException.IN_PROGRESS,
            Triple(400, """{"reason":"unrecordable_turn"}""", null) to ConversationTurnRefusedException.UNRECORDABLE,
            Triple(503, "", null) to ConversationTurnRefusedException.STORE_UNAVAILABLE,
            Triple(502, "", null) to ConversationTurnRefusedException.UNCERTAIN,
            Triple(410, "proxy", null) to ConversationTurnRefusedException.REFUSED,
            Triple(200, """{"phase":"retrieving"}""" + "\n" + """{"sources":[]}""" + "\n", "1") to ConversationTurnRefusedException.UNCERTAIN,
            Triple(200, """{"sources":[]}""" + "\n" + """{"error":"embedding failed"}""" + "\n", "1") to ConversationTurnRefusedException.UNCERTAIN,
            Triple(200, """{"sources":[]}""" + "\n" + """{"message":{"content":""},"done":true}""" + "\n", "1") to ConversationTurnRefusedException.UNCERTAIN,
        )) {
            rig.rag = { resp }
            val e = assertFailsWith<ConversationTurnRefusedException>("$resp") { turn(rig) }
            assertEquals(reason, e.reason, "$resp")
        }
        rig.rag = { Triple(410, gone, null) }
        assertTrue(assertFailsWith<ConversationGoneException> { turn(rig) }.fromRig)
    }

    // A rig with the conversation API but without #2628 answers unrecorded: nothing is shown.
    @Test
    fun aRigThatDoesNotRecordTheDocumentTurnShowsNoAnswer() = Rig().use { rig ->
        for (seq in listOf(null, "", "0", "-1", "x")) {
            rig.rag = { Triple(200, answer("Svar"), seq) }
            val out = StringBuilder()
            val e = assertFailsWith<ConversationTurnRefusedException>("<$seq>") { turn(rig, out = out) }
            assertEquals(ConversationTurnRefusedException.NOT_RECORDED, e.reason)
            assertEquals("", out.toString(), "<$seq>")
        }
        rig.probe = 404
        rig.rag = { Triple(200, answer("Svar"), null) }
        assertEquals("Svar", turn(rig))
    }

    // After the first words a failure is the stream's own; the words shown stay.
    @Test
    fun aFailureAfterTheFirstWordsKeepsThemAndIsTheStreamsError() = Rig().use { rig ->
        for (tail in listOf("""{"error":"model failed"}""" + "\n", "")) {
            rig.rag = { Triple(200, """{"sources":[]}""" + "\n" + """{"message":{"content":"Halv"},"done":false}""" + "\n" + tail, "1") }
            val out = StringBuilder()
            val e = assertFailsWith<Exception>("<$tail>") { turn(rig, out = out) }
            assertFalse(e is ConversationTurnRefusedException, "<$tail>: typed as ${(e as? ConversationTurnRefusedException)?.reason}")
            assertTrue(e is OllamaException, "<$tail>: $e")
            assertEquals("Halv", out.toString())
        }
    }

    @Test
    fun anUnrecordedDocumentTurnFailsAsBefore() = Rig(probe = 404, rag = { Triple(502, "", null) }).use { rig ->
        val e = assertFailsWith<Exception> { turn(rig) }
        assertTrue(e is OllamaException && e !is ConversationTurnRefusedException, "$e")
    }

    @Test
    fun aConversationTheTurnMayNotUseSendsNothing() = Rig(rag = { Triple(200, answer("Svar"), "1") }).use { rig ->
        assertFalse(assertFailsWith<ConversationGoneException> { turn(rig, binding = { Binding.DeletedOnRig }) }.fromRig)
        assertEquals(ConversationTurnRefusedException.OTHER_RIG,
            assertFailsWith<ConversationTurnRefusedException> { turn(rig, binding = { Binding.Bound("rig-b") }) }.reason)
        assertFalse(assertFailsWith<ConversationGoneException> { turn(rig, stillWritable = { false }) }.fromRig)
        assertTrue(rig.seen.isEmpty(), "${rig.seen.map { it.path }}")
        // Bound elsewhere or marked during the preflight: the document turn is not sent.
        for (after in listOf(Binding.Bound("rig-b"), Binding.DeletedOnRig)) {
            var n = 0
            runCatching { turn(rig, binding = { if (n++ == 0) Binding.Unbound else after }) }
        }
        var reads = 0
        runCatching { turn(rig, stillWritable = { ++reads < 2 }) }
        assertTrue(rig.rags().isEmpty(), "${rig.seen.map { it.path }}")
        assertEquals("Svar", turn(rig, binding = { Binding.Bound(keyA) }))
    }

    // Review nit (comment 7846707101): a bind that does not take sends no document turn and
    // creates nothing on the rig.
    @Test
    fun aBindThatDoesNotTakeSendsNoDocumentTurn() = Rig(rag = { Triple(200, answer("Svar"), "1") }).use { rig ->
        val e = assertFailsWith<ConversationTurnRefusedException> { turn(rig, bind = { false }) }
        assertEquals(ConversationTurnRefusedException.OTHER_RIG, e.reason)
        assertTrue(rig.rags().isEmpty(), "${rig.seen.map { it.path }}")
        assertTrue(rig.seen.none { it.method == "PUT" }, "no create: ${rig.seen.map { it.method + " " + it.path }}")
    }

    @Test
    fun theChatScreenSendsDocumentTurnsRecorded() {
        val ui = java.io.File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText()
        val rag = ui.substring(ui.indexOf("DesktopRagTurn.run("), ui.indexOf("DesktopRagTurn.run(") + 900)
        assertTrue(rag.contains("conversations = rigConversations, localIsRig = localIsRig,"))
        assertTrue(rag.contains("conversationRef = convRef, userMessageId = userMessageId, rigKey = rigKey,"))
        assertTrue(rag.contains("binding = { db.bindingOf(cid) },"))
        assertTrue(rag.contains("bind = { rigKey != null && db.bindRig(cid, rigKey) },"), "the screen binds for real")
        assertEquals(1, Regex("""DesktopRagTurn\.run\(""").findAll(ui).count())
        assertTrue(ui.contains("clientId = dk.ternedal.modelrig.desktop.net.ConversationClient.replyMessageId(userMessageId),"))
    }
}
