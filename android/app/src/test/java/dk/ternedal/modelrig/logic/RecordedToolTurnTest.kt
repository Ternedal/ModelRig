package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationClient
import dk.ternedal.modelrig.net.ConversationGoneException
import dk.ternedal.modelrig.net.ConversationTurnRefusedException
import dk.ternedal.modelrig.net.ModelRigClient
import dk.ternedal.modelrig.net.ModelRigClientException
import dk.ternedal.modelrig.net.ModelRigException
import dk.ternedal.modelrig.net.RecordedTurn
import dk.ternedal.modelrig.net.ToolTurn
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
 * U1-S3f: the phone's tool turn is recorded by the rig (#2628, design doc section 14) with the
 * same binding, preflight, Stop and typed answers as a chat turn, and its card is confirmed
 * with the turn's headers. What goes out is read off the wire (MockWebServer).
 */
class RecordedToolTurnTest {
    private lateinit var rig: MockWebServer
    private val conv = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    private val idA = "11111111-2222-4333-8444-555555555555"
    private val card = "99999999-8888-4777-8666-555555555555"
    private val gone = """{"error":"conversation deleted"}"""
    private val seen = Collections.synchronizedList(mutableListOf<String>())
    private val toolRequests = Collections.synchronizedList(mutableListOf<RecordedRequest>())
    private val confirmRequests = Collections.synchronizedList(mutableListOf<RecordedRequest>())
    private val creates = Collections.synchronizedList(mutableListOf<String>())
    private var probe: MockResponse = MockResponse().setBody("""{"conversations":[],"has_more":false,"next_cursor":""}""")
    private var health: MockResponse = MockResponse().setBody("""{"status":"ok"}""")
    private var tools: () -> MockResponse = { recorded(answered("Lampen er tændt.")) }
    private var confirm: () -> MockResponse = { MockResponse().setBody(result("executed", "Slettet.")) }
    private var onCreate: () -> Unit = {}
    private var onProbe: () -> Unit = {}

    private fun result(status: String, answer: String = "", extra: String = "") =
        """{"status":"$status","answer":"$answer"$extra}"""

    private fun answered(text: String) = """{"phase":"thinking"}""" + "\n" + """{"result":${result("answered", text)}}""" + "\n"

    private fun parked() = """{"phase":"thinking"}""" + "\n" +
        """{"result":${result("confirmation_required", extra = ",\"confirmation_id\":\"$card\",\"summary\":\"Slet model x\",\"expires_in_seconds\":60")}}""" + "\n"

    // A rig with #2628 says it recorded the user message before it runs the turn.
    private fun recorded(body: String) = MockResponse().setHeader(ConversationTurnRefusedException.USER_SEQ_HEADER, "1").setBody(body)

