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
    private val token = "t"
    private val rigA = ConversationSync.rigKey("t")!!
    private fun target() = RecordedRigTurn.Target(rig.url("/").toString(), token)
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
                        path == "/healthz" -> MockResponse().setBody("ok")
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
        binding: () -> RecordedRigTurn.Binding = { boundRigKey?.let { RecordedRigTurn.Binding.Bound(it) } ?: RecordedRigTurn.Binding.Unbound },
        bind: () -> Boolean = { true },
    ): Boolean = RecordedRigTurn.run(
        target = target(),
        conversationRef = conv, userMessageId = idA, userText = history.last().second, model = "qwen",
        binding = binding,
        bind = bind,
        stop = stop,
        optedIn = { true },
        chat = { client, recorded, register, onEmit ->
            client.chatStream(
                "qwen", history, registerCall = register, record = recorded,
                onDelta = { d -> onEmit(); out.append(d) },
            )
        },
        cloud = { register ->
            CloudClient("k", cloud.url("/").toString()).chatStream("m", history, registerCall = register, onDelta = dk.ternedal.modelrig.logic.CloudWords(false, {}, { out.append(it) }))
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
            target = target(),
            conversationRef = conv, userMessageId = idA, userText = "A", model = "qwen",
            binding = { RecordedRigTurn.Binding.Unbound }, bind = { true }, stop = stop, optedIn = { stop.stop(); true },
            chat = { client, recorded, register, onEmit ->
                client.chatStream("qwen", listOf("user" to "A"),
                    registerCall = register, record = recorded, onDelta = { onEmit() })
            },
            cloud = { register -> CloudClient("k", cloud.url("/").toString()).chatStream("m", listOf("user" to "A"), registerCall = register, onDelta = dk.ternedal.modelrig.logic.CloudWords(false, {}, {})) },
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

    private fun expectRefused(reason: String, block: () -> Unit) {
        try {
            block()
            fail("must not be sent")
        } catch (e: ConversationTurnRefusedException) {
            assertEquals(reason, e.reason)
        }
        assertTrue("no chat: $seen", seen.none { it.endsWith("/api/v1/chat") })
        assertEquals("no cloud", 0, cloud.requestCount)
    }

    // P2.5a.2: the probe says this rig keeps conversations, but another rig won the binding
    // meanwhile (a sync): the turn stops -- not a silent unrecorded chat, not the cloud.
    @Test
    fun aBindingLostDuringThePreflightStopsTheTurn() {
        expectRefused(ConversationTurnRefusedException.OTHER_RIG) { run(bind = { false }) }
        assertEquals(listOf("GET /api/v1/conversations"), seen.toList())
    }

    // P2.5a.2: this rig does not keep conversations (404), and the conversation was bound to
    // another rig while the probe ran: re-checked before the chat.
    @Test
    fun aBindingChangedDuringAnOffProbeStopsTheTurn() {
        probe = MockResponse().setResponseCode(404)
        var probed = false
        expectRefused(ConversationTurnRefusedException.OTHER_RIG) {
            run(
                binding = { if (probed) RecordedRigTurn.Binding.Bound("rig-b") else RecordedRigTurn.Binding.Unbound },
                checkpoint = { if (it == "before-chat") probed = true },
            )
        }
    }

    // P2.5a.2: the conversation was deleted on the phone while the turn ran.
    @Test
    fun aGoneConversationSendsNothing() {
        expectRefused(ConversationTurnRefusedException.REFUSED) { run(binding = { RecordedRigTurn.Binding.Gone }) }
        // U1-S3c: a conversation deleted on the rig sends nothing, to the rig or the cloud.
        try {
            run(binding = { RecordedRigTurn.Binding.DeletedOnRig })
            org.junit.Assert.fail("a rig-deleted conversation was sent")
        } catch (_: dk.ternedal.modelrig.net.ConversationGoneException) {
        }
        assertTrue(seen.isEmpty())
    }

    // --- the tools route (P2.5a.1/P2.5b) ---

    private lateinit var other: MockWebServer

    private fun tools(target: RecordedRigTurn.Target, binding: RecordedRigTurn.Binding, viaCloud: Boolean = true): String =
        // No conversation reference: no preflight call, so these tests see the route alone.
        RecordedRigTurn.tools(
            target, conversationRef = null, userMessageId = "11111111-2222-4333-8444-555555555555", userText = "ny",
            model = "qwen", binding = { binding }, bind = { true }, stop = stop, viaCloud = viaCloud,
            unreachable = { IllegalStateException("unreachable") }, markNotRepeatable = { true },
        ) { client, _ ->
            client.toolsChatStream("ny", history = listOf("user" to "fra A", "assistant" to "svar fra A"), registerCall = stop::register)
            "sent"
        }

    private fun withOther(block: () -> Unit) {
        other = MockWebServer().apply { start() }
        try { block() } finally { other.shutdown() }
    }

    // The tools route goes only to the pinned target; another rig (B, e.g. the profile the
    // settings now show) gets nothing, and a conversation bound elsewhere sends nothing.
    @Test
    fun theToolsRouteUsesOnlyThePinnedRig() = withOther {
        val a = RecordedRigTurn.Target(rig.url("/").toString(), token)
        expectRefused(ConversationTurnRefusedException.OTHER_RIG) {
            tools(a, RecordedRigTurn.Binding.Bound("rig-b"))
        }
        assertTrue(seen.isEmpty())
        assertEquals(0, other.requestCount)
        runCatching { tools(a, RecordedRigTurn.Binding.Bound(rigA)) }
        assertTrue("health then tools on A: $seen", seen.any { it == "GET /healthz" } && seen.any { it.contains("/tools/chat") })
        assertEquals(0, other.requestCount)
    }

    // Stop before the cloud+tools reachability probe: nothing is sent.
    @Test
    fun stopBeforeTheToolsHealthSendsNothing() {
        stop.stop()
        expectStopped { tools(RecordedRigTurn.Target(rig.url("/").toString(), token), RecordedRigTurn.Binding.Unbound) }
        assertTrue(seen.isEmpty())
    }

    // Stop while the probe is held: the probe is cancelled and the tools call is never sent.
    @Test
    fun stopWhileTheToolsHealthIsHeld() {
        val held = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                seen.add("${request.method} ${request.path.orEmpty().substringBefore('?')}")
                if (request.path == "/healthz") { stop.stop(); return MockResponse().setHeadersDelay(2, TimeUnit.SECONDS) }
                return MockResponse().setResponseCode(200).setBody("{}")
            }
        }
        rig.dispatcher = held
        expectStopped { tools(RecordedRigTurn.Target(rig.url("/").toString(), token), RecordedRigTurn.Binding.Unbound) }
        assertTrue(seen.none { it.contains("/tools/chat") })
    }

    // U1-S3c (P1.1 on #2629, rev. 2): the conversation is marked deleted while the rig is
    // asked; the rig then fails in a way that allows the fallback: the cloud is not asked.
    @Test
    fun aMarkWhileTheRigIsAskedStopsTheFallback() {
        probe = MockResponse().setResponseCode(404) // unrecorded turn: the plain fallback path
        chat = MockResponse().setResponseCode(500)
        var marked = false
        val result = runCatching { RecordedRigTurn.run(
            target = target(),
            conversationRef = conv, userMessageId = idA, userText = "A", model = "qwen",
            binding = { if (marked) RecordedRigTurn.Binding.DeletedOnRig else RecordedRigTurn.Binding.Unbound },
            bind = { true }, stop = stop, optedIn = { true },
            chat = { client, recorded, register, onEmit ->
                marked = true // the sync marks it while this call is under way
                client.chatStream("qwen", listOf("user" to "A"),
                    registerCall = register, record = recorded, onDelta = { onEmit() })
            },
            cloud = { register -> CloudClient("k", cloud.url("/").toString()).chatStream("m", listOf("user" to "A"), registerCall = register, onDelta = dk.ternedal.modelrig.logic.CloudWords(false, {}, {})) },
        ) }
        val e = result.exceptionOrNull()
        assertTrue("refused as deleted, got $result", e is dk.ternedal.modelrig.net.ConversationGoneException)
        assertEquals("no cloud call after the mark", 0, cloud.requestCount)
        // Without the mark the same failure does fall back (the test reaches the fallback).
        marked = false
        cloud.enqueue(MockResponse().setBody("""{"message":{"role":"assistant","content":"x"},"done":true}""" + "\n"))
        val fell = RecordedRigTurn.run(
            target = target(),
            conversationRef = conv, userMessageId = idA, userText = "A", model = "qwen",
            binding = { RecordedRigTurn.Binding.Unbound }, bind = { true }, stop = RecordedRigTurn.Stop(), optedIn = { true },
            chat = { client, recorded, register, onEmit ->
                client.chatStream("qwen", listOf("user" to "A"),
                    registerCall = register, record = recorded, onDelta = { onEmit() })
            },
            cloud = { register -> CloudClient("k", cloud.url("/").toString()).chatStream("m", listOf("user" to "A"), registerCall = register, onDelta = dk.ternedal.modelrig.logic.CloudWords(false, {}, {})) },
        )
        assertTrue("the control case falls back", fell)
        assertEquals(1, cloud.requestCount)
    }
}
