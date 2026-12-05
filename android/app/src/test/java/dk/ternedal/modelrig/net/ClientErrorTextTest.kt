package dk.ternedal.modelrig.net

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/** #779 pkt. 7/8 on Android: no server body or exception text in client errors. */
class ClientErrorTextTest {
    private val secret = "token=super-secret /srv/private C:\\Users\\an001"

    @Test
    fun onlyPlainMachineCodesSurvive() {
        assertEquals(": queue_full", ClientErrorText.codeSuffix("queue_full"))
        assertEquals(": task_busy", ClientErrorText.codeSuffix(" task_busy "))
        listOf(null, "", secret, "Internal Server Error", "<html>x</html>", "{\"a\":1}",
            "http://10.0.0.7:8080/x", "a".repeat(65), "Queue_Full")
            .forEach { assertEquals("", ClientErrorText.codeSuffix(it)) }
    }

    @Test
    fun boundedMapsTransportAndJsonFailures() {
        assertMessage("x unavailable") {
            ClientErrorText.bounded("x") { throw java.io.IOException("Failed to connect to /100.64.0.7:8080") }
        }
        assertMessage("x failed (invalid response)") {
            ClientErrorText.bounded("x") { throw org.json.JSONException("Value <html>$secret of type String") }
        }
        assertMessage("own text") {
            ClientErrorText.bounded("x") { throw ModelRigException("own text") }
        }
    }

    @Test
    fun controlCenterStatusHttpFailureDoesNotEchoBody() = withResponse(500, "{\"detail\":\"$secret\"}") { base ->
        assertNoSecret("control center status failed (500)") { ControlCenterClient(base, "t").status() }
    }

    @Test
    fun controlCenterStatusKeepsPlainCode() = withResponse(503, "{\"detail\":\"worker_unavailable\"}") { base ->
        assertNoSecret("control center status failed (503): worker_unavailable") {
            ControlCenterClient(base, "t").status()
        }
    }

    @Test
    fun controlCenterStatusInvalidJsonDoesNotEchoPayload() = withResponse(200, "<html>$secret</html>") { base ->
        assertNoSecret("control center status failed (invalid response)") { ControlCenterClient(base, "t").status() }
    }

    @Test
    fun controlCenterCapabilitiesAndSchedulesDoNotEchoBody() = withResponse(500, secret) { base ->
        assertNoSecret("control center capabilities failed (500)") {
            ControlCenterCapabilitiesClient(base, "t").inventory()
        }
    }

    @Test
    fun controlCenterSchedulesDoNotEchoBody() = withResponse(502, secret) { base ->
        assertNoSecret("control center scheduler status failed (502)") {
            ControlCenterSchedulesClient(base, "t").snapshot()
        }
    }

    @Test
    fun controlCenterUnreachableIsBounded() {
        val server = MockWebServer()
        server.start()
        val base = server.url("/").toString()
        server.shutdown()
        assertNoSecret("control center status unavailable") { ControlCenterClient(base, "t").status() }
    }

    @Test
    fun agent3HttpFailureDoesNotEchoBody() = withResponse(500, "{\"detail\":\"$secret\"}") { base ->
        assertNoSecret("Agent 3.0 failed (500)") { Agent3Client(base, "t").getRun("run_1") }
    }

    private fun assertNoSecret(expected: String, block: () -> Unit) {
        try {
            block()
            fail("expected failure")
        } catch (e: ModelRigException) {
            assertEquals(expected, e.message)
            assertFalse(e.message.orEmpty().contains("secret"))
            assertFalse(e.message.orEmpty().contains("100.64"))
        }
    }

    private fun assertMessage(expected: String, block: () -> Unit) {
        try {
            block()
            fail("expected failure")
        } catch (e: ModelRigException) {
            assertEquals(expected, e.message)
        }
    }

    private fun withResponse(code: Int, body: String, block: (String) -> Unit) {
        val server = MockWebServer()
        repeat(4) { server.enqueue(MockResponse().setResponseCode(code).setBody(body)) }
        server.start()
        try {
            block(server.url("/").toString())
        } finally {
            server.shutdown()
        }
        assertTrue(true)
    }
}
