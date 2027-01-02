package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationClient
import dk.ternedal.modelrig.net.ConversationGoneException
import dk.ternedal.modelrig.net.ConversationTurnRefusedException
import dk.ternedal.modelrig.net.ModelRigClient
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
 * U1-S3e: the phone's voice turn is recorded by the rig (#2628, design doc section 15): the
 * binding and the O6 preflight before, the two headers with the body unchanged, the rig's
 * checks before the worker typed, and a stream that ends without `done` uncertain. Read off
 * the wire (MockWebServer).
 */
class RecordedVoiceTurnTest {
    private lateinit var rig: MockWebServer
    private val conv = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    private val idA = "11111111-2222-4333-8444-555555555555"
    private val rigA = ConversationSync.rigKey("t")!!
    private val gone = """{"error":"conversation deleted"}"""
    private val seen = Collections.synchronizedList(mutableListOf<String>())
    private val voiceRequests = Collections.synchronizedList(mutableListOf<RecordedRequest>())
    private val creates = Collections.synchronizedList(mutableListOf<String>())
    private var probe: MockResponse = MockResponse().setBody("""{"conversations":[],"has_more":false,"next_cursor":""}""")
    private var onCreate: () -> Unit = {}
    private val complete = """{"type":"transcript","text":"Hej"}""" + "\n" +
        """{"type":"chunk","index":0,"text":"Goddag!","audio_base64":"UklGRg=="}""" + "\n" +
        """{"type":"done","reply":"Goddag!","model":"m","via_cloud":false}""" + "\n"
    private var voice: () -> MockResponse = { MockResponse().setBody(complete) }
    // Rev. 4: the rig's journal of the conversation, as its messages endpoint serves it.
    private var journal: () -> MockResponse = { MockResponse().setBody("""{"messages":[],"next_after_seq":0,"has_more":false}""") }

