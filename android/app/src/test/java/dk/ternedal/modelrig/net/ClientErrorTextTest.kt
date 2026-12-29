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

    /** Code-shaped secrets are the reviewer's counterexample: they must not pass either. */
    @Test
    fun controlCenterStatusNeverEchoesServerText() {
        listOf(
            "secret_token_abc123",
            "{\"detail\":\"secret_token_abc123\"}",
            "{\"error\":\"secret_token_abc123\"}",
            "{\"detail\":\"queue_full\"}",
            "{\"detail\":\"$secret\"}",
        ).forEach { body ->
            withResponse(500, body) { base ->
                assertNoSecret("control center status failed (500)") { ControlCenterClient(base, "t").status() }
            }
        }
    }

    @Test
    fun controlCenterSchedulesAndCapabilitiesNeverEchoCodeShapedSecrets() =
        withResponse(500, "{\"detail\":\"secret_token_abc123\"}") { base ->
            assertNoSecret("control center capabilities failed (500)") {
                ControlCenterCapabilitiesClient(base, "t").inventory()
            }
            assertNoSecret("control center scheduler status failed (500)") {
                ControlCenterSchedulesClient(base, "t").snapshot()
            }
        }

    @Test
    fun clientAuthoredSchedulerHintIsKept() = withResponse(404, "secret_token_abc123") { base ->
        assertNoSecret(
            "scheduler GET /api/v1/schedules/status failed (404): Plan-API'et er slået fra på backend. " +
                "Sæt KALIV_SCHEDULER_API=1 og genstart backend.",
        ) { ScheduleClient(base, "t").status() }
    }

    @Test
    fun agent3TaskReasonCodeStaysTypedNotInText() =
        withResponse(409, "{\"detail\":{\"reason\":\"task_start_refused\",\"note\":\"secret_token_abc123\"}}") { base ->
            try {
                Agent3ReadonlyTaskClient(base, "t").status("run_1")
                fail("expected failure")
            } catch (e: Agent3TaskHttpException) {
                assertEquals("task_start_refused", e.reasonCode)
                assertEquals("Read-only task fejlede (409)", e.message)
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

    @Test
    fun cloudStreamErrorIsNotEchoed() = withResponse(200, "{\"error\":\"secret_token_abc123\"}\n") { base ->
        assertNoSecret("cloud chat failed (remote error)") {
            CloudClient("k", base).chatStream("m", listOf("user" to "hej"), onDelta = dk.ternedal.modelrig.logic.CloudWords(false, {}, {}))
        }
    }

    @Test
    fun cloudModelListFailuresDoNotEchoForeignText() = withResponse(200, "<html>secret_token_abc123</html>") { base ->
        try {
            CloudClient("k", base).listModels()
            fail("expected failure")
        } catch (e: ModelRigException) {
            assertFalse(e.message.orEmpty(), e.message.orEmpty().contains("secret"))
            assertFalse(e.message.orEmpty(), e.message.orEmpty().contains("html"))
        }
    }

    @Test
    fun protocolFailuresKeepDiagnosticOutOfTheMessage() {
        // Schema is the first rule checked, so a minimal payload reaches it.
        val wrongSchema = org.json.JSONObject().put("schema", "secret_token_abc123")
        try {
            ControlCenterClient("http://127.0.0.1:1", "t").parse(wrongSchema)
            fail("expected failure")
        } catch (e: ModelRigProtocolException) {
            assertEquals("control center status failed (invalid response)", e.message)
            assertTrue(e.diagnostic.contains("unsupported schema"))
            assertFalse(e.message.orEmpty().contains("secret"))
        }
    }

    @Test
    fun authoredOrNeverWrapsForeignText() {
        assertEquals("x failed (500)", ClientErrorText.authoredOr(ModelRigException("x failed (500)"), "fb"))
        assertEquals("fb", ClientErrorText.authoredOr(IllegalStateException(secret), "fb"))
        assertEquals("fb", ClientErrorText.authoredOr(org.json.JSONException(secret), "fb"))
        assertEquals("fb (forbindelsen fejlede)", ClientErrorText.authoredOr(java.io.IOException(secret), "fb"))
        assertEquals(
            "control center status failed (invalid response)",
            ClientErrorText.authoredOr(ModelRigProtocolException("control center status", secret), "fb"),
        )
    }

    private fun assertNoSecret(expected: String, block: () -> Unit) {
        try {
            block()
            fail("expected failure")
        } catch (e: ModelRigException) {
            assertEquals(expected, e.message)
            assertFalse(e.message.orEmpty().contains("secret"))
            assertFalse(e.message.orEmpty().contains("queue_full"))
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
