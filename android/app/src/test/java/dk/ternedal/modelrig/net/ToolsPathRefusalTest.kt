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
 * For 3 the refusal is part of the turn's words, not a notice beside them: the words are what
 * the chat screen saves, so the refusal is still there when the conversation is opened again
 * (#2586 review, P2). Save and reload through the real database is in
 * `data/RefusedFollowUpPersistenceTest` (Robolectric).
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
    fun `the words of the turn say what happened and that the queued work goes on`() {
        enqueue(200, answered(carried))
        val turn = client().toolsChat("lav et billede")
        val words = TurnNotices.answerText(turn)
        assertEquals(
            "Billedet er på vej — det vises her, når det er færdigt.\n\n" + RigRefusalText.EGRESS_LOCK_FOLLOW_UP,
            words,
        )
        assertFalse(words.contains("super-secret"))
        assertFalse("'nothing was sent' would be false here", words.contains("Intet blev sendt"))
        assertEquals(RigRefusalText.EGRESS_LOCK_FOLLOW_UP, TurnNotices.followUp(turn))
    }

    @Test
    fun `an ordinary turn's words are exactly its answer`() {
        val plain = ToolTurn("answered", "ok", null, null, null, 0)
        assertEquals("ok", TurnNotices.answerText(plain))
        assertNull(TurnNotices.followUp(plain))
        assertNull(TurnNotices.followUp(null))
        // Untouched means untouched: whatever the rig sent is what the bubble gets, as before.
        for (answer in listOf("", " ", "\n", "  ok  ", "linje 1\n\nlinje 2\n")) {
            assertEquals(answer, TurnNotices.answerText(plain.copy(answer = answer)))
        }
        assertEquals(RigRefusalText.EGRESS_LOCK_FOLLOW_UP, TurnNotices.answerText(plain.copy(answer = " ", refusal = RigRefusal.EGRESS_LOCK)))
        assertEquals(
            "  ok  \n\n" + RigRefusalText.EGRESS_LOCK_FOLLOW_UP,
            TurnNotices.answerText(plain.copy(answer = "  ok  ", refusal = RigRefusal.EGRESS_LOCK)),
        )
    }

    @Test
    fun `a media notice and the refusal do not hide each other`() {
        val refusedPicture = MediaRefusal(MediaJobRef.Kind.IMAGE, "owner_limit")
        val both = ToolTurn("answered", "ok", null, null, null, 0, mediaRefusals = listOf(refusedPicture), refusal = RigRefusal.EGRESS_LOCK)
        // The media notice stays where it was, beside the answer; the refusal is in the words.
        assertEquals(MediaRefusalNotice.text(listOf(refusedPicture), 0), MediaRefusalNotice.text(both.mediaRefusals, both.mediaJobs.size))
        assertEquals("ok\n\n" + RigRefusalText.EGRESS_LOCK_FOLLOW_UP, TurnNotices.answerText(both))
    }

    // ---- the chat screen uses them ----------------------------------------------------------

    /**
     * After a confirm the screen passes the refused follow-up as one of the policy's notices.
     * The real policy, with a host that records: the line is shown under the answer AND handed
     * to persistence for the proposing conversation. (Through the real database:
     * `data/RefusedFollowUpPersistenceTest`.)
     */
    @Test
    fun `after a confirm the refusal is shown and handed to persistence`() = kotlinx.coroutines.runBlocking {
        val next = ToolTurn("executed", "Timeren er sendt til enheden.", "set_timer", null, null, 0, refusal = RigRefusal.EGRESS_LOCK)
        val shown = mutableListOf<String>()
        val persisted = mutableListOf<Pair<Long, String>>()
        dk.ternedal.modelrig.logic.ToolConfirmationPolicy.apply(
            cid = "c1", ownerConv = 7L, next = next, error = null, carried = emptyList(),
            notices = listOfNotNull(TurnNotices.followUp(next)),
            host = object : dk.ternedal.modelrig.logic.ToolConfirmationPolicy.Host {
                override fun currentConv() = 7L
                override fun currentCardId() = "c1"
                override fun show(text: String, media: List<MediaJobRef>) { shown.add(text) }
                override fun setCard(card: ToolTurn?) {}
                override fun setCardError(text: String) {}
                override suspend fun persist(conv: Long, lines: List<dk.ternedal.modelrig.logic.ToolConfirmationPolicy.Line>) { lines.forEach { persisted.add(conv to it.text) } }
            },
        )
        val lines = listOf("Timeren er sendt til enheden.", RigRefusalText.EGRESS_LOCK_FOLLOW_UP)
        assertEquals(lines, shown)
        assertEquals(lines.map { 7L to it }, persisted)
    }

    /**
     * The chat screen shows a tools answer by handing its words to `onDelta`, and saves the
     * bubble's text (`finalText`) with `db.addMessage`. So what goes to `onDelta` is what is
     * shown AND what is saved; both tools turns (send and retry) must hand it the full words.
     */
    @Test
    fun `the chat screen shows and saves the full words on both tools turns and after a confirm`() {
        val source = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        assertEquals(
            "both tools turns (send and retry) put the full words in the bubble",
            2, Regex(Regex.escape("onDelta(dk.ternedal.modelrig.ui.chat.TurnNotices.answerText(turn)")).findAll(source).count(),
        )
        assertFalse("no tools turn puts the bare answer in the bubble", source.contains("onDelta(turn.answer)"))
        // U1-S3c (P2.4 on #2629, rev. 2): both turns save the turn's own reply (TurnOwner),
        // which holds exactly what went to onDelta -- the bubble shows the same words while the
        // screen is the turn's -- and never read back from the list a switch can replace.
        assertEquals(
            "both turns save the turn's own reply, the words onDelta got",
            2, Regex(Regex.escape("val raw = owner.text()")).findAll(source).count(),
        )
        assertEquals("no turn saves the list's text", 0, Regex(Regex.escape("val finalText = messages[")).findAll(source).count())
        assertEquals("onDelta collects into the turn's reply", 2, Regex(Regex.escape("owner.append(delta)")).findAll(source).count())
        // Both turns save the bubble's text and its media references (U1-S3 adds the reply's
        // client id and whether it is provisional, after them). U1-S3f rev. 1: through the plan,
        // which is the bubble's text unless a recorded turn's refusal line is kept as its own
        // note (RecordedToolSavePersistenceTest): the full words are saved either way.
        assertEquals(2, Regex(Regex.escape("RecordedToolSave.plan(\n                finalText,")).findAll(source).count())
        assertTrue(source.contains("db.addReplyAndNote(cid, if (saved) plan.replyText else null, jobs,"))
        assertTrue(source.contains("db.addReplyAndNote(cidNow, if (savedReply) plan.replyText else null, jobs,"))
        assertEquals(
            "the media notice stays beside the answer on both turns",
            2, Regex(Regex.escape("MediaRefusalNotice.text(turn.mediaRefusals, turn.mediaJobs.size)?.let { notice ->")).findAll(source).count(),
        )
        val start = source.indexOf("val decide: (Boolean) -> Unit")
        assertTrue("decide lambda not found", start >= 0)
        val decide = source.substring(start, source.indexOf("// Symmetric on purpose.", start))
        assertTrue(
            "a refused continuation and a media refusal after an approval are shown under the answer",
            decide.contains("notices = timerLines + dk.ternedal.modelrig.ui.chat.TurnNotices") &&
                decide.contains(".afterConfirmation(next),"),
        )
    }
}
