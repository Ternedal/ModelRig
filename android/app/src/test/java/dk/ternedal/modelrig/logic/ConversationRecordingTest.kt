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
        enqueue(410)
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
                        CloudClient("k", cloud.url("/").toString()).chatStream("m", listOf("user" to "Hej"), registerCall = register) {}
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
}
