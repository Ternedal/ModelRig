package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.CloudClient
import dk.ternedal.modelrig.net.ConversationClient
import dk.ternedal.modelrig.net.ConversationTurnRefusedException
import dk.ternedal.modelrig.net.ModelRigClient
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.mockwebserver.SocketPolicy
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.util.Collections
import java.util.concurrent.TimeUnit

/**
 * U1-S3 (ChatGPT P2.3/P2.5a/P2.5b on #2610): the turn send and retry share
 * ([RecordedRigTurn]), against a MockWebServer rig and cloud. What goes out is read off the
 * wire: which paths the rig saw, what the chat and the cloud were sent.
 */
class RecordedRigTurnTest {
    private lateinit var rig: MockWebServer
    private lateinit var cloud: MockWebServer
    private val conv = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    private val idA = "11111111-2222-4333-8444-555555555555"
    private val rigA = "rig-a"
    private val seen = Collections.synchronizedList(mutableListOf<String>())
    private val chatBodies = Collections.synchronizedList(mutableListOf<RecordedRequest>())
    private var probe: MockResponse = MockResponse().setBody("""{"conversations":[],"has_more":false}""")
    private var chat: MockResponse = MockResponse().setResponseCode(500)
    private var onCreate: () -> Unit = {}
    private val stop = RecordedRigTurn.Stop()

