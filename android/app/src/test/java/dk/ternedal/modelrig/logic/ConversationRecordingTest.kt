package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.CloudClient
import dk.ternedal.modelrig.net.ConversationClient
import dk.ternedal.modelrig.net.ConversationGoneException
import dk.ternedal.modelrig.net.ConversationTurnRefusedException
import dk.ternedal.modelrig.net.ModelRigClient
import dk.ternedal.modelrig.net.RecordedTurn
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test

/**
 * Unified U1-S3a: when a turn is written to the rig's conversation authority (O5, O6),
 * and that a recorded turn the rig would not run is never answered by the cloud.
 */
class ConversationRecordingTest {
    private lateinit var rig: MockWebServer
    private lateinit var cloud: MockWebServer
    private val conv = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    private val userId = "11111111-2222-4333-8444-555555555555"

    @Before
    fun setUp() {
        rig = MockWebServer().apply { start() }
        cloud = MockWebServer().apply { start() }
    }

    @After
    fun tearDown() {
        rig.shutdown()
        cloud.shutdown()
    }

    private fun client() = ConversationClient(rig.url("/").toString(), "t")
    private fun enqueue(status: Int, body: String = "") = rig.enqueue(MockResponse().setResponseCode(status).setBody(body))
    private fun forRig(text: String = "Hej", ref: String? = conv) =
        ConversationRecording.forRigTurn(client(), ref, userId, text, "Hej", "rig", "qwen")

    // O6: the rig's switch decides. Off, out of reach or not paired: nothing recorded,
    // and the chat goes on as before.
    @Test
    fun aRigWithoutConversationsRecordsNothing() {
        for (status in listOf(404, 503, 401)) {
            enqueue(status)
            assertNull("HTTP $status", forRig())
        }
        assertNull(ConversationRecording.forRigTurn(ConversationClient("http://127.0.0.1:1", null), conv, userId, "Hej", "t", "rig", "m"))
        assertEquals("only the probes", 3, rig.requestCount)
    }

    @Test
    fun anImageOnlyTurnOrAConversationWithoutARigIdIsNotRecorded() {
        assertNull(forRig(text = "  "))
        assertNull(forRig(ref = null))
        assertEquals("not even probed", 0, rig.requestCount)
    }

    @Test
    fun aRigTurnEnsuresTheConversationThenNamesIt() {
        enqueue(200, """{"conversations":[]}""")
        enqueue(201)
        assertEquals(RecordedTurn(conv, userId), forRig())
        assertEquals("/api/v1/conversations?limit=1", rig.takeRequest().path)
        assertEquals("PUT", rig.takeRequest().method)
    }

    // Once the rig keeps conversations it fails closed: no unrecorded turn beside the history.
    @Test
    fun aConversationThatCannotBeKeptStopsTheTurn() {
        enqueue(200, """{"conversations":[]}""")
        enqueue(410, """{"error":"conversation deleted"}""")
        try {
            forRig(); fail("deleted conversation")
        } catch (_: ConversationGoneException) {
        }
        enqueue(200, """{"conversations":[]}""")
        enqueue(507)
        try {
            forRig(); fail("a conversation the rig cannot create")
        } catch (e: ConversationTurnRefusedException) {
            assertEquals(ConversationTurnRefusedException.STORE_UNAVAILABLE, e.reason)
        }
    }

    // O5: the cloud's answer goes to the rig afterwards, user message first, the reply
    // under the id the rig would give it.
    @Test
    fun aCloudTurnIsWrittenToTheRigAfterwards() {
        enqueue(200, """{"conversations":[]}""")
        enqueue(201)
        enqueue(201)
        enqueue(201)
        assertTrue(ConversationRecording.recordCloudTurn(client(), conv, userId, "Hej", "Svar fra skyen", "Hej", "cloud", "gpt"))
        rig.takeRequest()
        rig.takeRequest()
        val user = JSONObject(rig.takeRequest().body.readUtf8())
        val reply = JSONObject(rig.takeRequest().body.readUtf8())
        assertEquals(userId, user.getString("client_message_id"))
        assertEquals("Hej", user.getString("content"))
        assertEquals(ConversationClient.replyMessageId(userId), reply.getString("client_message_id"))
        assertEquals("assistant", reply.getString("role"))
        assertEquals("Svar fra skyen", reply.getString("content"))
    }

