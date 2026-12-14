package dk.ternedal.modelrig.desktop.net

import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.ClientErrorCopy
import java.io.File
import java.net.InetSocketAddress
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertSame
import kotlin.test.assertTrue

/**
 * #2585: the egress lock's refusal on the tools path is shown as a refusal.
 *
 * The tools path answers a refusal three ways, and the app knew none of them:
 *
 * 1. HTTP 403 with `reason` -- it became "tools chat failed (403)", which the chat screen
 *    explains as the tool layer being switched off. Wrong, and it points at the wrong setting.
 * 2. A line on the stream, once the headers are out: `{"error", "reason", "status": 403}` --
 *    it became "tools chat failed (remote error)".
 * 3. On an ANSWERED turn (#2579): work was already queued when a later model call was refused,
 *    so the turn stands and carries `refusal`. Nothing read it.
 *
 * The real client against a local HTTP server.
 */
class ToolsPathRefusalTest {
    private val secret = "token=super-secret C:/Users/an001/private"
    private val refusalBody =
        """{"error":"the Ollama egress lock is not verified; nothing was sent","reason":"egress_lock_unverified","detail":"$secret"}"""
    private val jobId = "0123456789abcdef0123456789abcdef"
    private val job = """{"job_id":"$jobId","state":"queued","profile_id":"sdxl-a","status_url":"/api/v1/media/jobs/$jobId"}"""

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
        val client get() = ToolsClient("http://127.0.0.1:${server.address.port}", "device-token")
        override fun close() = server.stop(0)
    }

    private fun chat(status: Int, body: String): ToolTurn =
        Fake(status, body).use { it.client.toolsChat("hvad er klokken", "qwen3:14b", emptyList(), null) }

    private fun stream(status: Int, body: String): ToolTurn =
        Fake(status, body).use { it.client.toolsChatStream("hvad er klokken", "qwen3:14b", emptyList(), null) }

    private fun assertRefusal(e: RigRefusedException) {
        assertSame(RigRefusal.EGRESS_LOCK, e.refusal)
        assertEquals(RigRefusalText.EGRESS_LOCK, e.message)
        assertEquals(e.message, ClientErrorCopy.safeOrNull(e.message.orEmpty()), "the screen shows it verbatim")
        assertFalse(e.message.orEmpty().contains("super-secret"), "nothing the server sent is shown")
        assertFalse(e.message.orEmpty().any { it.isDigit() }, "no status may reach the status mapping ('(403)' reads as tool layer off)")
    }

    // ---- 1. HTTP 403 ---------------------------------------------------------------------

    @Test
    fun a403WithTheReasonIsARefusalOnBothCalls() {
        assertRefusal(assertFailsWith<RigRefusedException> { chat(403, refusalBody) })
        assertRefusal(assertFailsWith<RigRefusedException> { stream(403, refusalBody) })
    }

    @Test
    fun anyOtherFailureKeepsItsOwnExplanation() {
        val cases = listOf(
            403 to """{"detail":"the tool layer is disabled"}""",
            403 to """{"reason":"model_unverified"}""",
            403 to "not json",
            502 to refusalBody,
            502 to """{"detail":"egress_lock_unverified: stale; nothing was sent to Ollama"}""",
        )
        for ((status, body) in cases) {
            assertEquals("tools chat failed ($status)", assertFailsWith<ToolsException> { chat(status, body) }.message, body)
            assertEquals("tools chat failed ($status)", assertFailsWith<ToolsException> { stream(status, body) }.message, body)
        }
    }

    // ---- 2. a line on the stream ----------------------------------------------------------

    @Test
    fun aRefusalLineOnTheStreamIsARefusal() {
        val line = refusalBody.dropLast(1) + ""","status":403}"""
        assertRefusal(assertFailsWith<RigRefusedException> { stream(200, "{\"phase\":\"generating\"}\n$line\n") })
    }

    @Test
    fun anErrorLineThatIsNotThatRefusalStaysTheGenericStreamFailure() {
        val base = refusalBody.dropLast(1)
        val lines = listOf(
            """{"error":"OllamaError: boom","status":502}""",
            """{"error":"x"}""",
            "$base}",                         // the reason, but no status
            """$base,"status":502}""",        // the reason under another status
            """$base,"status":"403"}""",      // a status that is text
            """$base,"status":403.5}""",      // a status that is not an integer
            """{"error":"x","reason":"model_unverified","status":403}""",
            """{"error":"x","reason":42,"status":403}""",
            """{"error":"x","reason":{"a":1},"status":[403]}""",
        )
        for (line in lines) {
            // "remote error", and in particular not "interrupted": a field of an unexpected
            // type must not make the error line unreadable.
            assertEquals(
                "tools chat failed (remote error)",
                assertFailsWith<ToolsException> { stream(200, "$line\n") }.message, line,
            )
        }
    }

    // ---- 3. an answered turn that carries the refusal --------------------------------------

    private fun answered(extra: String) =
        """{"status":"answered","answer":"Billedet er på vej.","tool":"image_generate","media_jobs":[$job]$extra}"""

    private val carried = ""","answer_fallback":"egress_lock_unverified","refusal":{"reason":"egress_lock_unverified","detail":"$secret"}"""

    @Test
    fun anAnsweredTurnKeepsItsAnswerAndItsJobAndCarriesTheRefusal() {
        val direct = chat(200, answered(carried))
        val viaStream = stream(200, "{\"phase\":\"tool_run\"}\n{\"result\":${answered(carried)}}\n")
        for (turn in listOf(direct, viaStream)) {
            assertEquals("answered", turn.status)
            assertEquals("Billedet er på vej.", turn.answer)
            assertEquals(1, turn.mediaJobRefs().size)
            assertEquals(RigRefusalText.EGRESS_LOCK_FOLLOW_UP, turn.refusalNotice())
            assertEquals(RigRefusalText.EGRESS_LOCK_FOLLOW_UP, turn.notice(), "a queued job has no media notice; the refusal still shows")
            assertFalse(turn.notice().orEmpty().contains("super-secret"))
            assertFalse(turn.notice().orEmpty().contains("Intet blev sendt"), "'nothing was sent' would be false here")
        }
    }

    @Test
    fun noRefusalOnAnOrdinaryTurnAnOlderRigAnUnknownCodeOrAMalformedField() {
        val extras = listOf(
            "",
            ""","answer_fallback":"model_unavailable"""",
            ""","answer_fallback":"egress_lock_unverified"""",          // the code alone, no refusal object
            ""","refusal":{"reason":"something_new","detail":"x"}""",
            ""","refusal":{"detail":"egress_lock_unverified"}""",
            ""","refusal":{"reason":42}""",
            ""","refusal":"egress_lock_unverified"""",
            ""","refusal":["egress_lock_unverified"]""",
            ""","refusal":null""",
        )
        for (extra in extras) {
            val turn = chat(200, answered(extra))
            assertNull(turn.refusalNotice(), extra)
            assertNull(turn.notice(), extra)
            assertEquals(1, turn.mediaJobRefs().size, "a malformed refusal never costs the turn: $extra")
        }
    }

    @Test
    fun theNoticesOfATurnDoNotHideEachOther() {
        val refusedPicture = ""","media_refusals":[{"tool":"image_generate","code":"owner_limit"}]"""
        val base = """{"status":"answered","answer":"ok","tool":"image_generate"$refusedPicture"""
        val mediaOnly = chat(200, "$base}")
        val media = assertNotNull(mediaOnly.mediaRefusalNotice(), "the fixture must produce a media notice")
        assertEquals(media, mediaOnly.notice())
        val both = chat(200, """$base,"refusal":{"reason":"egress_lock_unverified"}}""")
        assertEquals(media + "\n" + RigRefusalText.EGRESS_LOCK_FOLLOW_UP, both.notice())
    }

    // ---- the screens use them ---------------------------------------------------------------

    @Test
    fun theChatAndAgentScreensShowTheRefusal() {
        val root = File("src/main/kotlin/dk/ternedal/modelrig/desktop")
        val app = File(root, "App.kt").readText()
        assertTrue(app.contains("mediaNotice = turn.notice(),"), "a tools turn takes every notice of the turn")
        assertTrue(app.contains("mediaNotice = next.notice(),"), "and so does the answer after a confirm")
        assertFalse(app.contains("mediaRefusalNotice()"), "no turn reads the media notice alone any more")
        val screens = File(root, "KalivScreens.kt").readText()
        val start = screens.indexOf("fun applyTurn(turn: ToolTurn) {")
        assertTrue(start >= 0, "applyTurn not found")
        val applyTurn = screens.substring(start, screens.indexOf("fun startTask()", start))
        assertTrue(applyTurn.contains("turn.refusalNotice()"), "the agent screen says a refused follow-up under the answer")
    }
}
