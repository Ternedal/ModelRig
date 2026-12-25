package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ModelRigClient
import dk.ternedal.modelrig.ui.safeErrorText
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** A refused pairing code is explained, never shown as "pairing failed (401)". */
class PairingFailureTextTest {
    /** Through the real client and safeErrorText, as the screen does it, so a new wording there cannot quietly bring the number back. */
    private fun said(status: Int): String = MockWebServer().use { rig ->
        rig.enqueue(MockResponse().setResponseCode(status).setBody("""{"error":"secret"}"""))
        rig.start()
        val error = checkNotNull(runCatching { ModelRigClient(rig.url("/").toString()).claimPairing("telefon", "ABCD-1234") }.exceptionOrNull())
        checkNotNull(PairingFailureText.of(safeErrorText(error, "Kunne ikke forbinde"))) { "not worded: $error" }
    }

    @Test
    fun `a refused code names the three things it can be, and what to do`() {
        assertEquals("Riggen godtog ikke koden. Den er forkert, allerede brugt eller udløbet. Lav en ny kode på riggen.", said(401))
    }

    @Test
    fun `too many attempts asks the user to wait, not to make a new code`() {
        assertTrue(said(429), said(429).contains("Vent lidt"))
        assertFalse(said(429), said(429).contains("ny kode"))
    }

    @Test
    fun `any other refusal is worded without the number or the rig's own text`() {
        for (status in listOf(400, 403, 500, 503)) {
            val text = said(status)
            for (raw in listOf("pairing failed", "$status", "secret")) assertFalse(text, text.contains(raw))
        }
    }

    @Test
    fun `other errors are left alone`() {
        for (other in listOf("", "Kunne ikke forbinde", "models failed (401)", "pairing response missing token", "x pairing failed (401)")) {
            assertNull(other, PairingFailureText.of(other))
        }
    }

    @Test
    fun `the pairing screen uses it`() {
        val source = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val claim = source.substringAfter("claimPairing(n, c)").substringBefore("busy = false }")
        assertTrue(claim, claim.contains("PairingFailureText.of(said) ?: said"))
    }
}
