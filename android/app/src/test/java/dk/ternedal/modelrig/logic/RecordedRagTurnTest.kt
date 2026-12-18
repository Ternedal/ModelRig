package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationClient
import dk.ternedal.modelrig.net.ConversationGoneException
import dk.ternedal.modelrig.net.ConversationTurnRefusedException
import dk.ternedal.modelrig.net.ModelRigException
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.util.Collections

/**
 * U1-S3d: the phone's document (RAG) turn is recorded by the rig (#2628, design doc section
 * 13) with the same binding, preflight, Stop and typed answers as a chat turn, and never
 * reaches the cloud. What goes out is read off the wire (MockWebServer).
 */
class RecordedRagTurnTest {
    private lateinit var rig: MockWebServer
    private val conv = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    private val idA = "11111111-2222-4333-8444-555555555555"
    private val rigA = ConversationSync.rigKey("t")!!
    private val seen = Collections.synchronizedList(mutableListOf<String>())
    private val ragRequests = Collections.synchronizedList(mutableListOf<RecordedRequest>())
    private val creates = Collections.synchronizedList(mutableListOf<String>())
    private var probe: MockResponse = MockResponse().setBody("""{"conversations":[],"has_more":false,"next_cursor":""}""")
    private var rag: () -> MockResponse = { answer("Svar") }
    private val gone = """{"error":"conversation deleted"}"""

    private fun answer(text: String) = MockResponse().setBody(
        """{"phase":"retrieving"}""" + "\n" + """{"sources":[{"source":"a.pdf","chunk_index":0,"score":0.9}]}""" + "\n" +
            """{"message":{"role":"assistant","content":"$text"},"done":false}""" + "\n" + """{"done":true}""" + "\n",
    )