    /** U5-V5c: only a reply the rig stores now is known to be this answer; a replay may be the rig's own. */
    @Test
    fun onlyAReplyStoredAsNewIsKnownToBeTheClouds() {
        for ((status, isNew) in listOf(201 to true, 200 to false, 409 to false, 507 to false)) {
            enqueue(200, """{"conversations":[]}""")
            enqueue(201)
            enqueue(200) // the user's line may be a replay: it says nothing about the reply
            enqueue(status)
            var stored = 0
            val done = ConversationRecording.recordCloudTurn(client(), conv, userId, "Hej", "Svar", "Hej", "cloud", "gpt", onReplyStored = { stored++ })
            assertEquals("$status", (status <= 201) to (if (isNew) 1 else 0), done to stored)
        }
    }

    @Test
    fun aCloudTurnThatCannotBeWrittenIsReportedNotThrown() {
        enqueue(404)
        assertFalse(ConversationRecording.recordCloudTurn(client(), conv, userId, "Hej", "Svar", "Hej", "cloud", "gpt"))
        enqueue(200, """{"conversations":[]}""")
        enqueue(201)
        enqueue(507)
        assertFalse(ConversationRecording.recordCloudTurn(client(), conv, userId, "Hej", "Svar", "Hej", "cloud", "gpt"))
        assertFalse(ConversationRecording.recordCloudTurn(client(), conv, userId, "Hej", "  ", "Hej", "cloud", "gpt"))
    }

    // A recorded turn the rig would not run is the rig deciding: never the cloud's to answer.
    @Test
    fun aRefusedRecordedTurnIsNotAnsweredByTheCloud() {
        val bodies = listOf(
            409 to """{"reason":"turn_already_recorded"}""",
            409 to """{"reason":"turn_in_progress"}""",
            400 to """{"reason":"unrecordable_turn"}""",
            503 to """{"error":"conversation store unavailable; nothing was sent"}""",
            410 to """{"error":"conversation deleted"}""",
            // P2.4: the authority's answers without a known reason are still the rig deciding.
            409 to "",
            409 to """{"reason":"something_new"}""",
            400 to "",
            400 to "not json",
            401 to "",
            403 to "",
            404 to "",
            413 to "",
            507 to """{"error":"conversation budget exhausted"}""",
        )
        for ((status, body) in bodies) {
            enqueue(status, body)
            var cloudEntered = 0
            try {
                CloudFallbackPolicy.runLocalFirst(
                    hasCloudKey = true,
                    optedIn = { true },
                    register = {},
                    rig = { register, onEmit ->
                        ModelRigClient(rig.url("/").toString(), "t").chatStream(
                            "qwen", listOf("user" to "Hej"), registerCall = register,
                            record = RecordedTurn(conv, userId), onDelta = { onEmit() },
                        )
                    },
                    cloud = { register ->
                        cloudEntered++
                        CloudClient("k", cloud.url("/").toString()).chatStream("m", listOf("user" to "Hej"), registerCall = register, onDelta = dk.ternedal.modelrig.logic.CloudWords(false, {}, {}))
                    },
                )
                fail("HTTP $status must not be answered")
            } catch (e: RuntimeException) {
                assertTrue("HTTP $status: ${e::class.simpleName}", e is ConversationTurnRefusedException || e is ConversationGoneException)
            }
            assertEquals("HTTP $status reached the cloud", 0, cloudEntered)
        }
        assertEquals(0, cloud.requestCount)
    }

    private fun localFirst(record: RecordedTurn?, onCloud: () -> Unit): Boolean =
        CloudFallbackPolicy.runLocalFirst(
            hasCloudKey = true,
            optedIn = { true },
            register = {},
            rig = { register, onEmit ->
                ModelRigClient(rig.url("/").toString(), "t").chatStream(
                    "qwen", listOf("user" to "Hej"), registerCall = register,
                    record = record, onDelta = { onEmit() },
                )
            },
            cloud = { register ->
                onCloud()
                CloudClient("k", cloud.url("/").toString()).chatStream("m", listOf("user" to "Hej"), registerCall = register, onDelta = dk.ternedal.modelrig.logic.CloudWords(false, {}, {}))
            },
        )

    private fun cloudAnswers() = cloud.enqueue(MockResponse().setBody(
        """{"message":{"role":"assistant","content":"svar"},"done":false}""" + "\n" + """{"done":true}""" + "\n",
    ))

