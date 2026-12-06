package dk.ternedal.modelrig.ui

import dk.ternedal.modelrig.net.ModelRigException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SafeErrorTextTest {
    private val secret = "secret_token_abc123 content://com.android.providers/private /data/user/0/x 100.64.0.7"

    @Test
    fun appAuthoredMessagesAreShown() {
        assertEquals("devices failed (500)", safeErrorText(ModelRigException("devices failed (500)"), "fb"))
        assertEquals("filen er tom", safeErrorText(UserFacingException("filen er tom"), "fb"))
        assertTrue(hasAppAuthoredMessage(ModelRigException("x")))
        assertTrue(hasAppAuthoredMessage(UserFacingException("x")))
    }

    @Test
    fun foreignExceptionTextIsNeverShown() {
        listOf(
            RuntimeException(secret),
            IllegalStateException(secret),
            IllegalArgumentException(secret),
            org.json.JSONException(secret),
            SecurityException(secret),
            Exception(secret),
        ).forEach { e ->
            assertEquals("Fallback.", safeErrorText(e, "Fallback."))
            assertFalse(hasAppAuthoredMessage(e))
        }
    }

    @Test
    fun transportFailuresGetConnectionHintWithoutTheirMessage() {
        val shown = safeErrorText(java.io.IOException("Failed to connect to /100.64.0.7:8080 $secret"), "Kunne ikke hente")
        assertEquals("Kunne ikke hente — forbindelsen til rig'en fejlede.", shown)
        assertFalse(shown.contains("100.64"))
    }

    @Test
    fun blankAppMessageFallsBack() {
        assertEquals("fb", safeErrorText(ModelRigException(""), "fb"))
    }
}
