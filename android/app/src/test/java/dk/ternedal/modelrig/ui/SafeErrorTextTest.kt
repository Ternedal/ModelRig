package dk.ternedal.modelrig.ui

import dk.ternedal.modelrig.net.ModelRigException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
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

    /**
     * End to end: server response -> real client -> exception -> operator text.
     * Each case must fail with a ModelRigException (not a silent success, not
     * an arbitrary exception reduced to the fallback) and show exactly the
     * bounded client text.
     */
    @Test
    fun clientFailuresReachTheOperatorWithoutServerText() {
        val cases = listOf(
            Triple(500, "secret_token_abc123", "control center status failed (500)"),
            Triple(500, "{\"detail\":\"secret_token_abc123\"}", "control center status failed (500)"),
            Triple(500, "{\"error\":\"secret_token_abc123\"}", "control center status failed (500)"),
            Triple(200, "<html>secret_token_abc123</html>", "control center status failed (invalid response)"),
            Triple(200, "{\"schema\":\"secret_token_abc123\"}", "control center status failed (invalid response)"),
        )
        cases.forEach { (code, body, expected) ->
            assertEquals("$code $body", expected, shownFor(code, body) {
                dk.ternedal.modelrig.net.ControlCenterClient(it, "t").status()
            })
        }
        assertEquals(
            "cloud chat failed (remote error)",
            shownFor(200, "{\"error\":\"secret_token_abc123\"}\n") {
                dk.ternedal.modelrig.net.CloudClient("k", it).chatStream("m", listOf("user" to "hej"), onDelta = dk.ternedal.modelrig.logic.CloudWords(false, {}, {}))
            },
        )
    }

    /** Operator text for the failure [call] must raise; fails the test on success or a foreign exception type. */
    private fun shownFor(code: Int, body: String, call: (String) -> Unit): String {
        val server = MockWebServer()
        repeat(4) { server.enqueue(MockResponse().setResponseCode(code).setBody(body)) }
        server.start()
        try {
            call(server.url("/").toString())
        } catch (e: ModelRigException) {
            val shown = safeErrorText(e, "Fallback.")
            assertFalse(shown, shown.contains("secret"))
            return shown
        } finally {
            server.shutdown()
        }
        fail("expected ModelRigException for $code $body, but the client accepted the response")
        throw AssertionError("unreachable")
    }

    // U1-S3 (P2.4): a refused recorded turn is worded by its reason code alone; an unknown
    // reason gets the generic sentence, and nothing the rig sent is ever shown.
    @Test
    fun aRefusedRecordedTurnIsWordedByItsReasonOnly() {
        val known = dk.ternedal.modelrig.net.ConversationTurnRefusedException(
            dk.ternedal.modelrig.net.ConversationTurnRefusedException.LIMIT,
        )
        assertEquals(
            dk.ternedal.modelrig.net.ConversationTurnRefusedException.textFor(known.reason),
            safeErrorText(known, "fb"),
        )
        val unknown = dk.ternedal.modelrig.net.ConversationTurnRefusedException(secret)
        val shown = safeErrorText(unknown, "fb")
        assertFalse(shown.contains("secret"))
        assertEquals(dk.ternedal.modelrig.net.ConversationTurnRefusedException.textFor("anything"), shown)
        // The rig's body is never read into the reason beyond its known codes.
        val fromBody = dk.ternedal.modelrig.net.ConversationTurnRefusedException.fromResponse(409, """{"reason":"$secret"}""")!!
        assertEquals(dk.ternedal.modelrig.net.ConversationTurnRefusedException.CONFLICT, fromBody.reason)
        assertFalse(safeErrorText(fromBody, "fb").contains("secret"))
    }
}
