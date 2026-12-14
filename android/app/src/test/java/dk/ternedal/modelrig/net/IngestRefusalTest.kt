package dk.ternedal.modelrig.net

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/**
 * The egress lock's refusal of a save in Viden is a refusal, on every way in.
 *
 * #2588 did this for document chat and voice and left the saves. A text, a PDF, a photo, a
 * Word document, a presentation and a web page each go to their own route, and each of
 * them has the worker embed the text through Ollama (a photo is read by a model first).
 * With the worker from #2573 on, the lock refuses there with HTTP 403 and the reason. The
 * app read none of it: the knowledge screen and the photo button explained the 403 as the
 * tool layer being switched off, the attach button said "ingest failed (403)", and the
 * share sheet said only that the save failed.
 *
 * The real client against a MockWebServer, and against [HoldingServer] for how much of an
 * error answer is read. Robolectric only because five of the six calls encode their file
 * with android.util.Base64.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class IngestRefusalTest {
    private lateinit var server: MockWebServer
    private val secret = "token=super-secret /srv/internal"
    private val refusalBody =
        """{"error":"the Ollama egress lock is not verified; nothing was sent","reason":"egress_lock_unverified","detail":"$secret"}"""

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

    /** One way into Viden: its route on the rig, what its failure is called, and the call. */
    private class Way(val name: String, val path: String, val failed: String, val save: (ModelRigClient) -> ModelRigClient.IngestResult)

    private val file = "indhold".toByteArray()
    private val ways = listOf(
        Way("text", "/api/v1/rag/ingest", "ingest failed") { it.ingestText("noter.txt", "indhold") },
        Way("pdf", "/api/v1/rag/ingest/pdf", "PDF ingest failed") { it.ingestPdf("noter.pdf", file) },
        Way("photo", "/api/v1/rag/ingest/image", "Foto-ingest fejlede") { it.ingestImage("foto", file) },
        Way("docx", "/api/v1/rag/ingest/docx", "DOCX ingest failed") { it.ingestDocx("noter.docx", file) },
        Way("pptx", "/api/v1/rag/ingest/pptx", "PPTX ingest failed") { it.ingestPptx("noter.pptx", file) },
        Way("html", "/api/v1/rag/ingest/html", "HTML ingest failed") { it.ingestHtml("noter.html", file) },
    )

    private fun refusedSave(way: Way) {
        try {
            way.save(client())
        } catch (e: RigRefusedException) {
            assertSame(way.name, RigRefusal.EGRESS_LOCK, e.refusal)
            assertSame("${way.name}: it was a save that was refused", RefusedAct.SAVE, e.act)
            assertEquals(way.name, RigRefusalText.EGRESS_LOCK_SAVE, e.message)
            assertFalse("${way.name}: nothing the server sent is shown", e.message.orEmpty().contains("super-secret"))
            return
        }
        fail("${way.name}: expected the refusal")
    }

    private fun ordinaryFailure(way: Way, status: Int) {
        try {
            way.save(client())
            fail("${way.name}: expected a failure")
        } catch (e: ModelRigException) {
            assertEquals(way.name, "${way.failed} ($status)", e.message)
        }
    }

    @Test
    fun `a refused save is a refusal, on every way into Viden`() {
        assertEquals("the six ingest calls", 6, ways.size)
        for (way in ways) {
            enqueue(403, refusalBody)
            refusedSave(way)
            assertEquals("${way.name}: the route this way goes to", way.path, server.takeRequest().path)
        }
    }

    @Test
    fun `any other failure of a save keeps its own explanation`() {
        val others = listOf(
            403 to """{"detail":"forbidden"}""",
            403 to """{"error":"refused","reason":"something_else"}""",
            403 to "not json",
            502 to refusalBody,                                   // the reason without the status
            501 to """{"detail":"photo ingest requires a vision model"}""",
            422 to """{"detail":"no extractable text"}""",
        )
        for (way in ways) {
            for ((status, body) in others) {
                enqueue(status, body)
                ordinaryFailure(way, status)
            }
        }
    }

    // ---- how much of an error answer is read -----------------------------------------------------

    private val bound = RigRefusal.MAX_BODY_BYTES.toInt()

    @Test
    fun `an error answer to a save is read one byte past the bound and no further`() {
        // The server declares 1 MiB, sends one byte more than a refusal may be long, and holds.
        // A call that wants the byte after that is still waiting when the time is up.
        for (way in ways) {
            val failure = failureWhileHeld(bound + 1, way.name) { way.save(it) }
            assertTrue("${way.name}: ${failure::class.java.name}", failure is ModelRigException)
            assertEquals(way.name, "${way.failed} (403)", failure.message)
        }
    }

    @Test
    fun `the bound holds from below too, on every way`() {
        // Without waiting: a refusal exactly as long as the bound is read whole and is one;
        // the same refusal with one byte after it is too long to be one. Telling the two
        // apart takes the byte past the bound, so a call that read one byte less fails here.
        val head = """{"reason":"egress_lock_unverified","detail":""""
        val atTheBound = head + "x".repeat(bound - head.length - 2) + "\"}"
        assertEquals(bound, atTheBound.toByteArray().size)
        for (way in ways) {
            enqueue(403, atTheBound)
            refusedSave(way)
            enqueue(403, "$atTheBound ")
            ordinaryFailure(way, 403)
        }
    }

    // ---- the bound is on what was received, not on what it decodes to -----------------------------

    private fun enqueueBytes(status: Int, bytes: ByteArray, contentType: String? = null) {
        val response = MockResponse().setResponseCode(status).setBody(Buffer().write(bytes))
        if (contentType != null) response.setHeader("Content-Type", contentType)
        server.enqueue(response)
    }

    /** A refusal padded inside its `detail` to exactly [size] bytes. */
    private fun refusalOf(size: Int): ByteArray {
        val head = """{"reason":"egress_lock_unverified","detail":""""
        return (head + "x".repeat(size - head.length - 2) + "\"}").toByteArray().also { assertEquals(size, it.size) }
    }

    @Test
    fun `a byte order mark counts toward the bound`() {
        // Review 6330854230: decoding drops the mark, so an answer measured after it was decoded
        // came out three bytes shorter than what the rig sent. The mark and 4094 bytes of
        // refusal are 4097 bytes received, and that is too long to be one.
        val mark = byteArrayOf(0xEF.toByte(), 0xBB.toByte(), 0xBF.toByte())
        val oneOver = mark + refusalOf(bound - 2)
        val atTheBound = mark + refusalOf(bound - 3)
        assertEquals(bound + 1, oneOver.size)
        assertEquals(bound, atTheBound.size)
        for (way in ways) {
            enqueueBytes(403, oneOver)
            ordinaryFailure(way, 403)
            enqueueBytes(403, atTheBound)       // inside the bound it is still the refusal it says it is
            refusedSave(way)
        }
    }

    @Test
    fun `a long answer in another encoding is not taken for a short one`() {
        // UTF-16 decodes to half as many characters as it has bytes. The refusal is complete at
        // the start and the answer goes on for 64 KiB: what was received is far over the bound,
        // whatever the first 4097 bytes of it decode to.
        val text = ("""{"reason":"egress_lock_unverified"}""" + " ".repeat(32 * 1024)).toByteArray(Charsets.UTF_16BE)
        val marked = byteArrayOf(0xFE.toByte(), 0xFF.toByte()) + text
        for (way in ways) {
            enqueueBytes(403, marked)                                           // told by its byte order mark
            ordinaryFailure(way, 403)
            enqueueBytes(403, text, "application/json; charset=utf-16be")       // told by the header
            ordinaryFailure(way, 403)
        }
    }

    @Test
    fun `the held server holds here too`() {
        // The check of the check, in this runtime: sent one byte less than a call asks for,
        // the call is still waiting two seconds after the server wrote its last byte.
        try {
            failureWhileHeld(bound, "text", seconds = 2) { it.ingestText("noter.txt", "indhold") }
        } catch (e: AssertionError) {
            assertEquals("text: still reading the error answer after $bound bytes of it", e.message)
            return
        }
        fail("the call returned with less than it asks for on the wire")
    }

    @Test
    fun `the answer to a save that went through is read whole`() {
        // The bound is for error answers only.
        val long = """{"documents":1,"chunks_added":7,"replaced":0,"total":42,"note":"${"n".repeat(4 * bound)}"}"""
        for (way in ways) {
            enqueue(200, long)
            val saved = way.save(client())
            assertEquals(way.name, 7, saved.chunksAdded)
            assertEquals(way.name, 42, saved.total)
        }
    }
}
