package dk.ternedal.modelrig.desktop.net

import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.ClientErrorCopy
import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import java.io.File
import java.net.InetSocketAddress
import java.nio.file.Files
import kotlin.io.path.deleteIfExists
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
 * For 3 the refusal is part of the turn's words, not a notice beside them: the words are what
 * the screens save, so the refusal is still there when the conversation is opened again
 * (#2586 review, P2). The last section saves and reloads through the real conversation store.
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

    private fun confirm(body: String): ToolTurn =
        Fake(200, body).use { it.client.toolsConfirm("c0ffee", approve = true) }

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
            val words = turn.answerText("(tomt svar)")
            assertEquals("Billedet er på vej.\n\n" + RigRefusalText.EGRESS_LOCK_FOLLOW_UP, words, "the refusal is under the answer, in the words")
            assertNull(turn.mediaRefusalNotice(), "and not a second time in the notice beside them")
            assertFalse(words.contains("super-secret"))
            assertFalse(words.contains("Intet blev sendt"), "'nothing was sent' would be false here")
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
            assertEquals("Billedet er på vej.", turn.answerText("(tomt svar)"), "exactly the answer: $extra")
            assertEquals(1, turn.mediaJobRefs().size, "a malformed refusal never costs the turn: $extra")
        }
    }

    @Test
    fun theNoticesOfATurnDoNotHideEachOther() {
        val refusedPicture = ""","media_refusals":[{"tool":"image_generate","code":"owner_limit"}]"""
        val base = """{"status":"answered","answer":"ok","tool":"image_generate"$refusedPicture"""
        val mediaOnly = chat(200, "$base}")
        val media = assertNotNull(mediaOnly.mediaRefusalNotice(), "the fixture must produce a media notice")
        assertEquals("ok", mediaOnly.answerText("(tomt svar)"))
        val both = chat(200, """$base,"refusal":{"reason":"egress_lock_unverified"}}""")
        assertEquals(media, both.mediaRefusalNotice(), "the media notice is where it was")
        assertEquals("ok\n\n" + RigRefusalText.EGRESS_LOCK_FOLLOW_UP, both.answerText("(tomt svar)"))
    }

    @Test
    fun aBlankAnswerStillSaysTheRefusal() {
        val turn = chat(200, """{"status":"answered","answer":"","refusal":{"reason":"egress_lock_unverified"}}""")
        assertEquals("Udført.\n\n" + RigRefusalText.EGRESS_LOCK_FOLLOW_UP, turn.answerText("Udført."))
        assertEquals("Udført.", chat(200, """{"status":"answered","answer":""}""").answerText("Udført."))
    }

    // ---- 4. it survives save and reload (#2586 review, P2) ---------------------------------

    /**
     * What the chat screen does with a finished tools turn, and with the answer to a confirm:
     * the words it shows are the words it saves (`ans` and `text` in App.kt, pinned below).
     * Here they go through the real conversation store, the file is closed, opened again, and
     * read the way a reopened conversation is.
     */
    private fun savedAndReloaded(words: String, turn: ToolTurn): DesktopChatDb.MsgRow {
        val path = Files.createTempFile("modelrig-refusal-reload-", ".db")
        try {
            val conv = DesktopChatDb(path.toString()).use { db ->
                val id = db.newConversation(source = "tools", model = "qwen3:14b", title = "billede")
                db.addMessage(id, "user", "lav et billede af en sø og fortæl om den")
                db.addMessage(id, "assistant", words, DesktopMediaContract.encodeRefs(turn.mediaJobRefs()))
                id
            }
            return DesktopChatDb(path.toString()).use { db -> db.loadMessages(conv).last() }
        } finally {
            path.deleteIfExists()
        }
    }

    private fun assertRefusalSurvived(row: DesktopChatDb.MsgRow, answer: String) {
        assertEquals("assistant", row.role)
        assertEquals(answer + "\n\n" + RigRefusalText.EGRESS_LOCK_FOLLOW_UP, row.content)
        assertEquals(1, Regex(Regex.escape(RigRefusalText.EGRESS_LOCK_FOLLOW_UP)).findAll(row.content).count(), "once, not duplicated")
        assertEquals(1, Regex(Regex.escape(answer)).findAll(row.content).count(), "the answer is not duplicated either")
        assertFalse(row.content.contains("super-secret"), "the rig's detail is not stored")
        assertEquals(listOf(jobId), DesktopMediaContract.decodeRefs(row.mediaJobs).map { it.jobId }, "the job is still the conversation's")
    }

    @Test
    fun aRefusedFollowUpSurvivesSaveAndReloadOnAnOrdinaryTurn() {
        val turn = stream(200, "{\"phase\":\"tool_run\"}\n{\"result\":${answered(carried)}}\n")
        assertRefusalSurvived(savedAndReloaded(turn.answerText("(tomt svar, status: ${turn.status})"), turn), "Billedet er på vej.")
    }

    @Test
    fun aRefusedFollowUpSurvivesSaveAndReloadAfterAConfirm() {
        val next = confirm(answered(carried).replace("\"status\":\"answered\"", "\"status\":\"executed\""))
        assertEquals("executed", next.status)
        assertRefusalSurvived(savedAndReloaded(next.answerText("Udført."), next), "Billedet er på vej.")
    }

    @Test
    fun anOrdinaryTurnIsSavedExactlyAsBefore() {
        val turn = chat(200, answered(""))
        val row = savedAndReloaded(turn.answerText("(tomt svar, status: ${turn.status})"), turn)
        assertEquals("Billedet er på vej.", row.content)
    }

    // ---- the screens use them ---------------------------------------------------------------

    @Test
    fun theChatAndAgentScreensShowTheRefusal() {
        val root = File("src/main/kotlin/dk/ternedal/modelrig/desktop")
        val app = File(root, "App.kt").readText()
        // An ordinary tools turn: the words shown are the words saved.
        val ordinary = app.indexOf("val ans = turn.answerText(\"(tomt svar, status: \${turn.status})\")")
        assertTrue(ordinary >= 0, "an ordinary tools turn takes its words from answerText")
        val ordinaryBlock = app.substring(ordinary, app.indexOf("}.onFailure { e ->", ordinary))
        assertTrue(ordinaryBlock.contains("text = ans, streaming = false, mediaJobs = jobs,"), "shown")
        // U1-S3f-2: saved through DesktopToolSave: the shown words when unrecorded; for a recorded
        // turn the rig's answer under the reply id and the refusal line as a note beside it, in one
        // transaction (RecordedToolDesktopTest, DesktopToolSaveDbTest). The full words are kept.
        assertTrue(ordinaryBlock.contains("shown = ans, recorded = toolRecord != null, answer = turn.answer,"), "and saved")
        assertTrue(ordinaryBlock.contains("followUp = turn.refusalNotice(),"), "with the line")
        assertTrue(ordinaryBlock.contains("db.addReplyAndNote(cid, plan.replyText, DesktopMediaContract.encodeRefs(jobs), plan.replyId, false, plan.note)"), "in one write")
        // The answer to a confirm: the same.
        val confirmed = app.indexOf("val text = next.answerText(if (approve) \"Udført.\" else \"Afvist.\")")
        assertTrue(confirmed >= 0, "the answer to a confirm takes its words from answerText")
        val confirmedBlock = app.substring(confirmed, app.indexOf("}.onFailure { e ->", confirmed))
        assertTrue(confirmedBlock.contains("messages.add(UiMessage(\"assistant\", text, mediaJobs = jobs,"), "shown")
        assertTrue(confirmedBlock.contains("DesktopCardChain.finalPlan(cardRecord, shown = text, answer = next.answer, followUp = next.refusalNotice())"), "and saved")
        assertTrue(confirmedBlock.contains("db.addReplyAndNote(cid, plan.replyText, DesktopMediaContract.encodeRefs(jobs), plan.replyId, false, plan.note)"), "in one write")
        assertEquals(0, Regex("""\.answer\.ifBlank""").findAll(app).count(), "no tools answer bypasses answerText")
        val screens = File(root, "KalivScreens.kt").readText()
        val start = screens.indexOf("fun applyTurn(turn: ToolTurn) {")
        assertTrue(start >= 0, "applyTurn not found")
        val applyTurn = screens.substring(start, screens.indexOf("fun startTask()", start))
        assertTrue(applyTurn.contains("turn.answerText(\"Opgave afsluttet.\")"), "the agent screen says a refused follow-up under the answer")
    }
}
