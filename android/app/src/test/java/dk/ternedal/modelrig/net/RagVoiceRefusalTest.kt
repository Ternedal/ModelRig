package dk.ternedal.modelrig.net

import dk.ternedal.modelrig.logic.StreamContract
import dk.ternedal.modelrig.logic.StreamEvent
import dk.ternedal.modelrig.ui.hasAppAuthoredMessage
import dk.ternedal.modelrig.ui.safeErrorText
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.io.File
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

/**
 * The egress lock's refusal in document chat and in voice is shown as a refusal.
 *
 * #2586 did this for the tools path and left these two. With the worker from #2573 on, a
 * refusal reaches them as:
 *
 *  - document chat (`/rag/chat`): a line on the stream, `{"error", "reason", "status": 403}`;
 *  - voice (`/voice/converse/stream`): the error event,
 *    `{"type": "error", "status": 403, "reason", "detail"}`;
 *  - either, and the non-streaming voice call: HTTP 403 with the reason.
 *
 * The app read none of it. Document chat said "rag chat failed (remote error)". Voice mapped
 * its error event's status through the chat screen's wording, where "(403)" is explained as
 * the tool layer being switched off -- wrong, and it points at the wrong setting.
 *
 * The real client against a MockWebServer.
 */
class RagVoiceRefusalTest {
    private lateinit var server: MockWebServer
    private val secret = "token=super-secret /srv/internal"
    private val refusalBody =
        """{"error":"the Ollama egress lock is not verified; nothing was sent","reason":"egress_lock_unverified","detail":"$secret"}"""
    private val refusalLine = refusalBody.dropLast(1) + ""","status":403}"""
    private val voiceRefusal =
        """{"type":"error","status":403,"reason":"egress_lock_unverified","detail":"the Ollama egress lock is not verified; nothing was sent"}"""

