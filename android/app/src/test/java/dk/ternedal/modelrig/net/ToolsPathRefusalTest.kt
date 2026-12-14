package dk.ternedal.modelrig.net

import dk.ternedal.modelrig.ui.chat.MediaRefusalNotice
import dk.ternedal.modelrig.ui.chat.TurnNotices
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
 *    so the turn stands and carries `refusal`. Nothing read it; the user saw only "Billedet er
 *    på vej".
 *
 * The real client against a MockWebServer, as [ToolTurnMediaJobsTest] does.
 */
class ToolsPathRefusalTest {
    private lateinit var server: MockWebServer
    private val secret = "token=super-secret /srv/internal"
    private val refusalBody =
        """{"error":"the Ollama egress lock is not verified; nothing was sent","reason":"egress_lock_unverified","detail":"$secret"}"""
    private val jobId = "0123456789abcdef0123456789abcdef"
    private val job = """{"job_id":"$jobId","state":"queued","profile_id":"sdxl-a","status_url":"/api/v1/media/jobs/$jobId"}"""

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

    private fun refusedBy(block: () -> Unit): RigRefusedException {
        try {
            block()
        } catch (e: RigRefusedException) {
            assertEquals(RigRefusalText.EGRESS_LOCK, e.message)
            assertFalse("nothing the server sent is shown", e.message.orEmpty().contains("super-secret"))
            assertFalse("it must not be read as 'tool layer off'", e.message.orEmpty().contains("(403)"))
            return e
        }
        fail("expected the refusal")
        throw IllegalStateException()
    }

    private fun genericFailure(expected: String, block: () -> Unit) {
        try {
            block()
            fail("expected a failure")
        } catch (e: ModelRigException) {
            assertEquals(expected, e.message)
        }
    }

    // ---- 1. HTTP 403 ---------------------------------------------------------------------

    @Test
    fun `a 403 with the reason is a refusal, on both calls`() {
        enqueue(403, refusalBody)
        assertSame(RigRefusal.EGRESS_LOCK, refusedBy { client().toolsChat("hvad er klokken") }.refusal)
        enqueue(403, refusalBody)
        assertSame(RigRefusal.EGRESS_LOCK, refusedBy { client().toolsChatStream("hvad er klokken") }.refusal)
    }

    @Test
    fun `any other failure keeps its own explanation`() {
        val cases = listOf(
            403 to """{"detail":"the tool layer is disabled"}""",
            403 to """{"reason":"model_unverified"}""",
            403 to "not json",
            502 to refusalBody,
            502 to """{"detail":"egress_lock_unverified: stale; nothing was sent to Ollama"}""",
        )
        for ((status, body) in cases) {
            enqueue(status, body)
            genericFailure("tools chat failed ($status)") { client().toolsChat("hvad er klokken") }
            enqueue(status, body)
            genericFailure("tools chat failed ($status)") { client().toolsChatStream("hvad er klokken") }
        }
    }

    // ---- 2. a line on the stream ----------------------------------------------------------

    private fun stream(vararg lines: String): ToolTurn {
        server.enqueue(
            MockResponse().setResponseCode(200).setHeader("Content-Type", "application/x-ndjson")
                .setBody(lines.joinToString("\n", postfix = "\n")),
        )
        return client().toolsChatStream("lav et billede")
    }

    @Test
    fun `a refusal line on the stream is a refusal`() {
        val line = refusalBody.dropLast(1) + ""","status":403}"""
        assertSame(RigRefusal.EGRESS_LOCK, refusedBy { stream("""{"phase":"generating"}""", line) }.refusal)
    }

    @Test
    fun `an error line that is not that refusal stays the generic stream failure`() {
        val base = refusalBody.dropLast(1)
        val lines = listOf(
            """{"error":"OllamaError: boom","status":502}""",
            """{"error":"x"}""",
            "$base}",                         // the reason, but no status
            """$base,"status":502}""",        // the reason under another status
            """$base,"status":"403"}""",      // a status that is text
            """{"error":"x","reason":"model_unverified","status":403}""",
            """{"error":"x","reason":42,"status":403}""",
        )
        for (line in lines) {
            genericFailure("tools chat failed (remote error)") { stream(line) }
        }
    }

    // ---- 3. an answered turn that carries the refusal --------------------------------------

