package dk.ternedal.modelrig.desktop.net

import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.ClientErrorCopy
import java.net.InetSocketAddress
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertSame

/**
 * The egress lock's refusal in document chat is shown as a refusal.
 *
 * #2586 did this for the tools path and left document chat. With the worker from #2573 on, a
 * refusal reaches `/rag/chat` as a line on the stream (`{"error", "reason", "status": 403}`),
 * or as HTTP 403 with the reason. The app read neither: the line became "rag chat failed
 * (worker error)" and the status "rag chat failed (403)", which the chat screen explains as
 * the tool layer being switched off.
 *
 * The desktop app has no voice client, so document chat is the whole of it here.
 * The real client against a local HTTP server.
 */
class RagRefusalTest {
    private val secret = "token=super-secret C:/Users/an001/private"
    private val refusalBody =
        """{"error":"the Ollama egress lock is not verified; nothing was sent","reason":"egress_lock_unverified","detail":"$secret"}"""
    private val refusalLine = refusalBody.dropLast(1) + ""","status":403}"""

    private class Fake(private val status: Int, private val body: String) : AutoCloseable {
        private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/") { exchange ->
                exchange.requestBody.readAllBytes()
                val bytes = body.toByteArray()
                exchange.sendResponseHeaders(status, bytes.size.toLong())
                exchange.responseBody.use { it.write(bytes) }
            }
            start()
        }
        val client get() = RagClient("http://127.0.0.1:${server.address.port}", "device-token")
        override fun close() = server.stop(0)
    }

    private fun ragChat(status: Int, body: String, out: StringBuilder = StringBuilder()) =
        Fake(status, body).use { it.client.chatStream("hvad står der i noterne?", "qwen3:14b", null, onSources = {}) { d -> out.append(d) } }

    private fun assertRefusal(e: RigRefusedException) {
        assertSame(RigRefusal.EGRESS_LOCK, e.refusal)
        assertEquals(RigRefusalText.EGRESS_LOCK, e.message)
        assertEquals(e.message, ClientErrorCopy.safeOrNull(e.message.orEmpty()), "the screen shows it verbatim")
        assertFalse(e.message.orEmpty().contains("super-secret"), "nothing the server sent is shown")
        assertFalse(e.message.orEmpty().any { it.isDigit() }, "no status may reach the status mapping ('(403)' reads as tool layer off)")
    }

    @Test
    fun theParserKeepsARefusalApartFromAFailure() {
        assertEquals(RagStreamParser.Event.Refused(RigRefusal.EGRESS_LOCK), RagStreamParser.parse(refusalLine))
        val failures = listOf(
            """{"error":"OllamaError: boom"}""",
            """{"error":"x","status":502}""",
            refusalBody,                                         // the reason, no status
            refusalBody.dropLast(1) + ""","status":502}""",      // another status
            refusalBody.dropLast(1) + ""","status":"403"}""",    // a status that is text
            """{"error":"x","reason":"model_unverified","status":403}""",
            """{"error":"x","reason":42,"status":403}""",
            """{"error":"x","reason":{"a":1},"status":[403]}""",
        )
        for (line in failures) {
            // Failure, and in particular not Ignored: a field of an unexpected type must not
            // make the error line unreadable.
            assertEquals(RagStreamParser.Event.Failure, RagStreamParser.parse(line), line)
        }
    }

    @Test
    fun aRefusalLineOnTheStreamIsARefusal() {
        val out = StringBuilder()
        assertRefusal(assertFailsWith<RigRefusedException> { ragChat(200, "{\"phase\":\"searching\"}\n$refusalLine\n", out) })
        assertEquals("", out.toString())
    }

    @Test
    fun aRefusalAfterPartOfTheAnswerSaysTheAnswerWasCutOff() {
        // Review 6366510789 on #2591: "Der kom intet svar." must not stand under text that came.
        val out = StringBuilder()
        val e = assertFailsWith<RigRefusedException> {
            ragChat(200, "{\"message\":{\"content\":\"Første del\"}}\n$refusalLine\n", out)
        }
        assertEquals("Første del", out.toString())
        assertSame(RigRefusal.EGRESS_LOCK, e.refusal)
        assertEquals(true, e.afterContent)
        assertEquals(RigRefusalText.EGRESS_LOCK_INTERRUPTED, e.message)
        assertEquals(e.message, ClientErrorCopy.safeOrNull(e.message.orEmpty()), "the screen shows it verbatim")
        assertFalse(e.message.orEmpty().contains("intet svar"))
        assertFalse(e.message.orEmpty().contains("super-secret"))
    }

    @Test
    fun aRefusalBeforeAnyContentKeepsTheNoAnswerSentence() {
        val e = assertFailsWith<RigRefusedException> {
            ragChat(200, "{\"sources\":[{\"source\":\"noter.md\"}]}\n{\"phase\":\"generating\"}\n$refusalLine\n")
        }
        assertEquals(false, e.afterContent, "sources and a phase are not part of the answer")
        assertEquals(RigRefusalText.EGRESS_LOCK, e.message)
    }

    @Test
    fun a403WithTheReasonIsARefusal() {
        assertRefusal(assertFailsWith<RigRefusedException> { ragChat(403, refusalBody) })
    }

    @Test
    fun anyOtherFailureKeepsItsOwnExplanation() {
        assertEquals(
            "rag chat failed (worker error)",
            assertFailsWith<OllamaException> { ragChat(200, "{\"phase\":\"searching\"}\n{\"error\":\"OllamaError: boom\"}\n") }.message,
        )
        assertEquals(
            "rag chat failed (worker error)",
            assertFailsWith<OllamaException> { ragChat(200, "$refusalBody\n") }.message, "the reason without a status",
        )
        for ((status, body) in listOf(403 to """{"detail":"forbidden"}""", 502 to refusalBody, 502 to """{"detail":"down"}""")) {
            assertEquals("rag chat failed ($status)", assertFailsWith<OllamaException> { ragChat(status, body) }.message, body)
        }
    }

    @Test
    fun anOrdinaryAnswerIsReadAsBefore() {
        val out = StringBuilder()
        ragChat(
            200,
            "{\"sources\":[{\"source\":\"noter.md\"}]}\n{\"message\":{\"content\":\"hej\"}}\n{\"message\":{\"content\":\"\"},\"done\":true}\n",
            out,
        )
        assertEquals("hej", out.toString())
    }
}