    @Before
    fun setUp() {
        rig = MockWebServer().apply {
            dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val path = request.path.orEmpty()
                    seen.add("${request.method} ${path.substringBefore('?')}")
                    return when {
                        request.method == "GET" && path.startsWith("/api/v1/conversations?") -> probe
                        request.method == "GET" && path.startsWith("/api/v1/conversations/$conv/messages") -> journal()
                        request.method == "PUT" -> { creates.add(request.body.readUtf8()); onCreate(); MockResponse().setResponseCode(201).setBody("{}") }
                        path == "/api/v1/voice/converse/stream" -> { voiceRequests.add(request); voice() }
                        else -> MockResponse().setResponseCode(404)
                    }
                }
            }
            start()
        }
    }

    @After
    fun tearDown() = rig.shutdown()

    private class Outcome(val events: MutableList<String> = mutableListOf())

    private fun turn(
        binding: () -> RecordedRigTurn.Binding = { RecordedRigTurn.Binding.Unbound },
        stopped: () -> Boolean = { false },
        bind: () -> Boolean = { true },
        out: Outcome = Outcome(),
    ): Outcome {
        val target = RecordedRigTurn.Target(rig.url("/").toString(), "t")
        val record = RecordedRigTurn.prepareVoice(
            target, conv, idA, "m", binding = binding, bind = bind, register = {}, stopped = stopped,
        )
        ModelRigClient(rig.url("/").toString(), "t").voiceConverseStream(
            "UklGRg==", record = record,
            onTranscript = { out.events.add("t:$it") },
            onChunk = { _, text, _, _, _ -> out.events.add("c:$text") },
            onDone = { reply, _, _ -> out.events.add("d:$reply") },
            onError = { status, _ -> out.events.add("e:$status") },
        )
        return out
    }

    private fun refused(reason: String, block: () -> Unit) {
        try {
            block(); fail("expected $reason")
        } catch (e: ConversationTurnRefusedException) {
            assertEquals(reason, e.reason)
        }
    }

    @Test
    fun aVoiceTurnIsRecordedWithTheSameBody() {
        assertEquals(listOf("t:Hej", "c:Goddag!", "d:Goddag!"), turn().events)
        val recorded = voiceRequests.single()
        assertEquals(conv, recorded.getHeader(ConversationClient.CONVERSATION_HEADER))
        assertEquals(idA, recorded.getHeader(ConversationClient.MESSAGE_HEADER))
        val create = JSONObject(creates.single())
        assertEquals("rig", create.getString("source"))
        assertEquals(RecordedRigTurn.VOICE_PLACEHOLDER, create.getString("title"))
        // Without the conversation API: unrecorded, the same body byte for byte, no create.
        probe = MockResponse().setResponseCode(404)
        assertEquals(listOf("t:Hej", "c:Goddag!", "d:Goddag!"), turn().events)
        val unrecorded = voiceRequests.last()
        assertNull(unrecorded.getHeader(ConversationClient.CONVERSATION_HEADER))
        assertNull(unrecorded.getHeader(ConversationClient.MESSAGE_HEADER))
        assertEquals(recorded.body.clone().readUtf8(), unrecorded.body.clone().readUtf8())
        assertEquals(1, creates.size)
    }

    @Test
    fun theRigsChecksBeforeTheWorkerAreTyped() {
        for ((resp, reason) in listOf(
            MockResponse().setResponseCode(409).setBody("""{"reason":"turn_already_recorded"}""") to ConversationTurnRefusedException.ALREADY_RECORDED,
            MockResponse().setResponseCode(409).setBody("""{"reason":"turn_in_progress"}""") to ConversationTurnRefusedException.IN_PROGRESS,
            MockResponse().setResponseCode(400).setBody("""{"reason":"unrecordable_turn"}""") to ConversationTurnRefusedException.UNRECORDABLE,
            MockResponse().setResponseCode(503) to ConversationTurnRefusedException.STORE_UNAVAILABLE,
            MockResponse().setResponseCode(502) to ConversationTurnRefusedException.UNCERTAIN,
            MockResponse().setResponseCode(410).setBody("proxy") to ConversationTurnRefusedException.REFUSED,
        )) {
            voice = { resp }
            refused(reason) { turn() }
        }
        voice = { MockResponse().setResponseCode(410).setBody(gone) }
        try {
            turn(); fail("the authority's 410")
        } catch (e: ConversationGoneException) {
            assertTrue(e.fromRig)
        }
    }

    // Both-or-none (section 15): a stream that ends without `done` may have been recorded on
    // the rig or not; uncertain, and nothing is saved by the screen. An error line is the
    // rig's own failure (nothing recorded): reported as before.
    @Test
    fun aStreamWithoutDoneIsUncertainAndAnErrorLineIsReported() {
        for (body in listOf(
            "",
            """{"type":"transcript","text":"Hej"}""" + "\n",
            """{"type":"transcript","text":"Hej"}""" + "\n" + """{"type":"chunk","index":0,"text":"Go","audio_base64":""}""" + "\n",
        )) {
            voice = { MockResponse().setBody(body) }
            refused(ConversationTurnRefusedException.UNCERTAIN) { turn() }
        }
        voice = { MockResponse().setBody("""{"type":"transcript","text":"Hej"}""" + "\n" + """{"type":"error","status":502,"detail":"x"}""" + "\n") }
        assertEquals(listOf("t:Hej", "e:502"), turn().events)
    }

    /** Rev. 3 (P2.4a): only a stream the rig's journal sees as complete gives `done`. */
    @Test
    fun aRecordedTurnIsCompleteOnlyAsTheRigSeesIt() {
        val transcript = """{"type":"transcript","text":"Hej"}""" + "\n"
        val after = listOf(
            """{"type":"chunk","index":1,"text":"mere","audio_base64":""}""" + "\n", // a line after done
            "x\n", // an invalid line after done
            """{"type":"error","status":502,"detail":"x"}""" + "\n", // an error after done
        )
        for (extra in after) {
            voice = { MockResponse().setBody(complete + extra) }
            val out = Outcome()
            refused(ConversationTurnRefusedException.UNCERTAIN) { turn(out = out) }
            assertTrue("no done for $extra", out.events.none { it.startsWith("d:") })
        }
        // A broken stream after done: the rig's fate is unknown, nothing is done here.
        val padding = "\n".repeat(complete.length * 2)
        voice = { MockResponse().setBody(complete + padding).setSocketPolicy(okhttp3.mockwebserver.SocketPolicy.DISCONNECT_DURING_RESPONSE_BODY) }
        val cut = Outcome()
        refused(ConversationTurnRefusedException.UNCERTAIN) { turn(out = cut) }
        assertTrue(cut.events.none { it.startsWith("d:") })
        // A done the rig does not record: no words heard, a blank reply, two transcripts.
        for (body in listOf(
            """{"type":"done","reply":"Goddag!","model":"m","via_cloud":false}""" + "\n",
            """{"type":"transcript","text":"  "}""" + "\n" + """{"type":"done","reply":"Goddag!"}""" + "\n",
            transcript + """{"type":"done","reply":"  ","model":"m","via_cloud":false}""" + "\n",
            transcript + transcript + """{"type":"done","reply":"Goddag!"}""" + "\n",
        )) {
            voice = { MockResponse().setBody(body) }
            val out = Outcome()
            refused(ConversationTurnRefusedException.UNCERTAIN) { turn(out = out) }
            assertTrue(out.events.none { it.startsWith("d:") })
        }
        // Blank lines and a clean end after done: complete, done comes at the end.
        voice = { MockResponse().setBody(complete + padding) }
        assertEquals(listOf("t:Hej", "c:Goddag!", "d:Goddag!"), turn().events)
    }

    /** A phone-side database for the receipt: what the rig's journal brought, by client id. */
    private class Held : ConversationSync.Local {
        override fun removedHere(ref: String) = false
        val rows = linkedMapOf<String, String>()
        override fun rigSeq(ref: String, rigKey: String): Long? = 0L
        override fun boundRefs(rigKey: String): List<String> = emptyList()
        override fun markRigDeleted(ref: String, rigKey: String): Boolean = false
        override fun applyFromRig(
            conv: ConversationClient.RemoteConversation, rigKey: String,
            messages: List<ConversationClient.RemoteMessage>, lastSeq: Long,
        ): ConversationSync.Applied {
            messages.forEach { rows[it.clientMessageId] = it.content }
            return ConversationSync.Applied(true, false, messages.size, 0)
        }
    }

    private fun recorded(reply: String) = """{"messages":[""" +
        """{"seq":1,"role":"user","content":"Hej","device_id":"phone","client_message_id":"$idA"},""" +
        """{"seq":2,"role":"assistant","content":"$reply","device_id":"phone","client_message_id":"${ConversationClient.replyMessageId(idA)}"}""" +
        """],"next_after_seq":2,"has_more":false}"""

    /** The turn as the screen runs it: the stream, then the receipt from the rig's journal. */
    private fun storedTurn(): Pair<VoiceReceipt, Map<String, String>> {
        val held = Held()
        turn()
        val receipt = readVoiceReceipt(
            read = {
                ConversationSync.pullOne(
                    ConversationClient(rig.url("/").toString(), "t"), held, rigA,
                    ConversationClient.RemoteConversation(conv, "Hej", "rig", "m", 0),
                ).complete
            },
            user = { idA in held.rows },
            reply = { ConversationClient.replyMessageId(idA) in held.rows },
        )
        return receipt to held.rows
    }

    /**
     * Rev. 4 (P2.4b/P2.4c): streams the phone reads as complete but the rig's journal does not
     * record store nothing; a recorded one is stored as the rig holds it.
     */
    @Test
    fun aRecordedTurnStoresWhatTheRigsJournalHolds() {
        val heard = """{"type":"transcript","text":"Hej"}""" + "\n"
        val done = """{"type":"done","reply":"Goddag!","model":"m","via_cloud":false}""" + "\n"
        for (stream in listOf(
            heard + """{"type":"phase","phase":"thinking"}""" + "\n" + done, // a phase line
            """{"type":"chunk","index":0,"text":"Go","audio_base64":""}""" + "\n" + heard + done, // chunk first
            heard + """{"type":"done","reply":"\u0085","model":"m","via_cloud":false}""" + "\n", // blank to Go only
        )) {
            voice = { MockResponse().setBody(stream) }
            val (receipt, rows) = storedTurn()
            assertEquals("not recorded: $stream", VoiceReceipt.MISSING, receipt)
            assertTrue(rows.isEmpty())
        }
        // Recorded: stored as the rig holds it, its words over the stream's.
        voice = { MockResponse().setBody(complete) }
        journal = { MockResponse().setBody(recorded("Goddag, Anders!")) }
        val (receipt, rows) = storedTurn()
        assertEquals(VoiceReceipt.SAVED, receipt)
        assertEquals(listOf("Hej", "Goddag, Anders!"), rows.values.toList())
        // The rig cannot be read after the turn: nothing stored, the conversation kept (UNREAD).
        journal = { MockResponse().setResponseCode(503) }
        val (unread, none) = storedTurn()
        assertEquals(VoiceReceipt.UNREAD, unread)
        assertTrue(none.isEmpty())
        // Rev. 6 (P2.4f): a 200 that is not a journal page is not a complete read: unread.
        for (bad in listOf("{}", """{"messages":[]}""", """{"messages":[],"has_more":true}""")) {
            journal = { MockResponse().setBody(bad) }
            assertEquals(bad, VoiceReceipt.UNREAD, storedTurn().first)
        }
        // Rev. 7 (P2.4g): another device's message at seq 3 with 1 and 2 missing: unread, not missing.
        val gap = """{"messages":[{"seq":3,"role":"user","content":"En anden","device_id":"pc","client_message_id":"dddddddd-0000-4000-8000-000000000003"}],"next_after_seq":3,"has_more":false}"""
        journal = { MockResponse().setBody(gap) }
        assertEquals(VoiceReceipt.UNREAD, storedTurn().first)
        // Rev. 5 (P2.4e): the transcript kept alone (section 15's crash case): kept, not saved.
        val userOnly = """{"messages":[{"seq":1,"role":"user","content":"Hej","device_id":"phone","client_message_id":"$idA"}],"next_after_seq":1,"has_more":false}"""
        journal = { MockResponse().setBody(userOnly) }
        val (partial, half) = storedTurn()
        assertEquals(VoiceReceipt.PARTIAL, partial)
        assertEquals(listOf("Hej"), half.values.toList())
        // Rev. 5 (P2.4d): page one comes, page two fails: kept, not saved and not missing.
        val firstPage = userOnly.replace("\"has_more\":false", "\"has_more\":true")
        val pages = java.util.concurrent.atomic.AtomicInteger()
        journal = { if (pages.getAndIncrement() == 0) MockResponse().setBody(firstPage) else MockResponse().setResponseCode(503) }
        assertEquals(VoiceReceipt.PARTIAL, storedTurn().first)
        // A journal page that names neither message and says there is more, then fails: unread.
        pages.set(0)
        val otherFirst = """{"messages":[{"seq":1,"role":"user","content":"Før","device_id":"pc","client_message_id":"99999999-2222-4333-8444-555555555555"}],"next_after_seq":1,"has_more":true}"""
        journal = { if (pages.getAndIncrement() == 0) MockResponse().setBody(otherFirst) else MockResponse().setResponseCode(503) }
        assertEquals(VoiceReceipt.UNREAD, storedTurn().first)
        // Blank to Kotlin only (U+001C): the phone refuses the stream; nothing is stored, the
        // next sync brings what the rig recorded.
        voice = { MockResponse().setBody(heard + """{"type":"done","reply":"\u001c","model":"m","via_cloud":false}""" + "\n") }
        refused(ConversationTurnRefusedException.UNCERTAIN) { turn() }
    }

    @Test
    fun anUnrecordedTurnStillEndsAtDone() {
        probe = MockResponse().setResponseCode(404)
        voice = { MockResponse().setBody(complete + "x\n" + """{"type":"chunk","index":1,"text":"mere","audio_base64":""}""" + "\n") }
        assertEquals(listOf("t:Hej", "c:Goddag!", "d:Goddag!"), turn().events)
        voice = { MockResponse().setBody("""{"type":"done","reply":"  "}""" + "\n") }
        assertEquals(listOf("d:  "), turn().events)
    }

    @Test
    fun anUnrecordedVoiceTurnFailsAsBefore() {
        probe = MockResponse().setResponseCode(404)
        voice = { MockResponse().setResponseCode(502) }
        try {
            turn(); fail("expected the old error")
        } catch (e: ConversationTurnRefusedException) {
            fail("an unrecorded turn is not typed as the authority's: ${e.reason}")
        } catch (e: ModelRigException) {
            assertTrue(e.message.orEmpty().contains("voice stream failed (502)"))
        }
        voice = { MockResponse().setBody("""{"type":"transcript","text":"Hej"}""" + "\n") }
        try {
            turn(); fail("a cut stream")
        } catch (e: ConversationTurnRefusedException) {
            fail("an unrecorded turn is not typed: ${e.reason}")
        } catch (e: ModelRigException) {
            assertTrue(e.message.orEmpty().contains("afbrudt"))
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
        refused(ConversationTurnRefusedException.OTHER_RIG) { turn(bind = { false }) }
        assertTrue("no create and no audio after a bind that did not take: $seen", creates.isEmpty() && voiceRequests.isEmpty())
        for (after in listOf(RecordedRigTurn.Binding.Bound("rig-b"), RecordedRigTurn.Binding.DeletedOnRig)) {
            var n = 0
            runCatching { turn(binding = { if (n++ == 0) RecordedRigTurn.Binding.Unbound else after }) }
            assertTrue("$after: $seen", voiceRequests.isEmpty())
        }
        assertEquals(3, turn(binding = { RecordedRigTurn.Binding.Bound(rigA) }).events.size)
    }

    // Review mutation: the preflight's calls are handed to the voice turn's Stop.
    @Test
    fun thePreflightsCallsReachTheVoiceTurnsStop() {
        val registered = mutableListOf<okhttp3.Call>()
        val target = RecordedRigTurn.Target(rig.url("/").toString(), "t")
        RecordedRigTurn.prepareVoice(target, conv, idA, "m", { RecordedRigTurn.Binding.Unbound }, { true },
            register = { registered.add(it) }, stopped = { false })
        assertEquals("the probe and the create", 2, registered.size)
    }

    @Test
    fun stopBeforeOrDuringThePreflightSendsNoAudio() {
        try {
            turn(stopped = { true }); fail("stopped")
        } catch (e: java.io.IOException) {
            assertEquals("Canceled", e.message)
        }
        assertTrue(seen.isEmpty())
        var stop = false
        onCreate = { stop = true }
        try {
            turn(stopped = { stop }); fail("stopped during the create")
        } catch (e: java.io.IOException) {
            assertEquals("Canceled", e.message)
        }
        assertTrue("no audio after Stop: $seen", voiceRequests.isEmpty())
    }

    // The voice screen: the conversation exists before the turn, the turn is prepared and sent
    // with its record, and the finished pair is saved under the turn's ids (a source check).
    @Test
    fun theVoiceScreenRecordsTheTurn() {
        val ui = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val prepare = ui.indexOf("RecordedRigTurn.prepareVoice(")
        val send = ui.indexOf(".voiceConverseStream(")
        val made = ui.indexOf("madeForTurn = made")
        assertTrue(made in 0 until prepare && prepare < send)
        assertTrue(ui.contains("record = voiceRecord,"))
        // Rev. 4: a recorded turn is saved by the rig's receipt; an unrecorded one by its own
        // save, without the turn's ids. No path stores the turn's ids from the phone's stream.
        assertTrue(ui.contains("savedTurn = r != dk.ternedal.modelrig.logic.VoiceReceipt.MISSING"))
        assertTrue(ui.contains("savedTurn = db.addCompletedVoiceTurn(turnConv, transcriptText, finalReply, cloud = cloudReply?.second) !="))
        assertFalse(ui.contains("userMessageId = voiceUserId)"))
        assertEquals("two assignments besides the declaration", 2, Regex("""(?<!var )savedTurn = """).findAll(ui).count())
        val receipt = ui.indexOf("dk.ternedal.modelrig.logic.readVoiceReceipt(")
        assertTrue(receipt > ui.indexOf("val saved = if (turnRecorded) {"))
        val call = ui.substring(receipt, receipt + 2200)
        assertTrue(call.contains("ConversationSync.pullOne("))
        // Rev. 5: the read counts only when complete, and both ids are checked.
        assertTrue(call.contains("rigKey != null && ref != null &&"))
        assertTrue(call.contains(").complete"))
        assertTrue(call.contains("user = { db.hasClientMessage(turnConv, voiceUserId) }"))
        val replyCheck = Regex("""reply = \{\s*db\.hasClientMessage\(\s*turnConv, dk\.ternedal\.modelrig\.net\.ConversationClient\.replyMessageId\(voiceUserId\),\s*\)\s*\},""")
        assertTrue("the reply check is the whole lambda", replyCheck.containsMatchIn(call))
        assertEquals("one voice call", 1, Regex("""\.voiceConverseStream\(""").findAll(ui).count())
        // (P2.3) the screen lets go of a removed conversation it still shows.
        assertTrue(ui.contains("turnRecorded = voiceRecord != null"))
        // Rev. 3 (P2.3a): removal and release run inside removeEmptyVoiceConversation.
        val removal = ui.indexOf("dk.ternedal.modelrig.logic.removeEmptyVoiceConversation(")
        assertTrue(ui.substring(removal, removal + 200).contains("Dispatchers.IO, { db.deleteConversationIfEmpty(made) },"))
        assertFalse("no unshielded removal is left", ui.contains("runCatching { db.deleteConversationIfEmpty(made) }"))
        val release = ui.indexOf("releaseRemovedVoiceConversation(", removal)
        assertTrue(removal >= 0 && release > removal)
        // P2.3a on #2824: the chat lets go here; the app itself, wherever it is by then, before that.
        assertTrue(ui.substring(removal, release).contains("if (removed) onConvGone(made)"))
        assertTrue(ui.substring(release, release + 400).contains("messages.clear(); convId = null\n"))
    }
}
