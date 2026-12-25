package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.CloudClient
import dk.ternedal.modelrig.net.ModelRigException
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** A refusal from Ollama Cloud is explained as the cloud's, never as the rig's (#2660 N1). */
class CloudFailureTextTest {
    private fun said(status: Int): String = CloudFailureText.of("cloud chat failed ($status)")!!

    @Test
    fun `a refused key points at the cloud key, not at the pairing`() {
        assertTrue(said(401), said(401).contains("cloud-nøglen"))
        assertTrue(said(403), said(403).contains("cloud-nøglen"))
    }

    @Test
    fun `no status blames the rig, the pairing or the tool layer`() {
        for (status in listOf(400, 401, 403, 404, 408, 418, 429, 500, 502, 503, 504, 599)) {
            val text = said(status)
            assertTrue(text, text.startsWith("Ollama Cloud "))
            for (wrong in listOf("genpar", "Rig'en", "Tool-laget", "KALIV_", "på maskinen")) {
                assertFalse("$status: $text", text.contains(wrong))
            }
        }
    }

    @Test
    fun `the statuses with their own cause have their own sentence`() {
        assertEquals(6, listOf(401, 403, 404, 429, 500, 400).map(::said).toSet().size)
        assertEquals(said(500), said(503))
        assertTrue(said(418), said(418).contains("418"))
    }

    /** A 404 can also be an endpoint or something the account may not see. */
    @Test
    fun `a 404 says what the cloud answered and does not claim why`() {
        assertEquals("Ollama Cloud svarede \"ikke fundet\" (404). Tjek cloud-modellen, eller prøv igen senere.", said(404))
    }

    @Test
    fun `a failure from the rig keeps its own explanation`() {
        for (other in listOf("models failed (401)", "chat failed (503)", "voice failed (401)", "", "x cloud chat failed (401)",
            "cloud chat failed (401) x", "cloud chat failed (4011)")) {
            assertNull(other, CloudFailureText.of(other))
        }
    }

    /** The mapping is private to a Compose file, so its order is read in the source. */
    @Test
    fun `the chat asks for the cloud's sentence before it reads a status number`() {
        val source = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val start = source.indexOf("private fun friendlyError(msg: String): String {")
        assertTrue("friendlyError(msg: String) not found", start >= 0)
        val body = source.substring(start, source.indexOf("\n}\n", start))
        val cloud = body.indexOf("CloudFailureText.of(msg)?.let { return it }")
        assertTrue("the cloud's sentence is not used", cloud >= 0)
        assertTrue("a status number is read first", cloud < body.indexOf("msg.contains("))
    }

    /** Through the real client, so a new wording there cannot quietly bring the old advice back. */
    @Test
    fun `a refusal from the cloud reaches the user as the cloud's`() {
        for (status in listOf(401, 403, 404, 429, 503)) {
            MockWebServer().use { cloud ->
                cloud.enqueue(MockResponse().setResponseCode(status).setBody("""{"error":"secret"}"""))
                cloud.start()
                val error = runCatching {
                    CloudClient("k", cloud.url("/").toString()).chatStream("m", listOf("user" to "hej"), onDelta = dk.ternedal.modelrig.logic.CloudWords(false, {}, {}))
                }.exceptionOrNull()
                assertTrue("$status: $error", error is ModelRigException)
                assertEquals(said(status), CloudFailureText.of(error?.message.orEmpty()))
            }
        }
    }
}