    @Before
    fun setUp() {
        rig = MockWebServer().apply {
            dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val path = request.path.orEmpty()
                    seen.add("${request.method} ${path.substringBefore('?')}")
                    return when {
                        request.method == "GET" && path.startsWith("/api/v1/conversations?") -> probe
                        request.method == "PUT" -> { creates.add(request.body.readUtf8()); MockResponse().setResponseCode(201).setBody("{}") }
                        path == "/api/v1/rag/chat" -> { ragRequests.add(request); rag() }
                        else -> MockResponse().setResponseCode(404)
                    }
                }
            }
            start()
        }
    }

    @After
    fun tearDown() = rig.shutdown()

    private fun turn(
        binding: () -> RecordedRigTurn.Binding = { RecordedRigTurn.Binding.Unbound },
        stop: RecordedRigTurn.Stop = RecordedRigTurn.Stop(),
        out: StringBuilder = StringBuilder(),
    ): String {
        RecordedRigTurn.rag(
            target = RecordedRigTurn.Target(rig.url("/").toString(), "t"),
            conversationRef = conv, userMessageId = idA, userText = "Hvad står der?", model = "qwen",
            binding = binding, bind = { true }, stop = stop,
        ) { client, recorded, register ->
            client.ragChatStream("Hvad står der?", "qwen", null, registerCall = register, record = recorded,
                onSources = {}, onDelta = { out.append(it) })
        }
        return out.toString()
    }

    private fun refused(reason: String, block: () -> Unit) {
        try {
            block(); fail("expected $reason")
        } catch (e: ConversationTurnRefusedException) {
            assertEquals(reason, e.reason)
        }
    }

    @Test
    fun aDocumentTurnIsRecordedWithTheSameBody() {
        assertEquals("Svar", turn())
        val recorded = ragRequests.single()
        assertEquals(conv, recorded.getHeader(ConversationClient.CONVERSATION_HEADER))
        assertEquals(idA, recorded.getHeader(ConversationClient.MESSAGE_HEADER))
        assertEquals("rag", JSONObject(creates.single()).getString("source"))
        // The same body as an unrecorded document turn: the headers only name the turn.
        probe = MockResponse().setResponseCode(404)
        assertEquals("Svar", turn())
        val unrecorded = ragRequests.last()
        assertNull(unrecorded.getHeader(ConversationClient.CONVERSATION_HEADER))
        assertNull(unrecorded.getHeader(ConversationClient.MESSAGE_HEADER))
        assertEquals(JSONObject(recorded.body.clone().readUtf8()).toString(), JSONObject(unrecorded.body.clone().readUtf8()).toString())
        assertEquals("no create while the rig keeps no conversations", 1, creates.size)
    }

    @Test
    fun theRigsAnswersToARecordedDocumentTurnAreTyped() {
        for ((resp, reason) in listOf(
            MockResponse().setResponseCode(409).setBody("""{"reason":"turn_already_recorded"}""") to ConversationTurnRefusedException.ALREADY_RECORDED,
            MockResponse().setResponseCode(409).setBody("""{"reason":"turn_in_progress"}""") to ConversationTurnRefusedException.IN_PROGRESS,
            MockResponse().setResponseCode(400).setBody("""{"reason":"unrecordable_turn"}""") to ConversationTurnRefusedException.UNRECORDABLE,
            MockResponse().setResponseCode(503) to ConversationTurnRefusedException.STORE_UNAVAILABLE,
            MockResponse().setResponseCode(502) to ConversationTurnRefusedException.UNCERTAIN,
            MockResponse().setResponseCode(410).setBody("proxy") to ConversationTurnRefusedException.REFUSED,
            // A stream with only the worker's own lines, then the end: no answer, fate unknown.
            MockResponse().setBody("""{"phase":"retrieving"}""" + "\n" + """{"sources":[]}""" + "\n") to ConversationTurnRefusedException.UNCERTAIN,
            MockResponse().setBody("""{"sources":[]}""" + "\n" + """{"error":"embedding failed"}""" + "\n") to ConversationTurnRefusedException.UNCERTAIN,
        )) {
            rag = { resp }
            refused(reason) { turn() }
        }
        rag = { MockResponse().setResponseCode(410).setBody(gone) }
        try {
            turn(); fail("the authority's 410")
        } catch (e: ConversationGoneException) {
            assertTrue(e.fromRig)
        }
    }

    @Test
    fun anUnrecordedDocumentTurnFailsAsBefore() {
        probe = MockResponse().setResponseCode(404)
        rag = { MockResponse().setResponseCode(502) }
        try {
            turn(); fail("expected the old error")
        } catch (e: ModelRigException) {
            assertTrue(e.message.orEmpty().contains("rag chat failed (502)"))
        } catch (e: ConversationTurnRefusedException) {
            fail("an unrecorded turn is not typed as the authority's: ${e.reason}")
        }
    }

    @Test
    fun aConversationTheTurnMayNotUseSendsNothing() {
        try {
            turn(binding = { RecordedRigTurn.Binding.DeletedOnRig }); fail("deleted on the rig")
        } catch (e: ConversationGoneException) {
            assertFalse(e.fromRig)
        }
        refused(ConversationTurnRefusedException.OTHER_RIG) { turn(binding = { RecordedRigTurn.Binding.Bound("rig-b") }) }
        assertTrue("nothing reached the rig: $seen", seen.isEmpty())
        // Bound elsewhere, or marked, during the preflight: the document turn is not sent.
        for (after in listOf(RecordedRigTurn.Binding.Bound("rig-b"), RecordedRigTurn.Binding.DeletedOnRig)) {
            var n = 0
            runCatching { turn(binding = { if (n++ == 0) RecordedRigTurn.Binding.Unbound else after }) }
            assertTrue("$after: $seen", ragRequests.isEmpty())
        }
        assertTrue(turn(binding = { RecordedRigTurn.Binding.Bound(rigA) }).isNotEmpty())
    }

    @Test
    fun stopBeforeTheTurnSendsNothing() {
        val stop = RecordedRigTurn.Stop().apply { stop() }
        try {
            turn(stop = stop); fail("a stopped turn must not go on")
        } catch (e: java.io.IOException) {
            assertEquals("Canceled", e.message)
        }
        assertTrue(seen.isEmpty())
    }

    // The chat screen sends document turns only through RecordedRigTurn.rag (send and retry).
    @Test
    fun theChatScreenSendsDocumentTurnsThroughTheRecordedTurn() {
        val ui = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        assertEquals(2, Regex("""RecordedRigTurn\.rag\(""").findAll(ui).count())
        assertEquals(2, Regex("""ragChatStream\(t, rigModel, srcFilter, registerCall = hook, record = recorded,""").findAll(ui).count())
        assertEquals("no unrecorded document call", 2, Regex("""\.ragChatStream\(""").findAll(ui).count())
    }
}