    @Before
    fun setUp() {
        server = MockWebServer().apply { start() }
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    private fun client() = ModelRigClient(server.url("/").toString().trimEnd('/'), "device-token")

    private fun enqueue(status: Int, body: String) {
        server.enqueue(MockResponse().setResponseCode(status).setBody(body))
    }

    private fun lines(vararg lines: String) {
        server.enqueue(
            MockResponse().setResponseCode(200).setHeader("Content-Type", "application/x-ndjson")
                .setBody(lines.joinToString("\n", postfix = "\n")),
        )
    }

    private fun refusedBy(block: () -> Unit) {
        try {
            block()
        } catch (e: RigRefusedException) {
            assertSame(RigRefusal.EGRESS_LOCK, e.refusal)
            assertEquals(RigRefusalText.EGRESS_LOCK, e.message)
            assertFalse("nothing the server sent is shown", e.message.orEmpty().contains("super-secret"))
            return
        }
        fail("expected the refusal")
    }

    private fun genericFailure(expected: String, block: () -> Unit) {
        try {
            block()
            fail("expected a failure")
        } catch (e: ModelRigException) {
            assertEquals(expected, e.message)
        }
    }

    // ---- the shared stream contract ---------------------------------------------------------

    @Test
    fun `the stream contract marks a refusal, on both wire shapes`() {
        val line = StreamContract.parse(refusalLine) as StreamEvent.Failure
        assertSame(RigRefusal.EGRESS_LOCK, line.refusal)
        val event = StreamContract.parse(voiceRefusal) as StreamEvent.Failure
        assertSame(RigRefusal.EGRESS_LOCK, event.refusal)
        assertEquals(403, event.status)
    }

    @Test
    fun `any other failure is not a refusal`() {
        val others = listOf(
            """{"error":"OllamaError: boom"}""",
            """{"error":"x","status":502}""",
            refusalBody,                                                       // the reason, no status
            refusalBody.dropLast(1) + ""","status":502}""",                    // another status
            refusalBody.dropLast(1) + ""","status":"403"}""",                  // a status that is text
            """{"error":"x","reason":"model_unverified","status":403}""",
            """{"type":"error","status":503,"detail":"voice model missing"}""",
            """{"type":"error","status":502,"detail":"LLM error: down"}""",
            """{"type":"error","status":403,"detail":"something else"}""",       // 403 without a reason
            """{"type":"error","status":403,"reason":"model_unverified","detail":"x"}""",
            """{"type":"error","status":502,"reason":"egress_lock_unverified","detail":"x"}""",
        )
        for (line in others) {
            val failure = StreamContract.parse(line) as StreamEvent.Failure
            assertNull(line, failure.refusal)
        }
    }

    // ---- document chat ------------------------------------------------------------------------

    private fun ragChat() = client().ragChatStream("hvad står der i noterne?", "rig-model", null, onSources = {}, onDelta = {})

    @Test
    fun `document chat - a refusal line on the stream is a refusal`() {
        lines("""{"phase":"searching"}""", refusalLine)
        refusedBy { ragChat() }
    }

    @Test
    fun `document chat - a 403 with the reason is a refusal`() {
        enqueue(403, refusalBody)
        refusedBy { ragChat() }
    }

    @Test
    fun `document chat - any other failure keeps its own explanation`() {
        lines("""{"phase":"searching"}""", """{"error":"OllamaError: boom"}""")
        genericFailure("rag chat failed (remote error)") { ragChat() }
        lines(refusalBody)                                   // the reason without a status
        genericFailure("rag chat failed (remote error)") { ragChat() }
        for ((status, body) in listOf(403 to """{"detail":"forbidden"}""", 502 to refusalBody, 502 to """{"detail":"down"}""")) {
            enqueue(status, body)
            genericFailure("rag chat failed ($status)") { ragChat() }
        }
    }

    // ---- plain chat: the same line, should a stream ever carry it ------------------------------

    @Test
    fun `plain chat - a refusal line on the stream is a refusal too`() {
        lines(refusalLine)
        refusedBy { client().chatStream("rig-model", listOf("user" to "hej"), onDelta = {}) }
        lines("""{"error":"boom"}""")
        genericFailure("chat failed (remote error)") { client().chatStream("rig-model", listOf("user" to "hej"), onDelta = {}) }
    }

    // ---- voice --------------------------------------------------------------------------------

    private class Heard {
        val transcripts = mutableListOf<String>()
        val errors = mutableListOf<Pair<Int, String>>()
        var done = 0
    }

    private fun voice(heard: Heard = Heard()): Heard {
        client().voiceConverseStream(
            "UklGRg==",
            onTranscript = { heard.transcripts.add(it) },
            onChunk = { _, _, _, _ -> },
            onDone = { _, _, _ -> heard.done++ },
            onError = { status, detail -> heard.errors.add(status to detail) },
        )
        return heard
    }

    @Test
    fun `voice - the refusal event is a refusal, and not an error to word from its status`() {
        lines("""{"type":"transcript","text":"hvad er klokken"}""", voiceRefusal)
        val heard = Heard()
        refusedBy { voice(heard) }
        assertEquals("what the rig heard still arrived", listOf("hvad er klokken"), heard.transcripts)
        assertEquals("the refusal never reaches the status wording", emptyList<Pair<Int, String>>(), heard.errors)
        assertEquals(0, heard.done)
    }

    @Test
    fun `voice - a 403 with the reason is a refusal, on both calls`() {
        enqueue(403, refusalBody)
        refusedBy { voice() }
        enqueue(403, refusalBody)
        refusedBy { client().voiceConverse("UklGRg==") }
    }

    @Test
    fun `voice - any other failure keeps its own path`() {
        for ((status, detail) in listOf(503 to "voice model missing", 502 to "LLM error: down", 403 to "something else")) {
            lines("""{"type":"error","status":$status,"detail":"$detail"}""")
            val heard = voice()
            assertEquals(listOf(status to detail), heard.errors)
        }
        for ((status, body) in listOf(403 to """{"detail":"forbidden"}""", 502 to refusalBody)) {
            enqueue(status, body)
            genericFailure("voice stream failed ($status)") { voice() }
            enqueue(status, body)
            genericFailure("voice failed ($status)") { client().voiceConverse("UklGRg==") }
        }
    }

    // ---- how much of an error answer is read -----------------------------------------------------

    /**
     * Answers one request with [status] and a body it declares as [declared] bytes long, sends
     * [sent] of them, and then holds the connection open without sending any more.
     *
     * A client that reads no further than what was sent has its answer. A client that reads
     * on, for the rest of what was declared, does not return while the connection is held.
     */
    private class HoldingServer(status: Int, declared: Long, sent: ByteArray) : AutoCloseable {
        private val listener = ServerSocket(0, 1, InetAddress.getLoopbackAddress())
        private val released = CountDownLatch(1)

        @Volatile
        private var connection: Socket? = null
        val url: String get() = "http://127.0.0.1:${listener.localPort}"

        init {
            Thread {
                try {
                    val socket = listener.accept().also { connection = it }
                    val input = socket.getInputStream()
                    // The request: its head up to the blank line, then as many bytes as it declares.
                    val head = StringBuilder()
                    while (!head.endsWith("\r\n\r\n")) {
                        val b = input.read()
                        if (b < 0) return@Thread
                        head.append(b.toChar())
                    }
                    var left = Regex("(?im)^content-length:\\s*(\\d+)").find(head)?.groupValues?.get(1)?.toInt() ?: 0
                    while (left > 0) {
                        val n = input.read(ByteArray(left))
                        if (n < 0) return@Thread
                        left -= n
                    }
                    socket.getOutputStream().apply {
                        write("HTTP/1.1 $status Held\r\nContent-Type: application/json\r\nContent-Length: $declared\r\n\r\n".toByteArray())
                        write(sent)
                        flush()
                    }
                    released.await()
                } catch (_: IOException) {
                    // closed under it: the test is over
                }
            }.apply { isDaemon = true }.start()
        }

        override fun close() {
            released.countDown()
            runCatching { connection?.close() }
            runCatching { listener.close() }
        }
    }

    /** The call's failure, or a failed test if it has not returned by the time allowed. */
    private fun failureWhileHeld(sent: Int, route: String, seconds: Long = 10, call: (ModelRigClient) -> Unit): Throwable {
        val worker = Executors.newSingleThreadExecutor()
        HoldingServer(403, declared = 1L shl 20, sent = ByteArray(sent) { 'x'.code.toByte() }).use { held ->
            try {
                val outcome = worker.submit<Throwable?> {
                    try {
                        call(ModelRigClient(held.url, "device-token"))
                        null
                    } catch (t: Throwable) {
                        t
                    }
                }
                return try {
                    outcome.get(seconds, TimeUnit.SECONDS) ?: throw AssertionError("$route: expected a failure")
                } catch (_: TimeoutException) {
                    throw AssertionError("$route: still reading the error answer after $sent bytes of it")
                }
            } finally {
                held.close()
                worker.shutdownNow()
            }
        }
    }

    private val routesWithAnErrorAnswer: List<Triple<String, String, (ModelRigClient) -> Unit>> = listOf(
        Triple("voice", "voice failed (403)") { c -> c.voiceConverse("UklGRg==") },
        Triple("voice stream", "voice stream failed (403)") { c ->
            c.voiceConverseStream(
                "UklGRg==",
                onTranscript = {}, onChunk = { _, _, _, _ -> }, onDone = { _, _, _ -> }, onError = { _, _ -> },
            )
        },
        Triple("document chat", "rag chat failed (403)") { c ->
            c.ragChatStream("hvad står der i noterne?", "rig-model", null, onSources = {}, onDelta = {})
        },
    )

    @Test
    fun `an error answer is read one byte past the bound and no further`() {
        // The server declares 1 MiB, sends one byte more than a refusal may be long, and holds.
        // Reading that much is enough to see the answer is too long to be a refusal; a client
        // that asks for one byte more than that is still waiting when the time is up.
        val oneByteOver = RigRefusal.MAX_BODY_BYTES.toInt() + 1
        for ((route, expected, call) in routesWithAnErrorAnswer) {
            val failure = failureWhileHeld(oneByteOver, route, call = call)
            assertTrue("$route: ${failure::class.java.name}", failure is ModelRigException && failure !is RigRefusedException)
            assertEquals(route, expected, failure.message)
        }
    }

    @Test
    fun `the held server holds - a client that needs one byte more does not get its answer`() {
        // The check of the check: with one byte less than the client asks for on the wire, the
        // same call is still waiting. Without this the test above could pass against a server
        // that did not hold at all. A held call stays held, so a short wait is enough here.
        val oneByteShort = RigRefusal.MAX_BODY_BYTES.toInt()
        try {
            failureWhileHeld(oneByteShort, "voice", seconds = 2) { c -> c.voiceConverse("UklGRg==") }
        } catch (e: AssertionError) {
            assertEquals("voice: still reading the error answer after $oneByteShort bytes of it", e.message)
            return
        }
        fail("the call returned with less than it asks for on the wire")
    }

    @Test
    fun `a refusal as long as the bound is still read whole, and a voice answer is read whole`() {
        val head = """{"reason":"egress_lock_unverified","detail":""""
        val atTheBound = head + "x".repeat(RigRefusal.MAX_BODY_BYTES.toInt() - head.length - 2) + "\"}"
        assertEquals(RigRefusal.MAX_BODY_BYTES.toInt(), atTheBound.toByteArray().size)
        enqueue(403, atTheBound)
        refusedBy { client().voiceConverse("UklGRg==") }

        // The bound is for error answers only: an answer with audio in it is many times longer.
        val audio = "A".repeat(64 * 1024)
        enqueue(200, """{"transcript":"hvad er klokken","reply":"den er ti","audio_base64":"$audio"}""")
        val answer = client().voiceConverse("UklGRg==")
        assertEquals("hvad er klokken", answer.getString("transcript"))
        assertEquals(audio, answer.getString("audio_base64"))
    }

    // ---- what the screens say -------------------------------------------------------------------

    @Test
    fun `a refusal is worded from its code wherever a failure is shown`() {
        val refused = RigRefusedException(RigRefusal.EGRESS_LOCK)
        assertEquals(RigRefusalText.EGRESS_LOCK, safeErrorText(refused, "stemme-fejl"))
        assertEquals("never the neutral fallback", RigRefusalText.EGRESS_LOCK, safeErrorText(refused, ""))
        assertFalse("it is still not a type whose message is shown verbatim", hasAppAuthoredMessage(refused))
        // Other foreign exceptions are as they were.
        assertEquals("stemme-fejl", safeErrorText(RuntimeException("secret"), "stemme-fejl"))
    }

    /**
     * The voice overlay words a thrown failure with `safeErrorText(e, "stemme-fejl")`, and an
     * in-band error event from its status. A refusal must take the first way: the second maps
     * "(403)" to the tool layer being switched off.
     */
    @Test
    fun `the voice overlay words a thrown failure through safeErrorText`() {
        val source = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        assertTrue(source.contains("""if (!playbackStop.get()) voiceError = safeErrorText(e, "stemme-fejl")"""))
        assertTrue(source.contains("""voiceError = friendlyError(ModelRigException("voice failed (${'$'}status)"))"""))
        val client = File("src/main/java/dk/ternedal/modelrig/net/ModelRigClient.kt").readText()
        val voiceReader = client.substring(client.indexOf("fun voiceConverseStream("), client.indexOf("fun voiceConverse("))
        val thrown = voiceReader.indexOf("ev.refusal?.let { refusal -> throw RigRefusedException(refusal) }")
        val worded = voiceReader.indexOf("onError(ev.status, ev.message)")
        assertTrue("the refusal is thrown before the status is handed to the overlay", thrown in 0 until worded)
    }
}
