package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.Agent3Exception
import dk.ternedal.modelrig.desktop.net.Agent3ProtocolException
import dk.ternedal.modelrig.desktop.net.ToolsException
import dk.ternedal.modelrig.desktop.net.agent3AuthoredOr
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class DesktopSafeErrorTextTest {
    private val secret = "secret_token_abc123 C:\\Users\\an001\\x http://100.64.0.7:8080/?token=1"

    @Test
    fun clientAuthoredTypesAreShown() {
        assertEquals("Agent 3.0 failed (500)", desktopSafeErrorText(Agent3Exception("Agent 3.0 failed (500)"), "fb"))
        assertEquals("tools chat failed (403)", desktopSafeErrorText(ToolsException("tools chat failed (403)"), "fb"))
        assertEquals("fb", desktopSafeErrorText(Agent3Exception(""), "fb"))
    }

    @Test
    fun foreignExceptionTextIsNeverShown() {
        listOf(
            RuntimeException(secret),
            IllegalStateException(secret),
            IllegalArgumentException(secret),
            kotlinx.serialization.SerializationException(secret),
            Exception(secret),
        ).forEach { assertEquals("Fallback.", desktopSafeErrorText(it, "Fallback.")) }
        val io = desktopSafeErrorText(java.io.IOException(secret), "Kunne ikke hente")
        assertEquals("Kunne ikke hente — forbindelsen til rig'en fejlede.", io)
    }

    @Test
    fun protocolFailureKeepsServerValueInDiagnosticOnly() {
        val e = Agent3ProtocolException("Agent 3.0 capability graph", "unsupported schema: $secret")
        assertEquals("Agent 3.0 capability graph failed (invalid response)", e.message)
        assertTrue(e.diagnostic.contains("secret_token_abc123"))
        assertEquals(e.message, desktopSafeErrorText(e, "fb"))
    }

    @Test
    fun authoredOrNeverWrapsForeignText() {
        assertEquals("x failed (500)", agent3AuthoredOr(Agent3Exception("x failed (500)"), "fb"))
        assertEquals("fb", agent3AuthoredOr(IllegalStateException(secret), "fb"))
        assertEquals("fb (connection failed)", agent3AuthoredOr(java.io.IOException(secret), "fb"))
    }
}
