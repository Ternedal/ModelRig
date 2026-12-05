package dk.ternedal.modelrig.desktop.net

import com.sun.net.httpserver.HttpServer
import java.net.InetSocketAddress
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse

/**
 * ToolsClient and the Agent 3 clients keep operation + status in their
 * exception text and never echo a server-controlled body or streamed
 * `error` field (same class as #1375/#1379, closed for these clients).
 */
class ClientErrorEchoPrivacyTest {
    private val secret = "token=super-secret C:\\Users\\an001\\private /srv/internal"

    @Test
    fun toolsChatHttpFailureKeepsStatusOnly() = withServer(500, secret) { base ->
        val e = assertFailsWith<ToolsException> { ToolsClient(base, "t").toolsChat("hej", null, emptyList(), null) }
        assertEquals("tools chat failed (500)", e.message)
        assertFalse(e.message.orEmpty().contains("super-secret"))
    }

    @Test
    fun toolsChatStreamRemoteErrorIsNotEchoed() = withServer(200, "{\"error\":\"token=super-secret /srv/internal\"}\n") { base ->
        val e = assertFailsWith<ToolsException> {
            ToolsClient(base, "t").toolsChatStream("hej", null, emptyList(), null)
        }
        assertEquals("tools chat failed (remote error)", e.message)
        assertFalse(e.message.orEmpty().contains("super-secret"))
    }

    @Test
    fun toolsConfirmAndAuditKeepStatusOnly() = withServer(502, secret) { base ->
        val c = assertFailsWith<ToolsException> { ToolsClient(base, "t").toolsConfirm("c1", approve = true) }
        assertEquals("tools confirm failed (502)", c.message)
        val a = assertFailsWith<ToolsException> { ToolsClient(base, "t").toolsAudit(5) }
        assertEquals("tools audit failed (502)", a.message)
    }

    @Test
    fun pairingFailureKeepsStatusOnly() = withServer(403, secret) { base ->
        val e = assertFailsWith<ToolsException> { ToolsClient(base, null).mintPairingCode() }
        assertEquals("pair/start failed (403)", e.message)
    }

    @Test
    fun agent3HttpFailureKeepsStatusOnly() = withServer(500, secret) { base ->
        val e = assertFailsWith<Agent3Exception> { Agent3Client(base, "t").getRun("run_1") }
        assertEquals("Agent 3.0 failed (500)", e.message)
        assertFalse(e.message.orEmpty().contains("super-secret"))
    }

    @Test
    fun agent3InvalidJsonDoesNotEchoPayload() = withServer(200, "{\"run\": \"$secret") { base ->
        val e = assertFailsWith<Agent3Exception> { Agent3Client(base, "t").getRun("run_1") }
        assertFalse(e.message.orEmpty().contains("super-secret"), e.message)
        assertFalse(e.message.orEmpty().contains("private"), e.message)
    }

    private fun withServer(status: Int, response: String, block: (String) -> Unit) {
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/") { exchange ->
            exchange.requestBody.readAllBytes()
            val body = response.toByteArray()
            exchange.sendResponseHeaders(status, body.size.toLong())
            exchange.responseBody.use { it.write(body) }
        }
        server.start()
        try {
            block("http://127.0.0.1:${server.address.port}")
        } finally {
            server.stop(0)
        }
    }
}