    @Before
    fun setUp() {
        rig = MockWebServer().apply {
            dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val path = request.path.orEmpty()
                    seen.add("${request.method} ${path.substringBefore('?')}")
                    return when {
                        request.method == "GET" && path.startsWith("/api/v1/conversations?") -> probe
                        request.method == "PUT" -> { onCreate(); MockResponse().setResponseCode(201).setBody("{}") }
                        path == "/api/v1/chat" -> { chatBodies.add(request); chat }
                        else -> MockResponse().setResponseCode(404)
                    }
                }
            }
            start()
        }
        cloud = MockWebServer().apply { start() }
    }

    @After
    fun tearDown() {
        rig.shutdown()
        cloud.shutdown()
    }

    private fun stream(text: String) = MockResponse().setBody(
        """{"message":{"role":"assistant","content":"$text"},"done":false}""" + "\n" + """{"done":true}""" + "\n",
    )

    private fun run(
        history: List<Pair<String, String>> = listOf("user" to "A"),
        boundRigKey: String? = null,
        checkpoint: (String) -> Unit = {},
        out: StringBuilder = StringBuilder(),
    ): Boolean = RecordedRigTurn.run(
        conversations = ConversationClient(rig.url("/").toString(), "t"),
        conversationRef = conv, userMessageId = idA, userText = history.last().second, model = "qwen",
        rigKey = rigA,
        boundRigKey = { boundRigKey },
        bind = { true },
        stop = stop,
        optedIn = { true },
        chat = { recorded, register, onEmit ->
            ModelRigClient(rig.url("/").toString(), "t").chatStream(
                "qwen", history, registerCall = register, record = recorded,
                onDelta = { d -> onEmit(); out.append(d) },
            )
        },
        cloud = { register ->
            CloudClient("k", cloud.url("/").toString()).chatStream("m", history, registerCall = register) { out.append(it) }
        },
        checkpoint = checkpoint,
    )

    private fun expectStopped(block: () -> Unit) {
        try {
            block()
            fail("a stopped turn must not go on")
        } catch (e: java.io.IOException) {
            assertEquals("Canceled", e.message)
        }
        assertTrue("no chat after Stop: $seen", seen.none { it.endsWith("/api/v1/chat") })
        assertEquals("no cloud after Stop", 0, cloud.requestCount)
    }

    // P2.5b: Stop pressed before the turn's first call (while the phone saves the message).
    @Test
    fun stopBeforeAnyCallSendsNothing() {
        stop.stop()
        expectStopped { run() }
        assertTrue(seen.isEmpty())
    }

    // P2.5b: Stop lands after the probe answered, before the create (no call is open).
    @Test
    fun stopAfterTheProbeBeforeTheCreate() {
        expectStopped { run(checkpoint = { if (it == "bind") stop.stop() }) }
        assertEquals(listOf("GET /api/v1/conversations"), seen.toList())
    }

    // P2.5b: Stop while the create is held on the rig.
    @Test
    fun stopWhileTheCreateIsHeld() {
        onCreate = { stop.stop() }
        expectStopped { run() }
        assertTrue(seen.any { it.startsWith("PUT") })
    }

    // P2.5b: Stop after the create, before the chat call exists.
    @Test
    fun stopAfterTheCreateBeforeTheChat() {
        expectStopped { run(checkpoint = { if (it == "before-chat") stop.stop() }) }
        assertTrue(seen.any { it.startsWith("PUT") })
    }

    // P2.5b: Stop after the rig failed and before the cloud call: the cloud call is cancelled
    // before anything is sent (unrecorded turn, rig without conversations).
    @Test
    fun stopBeforeTheFallbackSendsNothingToTheCloud() {
        probe = MockResponse().setResponseCode(404)
        chat = MockResponse().setResponseCode(500)
        val result = runCatching { RecordedRigTurn.run(
            conversations = ConversationClient(rig.url("/").toString(), "t"),
            conversationRef = conv, userMessageId = idA, userText = "A", model = "qwen",
            rigKey = rigA, boundRigKey = { null }, bind = { true }, stop = stop, optedIn = { stop.stop(); true },
            chat = { recorded, register, onEmit ->
                ModelRigClient(rig.url("/").toString(), "t").chatStream("qwen", listOf("user" to "A"),
                    registerCall = register, record = recorded, onDelta = { onEmit() })
            },
            cloud = { register -> CloudClient("k", cloud.url("/").toString()).chatStream("m", listOf("user" to "A"), registerCall = register) {} },
        ) }
        assertTrue("stopped, got $result", result.isFailure)
        assertEquals(0, cloud.requestCount)
    }

    // P2.5a: a conversation bound to another rig sends nothing here -- however this rig's
    // probe would have answered -- and never reaches the cloud.
    @Test
    fun anotherRigsConversationSendsNothingHere() {
        for (p in listOf(
            MockResponse().setBody("""{"conversations":[],"has_more":false}"""),
            MockResponse().setResponseCode(404),
            MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AT_START),
        )) {
            probe = p
            try {
                run(history = listOf("user" to "fra A", "assistant" to "svar fra A", "user" to "ny"), boundRigKey = "rig-b")
                fail("must not be sent")
            } catch (e: ConversationTurnRefusedException) {
                assertEquals(ConversationTurnRefusedException.OTHER_RIG, e.reason)
            }
        }
        assertTrue(seen.isEmpty())
        assertEquals(0, cloud.requestCount)
    }

    // An unbound conversation (O6) and one bound to this rig go on as before.
    @Test
    fun anUnboundOrOwnConversationIsSent() {
        chat = stream("svar")
        val out = StringBuilder()
        assertFalse(run(boundRigKey = null, out = out))
        assertEquals("svar", out.toString())
        chat = stream("igen")
        assertFalse(run(boundRigKey = rigA))
    }

    // P2.3 through the shared turn: retrying A after B also failed sends A -- the body's last
    // user message, the client id header and the cloud's current message all agree.
    @Test
    fun aRetryOfAnOlderMessageSendsThatMessage() {
        data class M(val role: String, val text: String, val error: Boolean = false)
        val screen = listOf(M("user", "A"), M("assistant", "fejl", true), M("user", "B"), M("assistant", "fejl", true))
        val history = TurnHistory.forRetry(screen, 1) { it.error }.map { it.role to it.text }

        chat = stream("svar")
        run(history = history)
        val sent = chatBodies.last()
        assertEquals(idA, sent.getHeader(ConversationClient.MESSAGE_HEADER))
        assertEquals(conv, sent.getHeader(ConversationClient.CONVERSATION_HEADER))
        val msgs = JSONObject(sent.body.readUtf8()).getJSONArray("messages")
        val last = msgs.getJSONObject(msgs.length() - 1)
        assertEquals("user", last.getString("role"))
        assertEquals("A", last.getString("content"))
        assertFalse(sent.toString() + msgs, msgs.toString().contains("\"B\""))

        // Unrecorded rig, rig fails: the fallback's current message is A as well.
        probe = MockResponse().setResponseCode(404)
        chat = MockResponse().setResponseCode(500)
        cloud.enqueue(stream("sky"))
        assertTrue(run(history = history))
        val cloudBody = cloud.takeRequest(5, TimeUnit.SECONDS)!!.body.readUtf8()
        assertTrue(cloudBody, cloudBody.contains("\"A\""))
        assertFalse(cloudBody, cloudBody.contains("\"B\""))
    }
}
