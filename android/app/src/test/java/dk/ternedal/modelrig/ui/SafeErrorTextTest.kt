package dk.ternedal.modelrig.ui

import dk.ternedal.modelrig.net.ModelRigException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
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

    /** End to end: server response -> real client -> exception -> operator text. */
    @Test
    fun clientFailuresReachTheOperatorWithoutServerText() {
        val cases: List<Pair<Int, String>> = listOf(
            500 to "secret_token_abc123",
            500 to "{\"detail\":\"secret_token_abc123\"}",
            500 to "{\"error\":\"secret_token_abc123\"}",
            200 to "<html>secret_token_abc123</html>",
            200 to "{\"schema\":\"secret_token_abc123\"}",
        )
        cases.forEach { (code, body) ->
            val shown = shownFor(code, body) {
                dk.ternedal.modelrig.net.ControlCenterClient(it, "t").status()
            }
            assertFalse("$code $body -> $shown", shown.contains("secret"))
            assertFalse("$code $body -> $shown", shown.contains("html"))
        }
        val cloud = shownFor(200, "{\"error\":\"secret_token_abc123\"}\n") {
            dk.ternedal.modelrig.net.CloudClient("k", it).chatStream("m", listOf("user" to "hej")) { }
        }
        assertEquals("cloud chat failed (remote error)", cloud)
    }

    private fun shownFor(code: Int, body: String, call: (String) -> Unit): String {
        val server = MockWebServer()
        repeat(4) { server.enqueue(MockResponse().setResponseCode(code).setBody(body)) }
        server.start()
        return try {
            call(server.url("/").toString())
            "no failure"
        } catch (e: Exception) {
            safeErrorText(e, "Fallback.")
        } finally {
            server.shutdown()
        }
    }
}