    @Before
    fun setUp() {
        rig = MockWebServer().apply {
            dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val path = request.path.orEmpty()
                    seen.add("${request.method} ${path.substringBefore('?')}")
                    return when {
                        request.method == "GET" && path.startsWith("/api/v1/conversations?") -> { onProbe(); probe }
                        request.method == "PUT" -> { creates.add(request.body.readUtf8()); onCreate(); MockResponse().setResponseCode(201).setBody("{}") }
                        path == "/api/v1/tools/chat/stream" -> { toolRequests.add(request); tools() }
                        path == "/api/v1/tools/confirm" -> { confirmRequests.add(request); confirm() }
                        path.startsWith("/api/v1/health") || path.startsWith("/health") -> health
                        else -> MockResponse().setResponseCode(404)
                    }
                }
            }
            start()
        }
    }

    @After
    fun tearDown() = rig.shutdown()

    private var lastRecord: RecordedTurn? = null

    private fun turn(
        binding: () -> RecordedRigTurn.Binding = { RecordedRigTurn.Binding.Unbound },
        bind: () -> Boolean = { true },
        stop: RecordedRigTurn.Stop = RecordedRigTurn.Stop(),
        viaCloud: Boolean = false,
        retry: Boolean = false,
        mayRepeat: () -> Boolean = { true },
        markNotRepeatable: () -> Boolean = { true },
    ): ToolTurn = RecordedRigTurn.tools(
        target = RecordedRigTurn.Target(rig.url("/").toString(), "t"),
        conversationRef = conv, userMessageId = idA, userText = "Tænd lampen", model = "qwen",
        binding = binding, bind = bind, stop = stop, viaCloud = viaCloud,
        unreachable = { ModelRigException("unreachable") }, retry = retry, mayRepeat = mayRepeat, markNotRepeatable = markNotRepeatable,
    ) { client, recorded ->
        lastRecord = recorded
        client.toolsChatStream("Tænd lampen", model = "qwen", registerCall = stop::register, record = recorded)
    }

    private fun refused(reason: String, block: () -> Unit) {
        try {
            block(); fail("expected $reason")
        } catch (e: ConversationTurnRefusedException) {
            assertEquals(reason, e.reason)
        }
    }

    @Test
    fun aToolTurnIsRecordedWithTheSameBody() {
        assertEquals("Lampen er tændt.", turn().answer)
        val sent = toolRequests.single()
        assertEquals(conv, sent.getHeader(ConversationClient.CONVERSATION_HEADER))
        assertEquals(idA, sent.getHeader(ConversationClient.MESSAGE_HEADER))
        assertEquals("tools", JSONObject(creates.single()).getString("source"))
        assertEquals(RecordedTurn(conv, idA), lastRecord)
        // The same body as an unrecorded tool turn: the headers only name the turn.
        probe = MockResponse().setResponseCode(404)
        tools = { MockResponse().setBody(answered("Lampen er tændt.")) }
        assertEquals("Lampen er tændt.", turn().answer)
        val plain = toolRequests.last()
        assertNull(plain.getHeader(ConversationClient.CONVERSATION_HEADER))
        assertNull(plain.getHeader(ConversationClient.MESSAGE_HEADER))
        assertNull(lastRecord)
        assertEquals(JSONObject(sent.body.readUtf8()).toString(), JSONObject(plain.body.readUtf8()).toString())
    }

    private fun failsWith(text: String, block: () -> Unit) {
        try {
            block(); fail("expected: $text")
        } catch (e: ModelRigException) {
            assertEquals(text, e.message)
        }
    }

    /** P2.1 on #2668: only a recorded tool turn is protected against running twice. */
    @Test
    fun anUnrecordedToolTurnIsNeverSentTwice() {
        var forgotten = 0
        turn(markNotRepeatable = { forgotten++; true })
        turn(retry = true, markNotRepeatable = { forgotten++; true })
        assertEquals("a recorded turn keeps its id", 0, forgotten)
        assertEquals(2, toolRequests.size)
        tools = { MockResponse().setBody(answered("Ja.")) }
        for (code in listOf(404, 503, 401)) {
            probe = MockResponse().setResponseCode(code)
            val before = toolRequests.size
            failsWith("Rig'en kan ikke sikre lige nu, at en handling ikke udføres to gange, så beskeden blev ikke sendt igen.") { turn(retry = true) }
            failsWith("Beskeden kunne ikke opdateres på telefonen, så den blev ikke sendt.") { turn(markNotRepeatable = { false }) }
            assertEquals("nothing was sent ($code)", before, toolRequests.size)
            var sentWhenForgotten = -1
            turn(markNotRepeatable = { sentWhenForgotten = toolRequests.size; true })
            assertEquals("the id goes before the request ($code)", before, sentWhenForgotten)
            assertEquals(before + 1, toolRequests.size)
        }
        // A rig that does not answer gets nothing, and the message keeps its id.
        probe = MockResponse().setSocketPolicy(okhttp3.mockwebserver.SocketPolicy.DISCONNECT_AFTER_REQUEST)
        val before = toolRequests.size
        failsWith("unreachable") { turn(markNotRepeatable = { forgotten++; true }) }
        assertEquals(0, forgotten)
        assertEquals(before, toolRequests.size)
    }

    /** P2.1b on #2668: a binding that changes, or a Stop, during the probe or the mark sends nothing. One probe decides. */
    @Test
    fun aChangeDuringAnUnrecordedPreflightSendsNothing() {
        tools = { MockResponse().setBody(answered("Ja.")) }
        probe = MockResponse().setResponseCode(404)
        for (during in listOf("probe", "mark")) {
            var binding: RecordedRigTurn.Binding = RecordedRigTurn.Binding.Unbound
            onProbe = { if (during == "probe") binding = RecordedRigTurn.Binding.Bound("rig-b") }
            refused(ConversationTurnRefusedException.OTHER_RIG) {
                turn(binding = { binding }, markNotRepeatable = { if (during == "mark") binding = RecordedRigTurn.Binding.Bound("rig-b"); true })
            }
            binding = RecordedRigTurn.Binding.Unbound
            onProbe = { if (during == "probe") binding = RecordedRigTurn.Binding.DeletedOnRig }
            try {
                turn(binding = { binding }, markNotRepeatable = { if (during == "mark") binding = RecordedRigTurn.Binding.DeletedOnRig; true })
                fail("a deleted conversation was sent")
            } catch (_: dk.ternedal.modelrig.net.ConversationGoneException) {
            }
        }
        onProbe = {}
        val stop = RecordedRigTurn.Stop()
        assertTrue(runCatching { turn(stop = stop, markNotRepeatable = { stop.stop(); true }) }.isFailure)
        assertEquals(0, toolRequests.size)
        val before = seen.count { it.startsWith("GET") }
        turn()
        assertEquals(before + 1, seen.count { it.startsWith("GET") })
        assertEquals(1, toolRequests.size)
    }

    /** P2.2 on #2671: only the turn's own screen loses the id; another conversation may hold the same one. */
    @Test
    fun anotherConversationsMessageKeepsItsId() {
        fun ids() = mutableListOf<Pair<String, String?>>("Hej" to "x", "Slet model x" to idA)
        val own = ids()
        ReopenRetry.withdraw(own, shown = true, id = idA, idOf = { it.second }) { it.copy(second = null) }
        assertEquals(listOf("Hej" to "x", "Slet model x" to null), own)
        val other = ids()
        ReopenRetry.withdraw(other, shown = false, id = idA, idOf = { it.second }) { it.copy(second = null) }
        assertEquals("after a switch", ids(), other)
        ReopenRetry.withdraw(other, shown = true, id = "ukendt", idOf = { it.second }) { it.copy(second = null) }
        assertEquals(ids(), other)
    }

    /** The screen: the first send gives up the saved id, the retry says that it is one. */
    @Test
    fun theChatScreenNeverRepeatsAnUnrecordedToolTurn() {
        val src = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val routes = src.split("RecordedRigTurn.tools(").drop(1).map { it.substringBefore(".toolsChatStream(") }
            .map { r -> r.lines().filterNot { it.trim().startsWith("//") }.joinToString("\n") }
        assertEquals(2, routes.size)
        assertTrue(routes[0].lines().any { it.trim() == "markNotRepeatable = { db.markNotRepeatable(cid, userMessageId).also { notRepeatable = it } }," })
        // The screen follows in the turn's own course, right after the request, never in a task of its own.
        val lines = src.lines().map { it.trim() }
        val at = lines.indexOf("if (notRepeatable) dk.ternedal.modelrig.logic.ReopenRetry.withdraw(messages, shown(), userMessageId, { it.clientMessageId }) { it.copy(clientMessageId = null) }")
        assertEquals("if (activeStop === turnStop) activeStop = null", lines[at - 1])
        assertEquals(false, routes[0].contains("retry = "))
        assertTrue(routes[1].lines().any { it.trim() == "retry = true, mayRepeat = { db.mayRepeat(cidNow, userMessageId) }," })
    }

    @Test
    fun aRigThatDoesNotSayItRecordedTheTurnShowsNothing() {
        tools = { MockResponse().setBody(answered("Lampen er tændt.")) }
        refused(ConversationTurnRefusedException.NOT_RECORDED) { turn() }
        for (seq in listOf("0", "-1", "x")) {
            tools = { MockResponse().setHeader(ConversationTurnRefusedException.USER_SEQ_HEADER, seq).setBody(answered("Ja")) }
            refused(ConversationTurnRefusedException.NOT_RECORDED) { turn() }
        }
    }

    @Test
    fun theRigsAnswersBeforeTheWorkerAreTyped() {
        val cases = listOf(
            MockResponse().setResponseCode(409).setBody("""{"reason":"turn_already_recorded"}""") to ConversationTurnRefusedException.ALREADY_RECORDED,
            MockResponse().setResponseCode(409).setBody("""{"reason":"turn_in_progress"}""") to ConversationTurnRefusedException.IN_PROGRESS,
            MockResponse().setResponseCode(409).setBody("""{"reason":"confirmation_in_progress"}""") to ConversationTurnRefusedException.CONFIRMING,
            MockResponse().setResponseCode(409).setBody("""{"reason":"something_else"}""") to ConversationTurnRefusedException.CONFLICT,
            MockResponse().setResponseCode(400).setBody("""{"reason":"unrecordable_turn"}""") to ConversationTurnRefusedException.UNRECORDABLE,
            MockResponse().setResponseCode(503).setBody("{}") to ConversationTurnRefusedException.STORE_UNAVAILABLE,
            MockResponse().setResponseCode(502).setBody("{}") to ConversationTurnRefusedException.UNCERTAIN,
            MockResponse().setResponseCode(410).setBody("""{"error":"gone elsewhere"}""") to ConversationTurnRefusedException.REFUSED,
        )
        for ((answer, reason) in cases) {
            tools = { answer }
            refused(reason) { turn() }
        }
        tools = { MockResponse().setResponseCode(410).setBody(gone) }
        try {
            turn(); fail("the authority's own 410")
        } catch (e: ConversationGoneException) {
            assertTrue(e.fromRig)
        }
    }

    @Test
    fun aStreamWithoutItsResultIsUncertainButAnErrorLineKeepsItsText() {
        for (body in listOf("", """{"phase":"thinking"}""" + "\n", """{"phase":"thinking"}""" + "\n" + "not json\n")) {
            tools = { recorded(body) }
            refused(ConversationTurnRefusedException.UNCERTAIN) { turn() }
        }
        // The worker's own failure: the rig records nothing (section 14); not an unknown fate.
        tools = { recorded("""{"phase":"thinking"}""" + "\n" + """{"error":"boom"}""" + "\n") }
        try {
            turn(); fail("an error line")
        } catch (e: ConversationTurnRefusedException) {
            fail("an error line is not typed as uncertain: ${e.reason}")
        } catch (e: ModelRigException) {
            // its own text
        }
    }

    @Test
    fun anUnrecordedToolTurnFailsAsBefore() {
        probe = MockResponse().setResponseCode(404)
        tools = { MockResponse().setResponseCode(502).setBody("{}") }
        try {
            turn(); fail("expected the old error")
        } catch (e: ConversationTurnRefusedException) {
            fail("an unrecorded turn is not typed: ${e.reason}")
        } catch (e: ModelRigException) {
            assertTrue(e.message.orEmpty().contains("tools chat failed (502)"))
        }
        tools = { MockResponse().setBody("""{"phase":"thinking"}""" + "\n") }
        try {
            turn(); fail("a cut stream")
        } catch (e: ConversationTurnRefusedException) {
            fail("an unrecorded turn is not typed: ${e.reason}")
        } catch (e: ModelRigException) {
            assertTrue(e.message.orEmpty().contains("afbrudt"))
        }
    }

    @Test
    fun theBindingAndThePreflightComeBeforeTheTurn() {
        // Another rig's conversation, or one deleted on the rig: nothing is sent.
        refused(ConversationTurnRefusedException.OTHER_RIG) { turn(binding = { RecordedRigTurn.Binding.Bound("rig-b") }) }
        try {
            turn(binding = { RecordedRigTurn.Binding.DeletedOnRig }); fail("deleted on the rig")
        } catch (e: ConversationGoneException) {
            assertFalse(e.fromRig)
        }
        // The conversation cannot be bound to this rig: refused after the probe, before the turn.
        refused(ConversationTurnRefusedException.OTHER_RIG) { turn(bind = { false }) }
        assertTrue(toolRequests.isEmpty())
        // Bound to another rig while the preflight ran: the binding is read again after it.
        var bound: RecordedRigTurn.Binding = RecordedRigTurn.Binding.Unbound
        onCreate = { bound = RecordedRigTurn.Binding.Bound("rig-b") }
        refused(ConversationTurnRefusedException.OTHER_RIG) { turn(binding = { bound }) }
        assertTrue("no turn after the second binding check", toolRequests.isEmpty())
        // Stop during the preflight: no turn.
        onCreate = {}
        val stop = RecordedRigTurn.Stop()
        onCreate = { stop.stop() }
        try {
            turn(stop = stop); fail("stopped")
        } catch (e: Exception) {
        }
        assertTrue(toolRequests.isEmpty())
    }

    @Test
    fun aParkedTurnsCardIsConfirmedWithTheTurnsHeaders() {
        tools = { recorded(parked()) }
        val proposal = turn()
        assertEquals("confirmation_required", proposal.status)
        val record = lastRecord!!
        val client = ModelRigClient(rig.url("/").toString(), "t")
        assertEquals("Slettet.", client.toolsConfirm(card, approve = true, record = record).answer)
        val sent = confirmRequests.single()
        assertEquals(conv, sent.getHeader(ConversationClient.CONVERSATION_HEADER))
        assertEquals(idA, sent.getHeader(ConversationClient.MESSAGE_HEADER))
        assertEquals(card, JSONObject(sent.body.readUtf8()).getString("confirmation_id"))
        // An unrecorded turn's card: no headers, as before.
        client.toolsConfirm(card, approve = false)
        assertNull(confirmRequests.last().getHeader(ConversationClient.CONVERSATION_HEADER))
    }

    @Test
    fun theRigsRefusalsOfACardAreTypedAndTheWorkersKeepTheirStatus() {
        val client = ModelRigClient(rig.url("/").toString(), "t")
        val record = RecordedTurn(conv, idA)
        val typed = listOf(
            MockResponse().setResponseCode(409).setBody("""{"reason":"confirmation_not_bound"}""") to ConversationTurnRefusedException.CARD_NOT_BOUND,
            MockResponse().setResponseCode(409).setBody("""{"reason":"turn_already_recorded","assistant_seq":4}""") to ConversationTurnRefusedException.ALREADY_RECORDED,
            MockResponse().setResponseCode(409).setBody("""{"reason":"turn_in_progress"}""") to ConversationTurnRefusedException.IN_PROGRESS,
            // N2: a confirmation of this turn under way, through the confirmation itself.
            MockResponse().setResponseCode(409).setBody("""{"reason":"confirmation_in_progress"}""") to ConversationTurnRefusedException.CONFIRMING,
            MockResponse().setResponseCode(409).setBody("""{"reason":"confirmation_bound_to_turn"}""") to ConversationTurnRefusedException.CARD_BOUND_TO_TURN,
            MockResponse().setResponseCode(503).setBody("""{"reason":"confirmation_capacity"}""") to ConversationTurnRefusedException.CARD_UNAVAILABLE,
            MockResponse().setResponseCode(503).setBody("""{"reason":"confirmation_unverifiable"}""") to ConversationTurnRefusedException.CARD_UNAVAILABLE,
            MockResponse().setResponseCode(503).setBody("{}") to ConversationTurnRefusedException.STORE_UNAVAILABLE,
            MockResponse().setResponseCode(400).setBody("""{"reason":"unrecordable_turn"}""") to ConversationTurnRefusedException.UNRECORDABLE,
        )
        for ((answer, reason) in typed) {
            confirm = { answer }
            refused(reason) { client.toolsConfirm(card, approve = true, record = record) }
        }
        // N2: busy on the rig keeps the card for a retry, with the app's own sentence.
        confirm = { MockResponse().setResponseCode(409).setBody("""{"reason":"confirmation_in_progress"}""") }
        val busy = runCatching { client.toolsConfirm(card, approve = true, record = record) }.exceptionOrNull()!!
        val outcome = ToolConfirmationPolicy.outcome(ToolConfirmationPolicy.classify(busy))
        assertTrue(outcome.keepCard)
        assertEquals(ConversationTurnRefusedException.textFor(ConversationTurnRefusedException.CONFIRMING), busy.message)
        assertTrue(busy.message.orEmpty().contains("bekræftelse af denne tur er i gang"))
        confirm = { MockResponse().setResponseCode(410).setBody(gone) }
        try {
            client.toolsConfirm(card, approve = true, record = record); fail("the authority's own 410")
        } catch (e: ConversationGoneException) {
            assertTrue(e.fromRig)
        }
        // The worker's answers (expired, no longer active) keep their status for the policy.
        for (status in listOf(410, 409)) {
            confirm = { MockResponse().setResponseCode(status).setBody("""{"detail":"x"}""") }
            try {
                client.toolsConfirm(card, approve = true, record = record); fail("worker $status")
            } catch (e: ConversationTurnRefusedException) {
                fail("the worker's $status is not the rig's refusal: ${e.reason}")
            } catch (e: ModelRigClientException) {
                assertEquals(status, e.status)
            }
        }
    }

    /** The screen's wiring: both routes record, the card keeps the record, the answer's id. */
    @Test
    fun theChatScreenRecordsToolTurnsAndTheirCards() {
        val ui = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        assertEquals("send and retry", 2, Regex("""RecordedRigTurn\.tools\((?:\s*//[^\n]*)?\s*rigTarget,\s*conversationRef = convRef, userMessageId = userMessageId, userText = t,""").findAll(ui).count())
        assertEquals("both streams carry the record", 2, Regex("""\{ rigClient, recorded -> toolRecord = recorded; rigClient\s*\.toolsChatStream\(""").findAll(ui).count())
        assertEquals(2, Regex("""conversationId = convRef,\s*record = recorded,""").findAll(ui).count())
        assertEquals("both cards keep it", 2, Regex("""CardOwner\([^)]*record = toolRecord\)""").findAll(ui).count())
        assertTrue(ui.contains(".toolsConfirm(cid, approve, record = cardOwner.record)"))
        assertTrue(Regex("""replyId = cardOwner\.record\?\.let \{\s*dk\.ternedal\.modelrig\.net\.ConversationClient\.replyMessageId\(it\.clientMessageId\)""").containsMatchIn(ui))
        assertTrue(ui.contains("db.addMessage(conv, \"assistant\", text, media, clientId = clientId)"))
        assertEquals("no unrecorded tools call is left", 0, Regex("""\{ rigClient -> rigClient\s*\.toolsChatStream""").findAll(ui).count())
        // Rev. 1 (P2.1, P2.2): both routes save by the plan; the reply id only from it.
        assertEquals(2, Regex("""RecordedToolSave\.plan\(\s*finalText, parked = proposal != null, recorded = toolRecord != null, complete = err == null,\s*answer = toolAnswer, followUp = toolFollowUp,""").findAll(ui).count())
        assertEquals(2, Regex("""\.also \{ toolAnswer = turn\.answer; toolFollowUp = dk\.ternedal\.modelrig\.ui\.chat\.TurnNotices\.followUp\(turn\) \}""").findAll(ui).count())
        // Rev. 2 (P2.2a): reply and note in one transaction on both routes; no separate writes.
        assertTrue(ui.contains("db.addReplyAndNote(cid, if (saved) plan.replyText else null, jobs, plan.replyId, err != null, plan.note)"))
        assertTrue(ui.contains("db.addReplyAndNote(cidNow, if (savedReply) plan.replyText else null, jobs, plan.replyId, err != null, plan.note)"))
        assertFalse("no separate note write", ui.contains("plan.note?.let"))
        assertFalse("no separate reply write", ui.contains("clientId = plan.replyId, provisional"))
    }
}