    // P2.4: a broken connection before any answer may still be a turn the rig runs or has
    // recorded. Not evidence the rig is down: no cloud answer, the user retries the same id.
    @Test
    fun aBrokenConnectionOnARecordedTurnIsNotAnsweredByTheCloud() {
        rig.enqueue(MockResponse().setSocketPolicy(okhttp3.mockwebserver.SocketPolicy.DISCONNECT_AFTER_REQUEST))
        var cloudEntered = 0
        try {
            localFirst(RecordedTurn(conv, userId)) { cloudEntered++ }
            fail("must not be answered")
        } catch (e: ConversationTurnRefusedException) {
            assertEquals(ConversationTurnRefusedException.UNCERTAIN, e.reason)
        }
        assertEquals(0, cloudEntered)
        assertEquals(0, cloud.requestCount)
    }

    // P2.4a/b: no 5xx and no ambiguous 200 stream is evidence that a recorded turn was left
    // unanswered and unrecorded, so none of them reaches the cloud.
    @Test
    fun anyOtherPreOutputEndOfARecordedTurnIsUncertainNotTheCloud() {
        val answers = listOf(
            MockResponse().setResponseCode(500).setBody("""{"error":"conversation write failed"}"""),
            MockResponse().setResponseCode(500),
            MockResponse().setResponseCode(502).setBody("<html>bad gateway</html>"),
            MockResponse().setResponseCode(504),
            MockResponse().setResponseCode(599),
            MockResponse().setResponseCode(200), // empty 200 body
            MockResponse().setResponseCode(200).setBody("""{"error":"model failed"}""" + "\n"),
            MockResponse().setResponseCode(200).setBody("""{"type":"error","detail":"x"}""" + "\n"),
            MockResponse().setResponseCode(200).setBody("""{"phase":"thinking"}""" + "\n"), // cut: no content, no done
        )
        for ((n, answer) in answers.withIndex()) {
            rig.enqueue(answer)
            var cloudEntered = 0
            try {
                localFirst(RecordedTurn(conv, userId)) { cloudEntered++ }
                fail("answer $n must not be answered")
            } catch (e: ConversationTurnRefusedException) {
                assertEquals("answer $n", ConversationTurnRefusedException.UNCERTAIN, e.reason)
            }
            assertEquals("answer $n reached the cloud", 0, cloudEntered)
        }
        assertEquals(0, cloud.requestCount)
    }

    // The egress refusal (#2576) keeps its own type on a recorded turn; never the cloud.
    @Test
    fun theEgressRefusalKeepsItsTypeOnARecordedTurn() {
        rig.enqueue(MockResponse().setResponseCode(200)
            .setBody("""{"error":"refused","reason":"egress_lock_unverified","status":403}""" + "\n"))
        var cloudEntered = 0
        try {
            localFirst(RecordedTurn(conv, userId)) { cloudEntered++ }
            fail("must not be answered")
        } catch (_: dk.ternedal.modelrig.net.RigRefusedException) {
            // expected
        }
        assertEquals(0, cloudEntered)
    }

    // An unrecorded turn keeps the opt-in fallback, as before U1.
    @Test
    fun anUnrecordedTurnStillFallsBack() {
        for (status in listOf(409, 500, 502, 507)) {
            enqueue(status)
            cloudAnswers()
            assertTrue("unrecorded HTTP $status", localFirst(null) {})
        }
        rig.enqueue(MockResponse().setResponseCode(200))
        cloudAnswers()
        assertTrue("unrecorded empty 200", localFirst(null) {})
    }

    // P2.5: Stop during the preflight cancels the probe, and the turn goes no further.
    @Test
    fun stopDuringThePreflightEndsTheTurn() {
        rig.enqueue(MockResponse().setBody("""{"enabled":true}""").setHeadersDelay(2, java.util.concurrent.TimeUnit.SECONDS))
        try {
            ConversationRecording.forRigTurn(client(), conv, userId, "Hej", "Hej", "rig", "qwen",
                register = { call -> call.cancel() })
            fail("a stopped preflight must not go on")
        } catch (e: java.io.IOException) {
            assertEquals("Canceled", e.message)
        }
        assertTrue(rig.requestCount <= 1)
    }