    private fun answered(extra: String) =
        """{"status":"answered","answer":"Billedet er på vej — det vises her, når det er færdigt.","tool":"image_generate","tools_used":["image_generate"],"sources":[],"media_jobs":[$job]$extra}"""

    private val carried = ""","answer_fallback":"egress_lock_unverified","refusal":{"reason":"egress_lock_unverified","detail":"$secret"}"""

    @Test
    fun `an answered turn keeps its answer and its job and carries the refusal`() {
        val viaStream = stream("""{"phase":"tool_run"}""", """{"result":${answered(carried)}}""")
        enqueue(200, answered(carried))
        val direct = client().toolsChat("lav et billede")
        for (turn in listOf(viaStream, direct)) {
            assertEquals("answered", turn.status)
            assertEquals("Billedet er på vej — det vises her, når det er færdigt.", turn.answer)
            assertEquals(listOf(MediaJobRef(jobId, MediaJobRef.Kind.IMAGE)), turn.mediaJobs)
            assertSame(RigRefusal.EGRESS_LOCK, turn.refusal)
        }
    }

    @Test
    fun `no refusal on an ordinary turn, an older rig, an unknown code or a malformed field`() {
        val extras = listOf(
            "",
            ""","answer_fallback":"model_unavailable"""",
            ""","answer_fallback":"egress_lock_unverified"""",          // the code alone, no refusal object
            ""","refusal":{"reason":"something_new","detail":"x"}""",
            ""","refusal":{"detail":"egress_lock_unverified"}""",
            ""","refusal":{"reason":42}""",
            ""","refusal":"egress_lock_unverified"""",
            ""","refusal":null""",
        )
        for (extra in extras) {
            enqueue(200, answered(extra))
            val turn = client().toolsChat("lav et billede")
            assertNull(extra, turn.refusal)
            assertEquals(extra, 1, turn.mediaJobs.size)
        }
    }

    @Test
    fun `the notice says what happened and that the queued work goes on`() {
        enqueue(200, answered(carried))
        val turn = client().toolsChat("lav et billede")
        val notice = TurnNotices.text(turn)
        assertEquals(RigRefusalText.EGRESS_LOCK_FOLLOW_UP, notice)
        assertFalse(notice.orEmpty().contains("super-secret"))
        assertFalse("'nothing was sent' would be false here", notice.orEmpty().contains("Intet blev sendt"))
        assertEquals(notice, TurnNotices.followUp(turn))
    }

    @Test
    fun `the notices of a turn do not hide each other`() {
        val refusedPicture = MediaRefusal(MediaJobRef.Kind.IMAGE, "owner_limit")
        val plain = ToolTurn("answered", "ok", null, null, null, 0)
        assertNull(TurnNotices.text(plain))
        assertNull(TurnNotices.followUp(plain))
        assertNull(TurnNotices.followUp(null))
        val mediaOnly = plain.copy(mediaRefusals = listOf(refusedPicture))
        assertEquals(MediaRefusalNotice.text(listOf(refusedPicture), 0), TurnNotices.text(mediaOnly))
        val both = mediaOnly.copy(refusal = RigRefusal.EGRESS_LOCK)
        assertEquals(
            MediaRefusalNotice.text(listOf(refusedPicture), 0) + "\n" + RigRefusalText.EGRESS_LOCK_FOLLOW_UP,
            TurnNotices.text(both),
        )
    }

    // ---- the chat screen uses them ----------------------------------------------------------

    @Test
    fun `the chat screen shows every notice of the turn on both tools turns and after a confirm`() {
        val source = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        assertEquals(
            "both tools turns (send and retry) take every notice of the turn",
            2, Regex(Regex.escape("TurnNotices.text(turn)?.let { notice ->")).findAll(source).count(),
        )
        assertFalse(
            "no tools turn reads the media notice alone any more",
            source.contains("MediaRefusalNotice.text(turn.mediaRefusals"),
        )
        val start = source.indexOf("val decide: (Boolean) -> Unit")
        assertTrue("decide lambda not found", start >= 0)
        val decide = source.substring(start, source.indexOf("// Symmetric on purpose.", start))
        assertTrue(
            "a refused continuation after an approval is shown under the answer",
            decide.contains("notices = timerLines + listOfNotNull(dk.ternedal.modelrig.ui.chat.TurnNotices.followUp(next))"),
        )
    }
}