    // P2.5a.2: this rig keeps conversations and the conversation cannot be bound to it:
    // the turn stops (no create, no silent unrecorded chat). A cloud turn is not written.
    @Test
    fun aConversationThatCannotBeBoundHereStopsTheTurn() {
        enqueue(200, """{"enabled":true}""")
        try {
            ConversationRecording.forRigTurn(client(), conv, userId, "Hej", "Hej", "rig", "qwen",
                boundToThisRig = { false })
            fail("must not go on unrecorded")
        } catch (e: ConversationTurnRefusedException) {
            assertEquals(ConversationTurnRefusedException.OTHER_RIG, e.reason)
        }
        assertEquals(1, rig.requestCount)
        assertFalse(ConversationRecording.recordCloudTurn(client(), conv, userId, "Hej", "Svar", "Hej", "cloud", "gpt",
            boundToThisRig = { false }))
    }

    // U1-S3c (P2.3 on #2629, rev. 2): the rig's 410 while a cloud turn is written there marks
    // the conversation only when the authority's own read confirms it; another 410, or a 410
    // the authority does not confirm (a forwarded copy of its body), does not.
    @Test
    fun theRigsOwn410OnACloudTurnIsReported() {
        var gone = 0
        val gone410 = """{"error":"conversation deleted"}"""
        enqueue(200, """{"conversations":[],"has_more":false}""")
        enqueue(410, gone410)
        enqueue(410, gone410) // the authority's own read: deleted
        assertFalse(ConversationRecording.recordCloudTurn(client(), conv, userId, "Hej", "Svar", "Hej", "cloud", "gpt", onGone = { gone++ }))
        assertEquals(1, gone)
        enqueue(200, """{"conversations":[],"has_more":false}""")
        enqueue(201)
        enqueue(410, gone410)
        enqueue(200, """{"id":"$conv"}""") // the authority's own read: it is there
        assertFalse(ConversationRecording.recordCloudTurn(client(), conv, userId, "Hej", "Svar", "Hej", "cloud", "gpt", onGone = { gone++ }))
        enqueue(200, """{"conversations":[],"has_more":false}""")
        enqueue(201)
        enqueue(410, """{"error":"something else"}""")
        assertFalse(ConversationRecording.recordCloudTurn(client(), conv, userId, "Hej", "Svar", "Hej", "cloud", "gpt", onGone = { gone++ }))
        assertEquals(1, gone)
    }

    // U1-S3c (P2.3 on #2629, rev. 2): a marked conversation sends nothing; a mark that lands
    // between the requests stops the rest.
    @Test
    fun aMarkedConversationWritesNothingBack() {
        val before = rig.requestCount
        assertFalse(ConversationRecording.recordCloudTurn(client(), conv, userId, "Hej", "Svar", "Hej", "cloud", "gpt", stillWritable = { false }))
        assertEquals(0, rig.requestCount - before)
        // Checks: before availability, before the binding, after it, before each append.
        for ((passes, requests) in listOf(1 to 1, 2 to 1, 3 to 2, 4 to 3)) {
            val server = MockWebServer().apply { start() }
            try {
                server.enqueue(MockResponse().setBody("""{"conversations":[],"has_more":false}"""))
                repeat(3) { server.enqueue(MockResponse().setResponseCode(201)) }
                var checks = 0
                assertFalse(ConversationRecording.recordCloudTurn(ConversationClient(server.url("/").toString(), "t"),
                    conv, userId, "Hej", "Svar", "Hej", "cloud", "gpt", stillWritable = { checks++ < passes }))
                // The mark lands after `passes` checks; the requests made before it are all.
                assertEquals("passes=$passes", requests, server.requestCount)
            } finally {
                server.shutdown()
            }
        }
    }

    // U1-S3c (P2.3 on #2629, rev. 3): the binding succeeds, then the mark lands before the
    // next request: nothing is created or appended.
    @Test
    fun aMarkWhileTheBindingIsReadStopsTheWriteback() {
        val server = MockWebServer().apply { start() }
        try {
            server.enqueue(MockResponse().setBody("""{"conversations":[],"has_more":false}"""))
            repeat(3) { server.enqueue(MockResponse().setResponseCode(201)) }
            var marked = false
            assertFalse(ConversationRecording.recordCloudTurn(ConversationClient(server.url("/").toString(), "t"),
                conv, userId, "Hej", "Svar", "Hej", "cloud", "gpt",
                boundToThisRig = { marked = true; true }, stillWritable = { !marked }))
            assertEquals("availability only", 1, server.requestCount)
        } finally {
            server.shutdown()
        }
    }
}
