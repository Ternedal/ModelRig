package dk.ternedal.modelrig.desktop.net

import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.ClientErrorCopy
import java.net.InetSocketAddress
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * Rig run 20/12, F5 (#2275 7887490859, 7891000652): with MODELRIG_ADMIN_KEY set, pair/start
 * answers 401 "admin key required" to a caller without X-Admin-Key, also on loopback
 * (handlers.go handlePairStart). The desktop's "Vis QR til telefonen" sends no key, and the
 * 401 surfaced as "Parringen mangler eller er udløbet" -- about the desktop's own pairing,
 * which was fine. It now says that the rig needs the admin key and where a code can be made.
 *
 * The desktop is not given the key: that would put the operator secret in a GUI. Only the
 * wording changes. The real client against a local HTTP server.
 */
class PairStartAdminKeyTest {
    private class Fake(private val status: Int, private val body: String, private val claimStatus: Int = status) : AutoCloseable {
        val paths = mutableListOf<String>()
        val adminKeys = mutableListOf<String?>()
        private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/") { exchange ->
                paths += exchange.requestURI.path
                adminKeys += exchange.requestHeaders.getFirst("X-Admin-Key")
                exchange.requestBody.readAllBytes()
                val bytes = body.toByteArray()
                exchange.sendResponseHeaders(if (exchange.requestURI.path.endsWith("/claim")) claimStatus else status, bytes.size.toLong())
                exchange.responseBody.use { it.write(bytes) }
            }
            start()
        }
        val client get() = ToolsClient("http://127.0.0.1:${server.address.port}", null)
        override fun close() = server.stop(0)
    }

    @Test
    fun a401FromPairStartSaysTheRigNeedsTheAdminKeyOnBothCalls() {
        Fake(401, """{"error":"admin key required"}""").use { rig ->
            val minted = assertFailsWith<ToolsException> { rig.client.mintPairingCode() }
            assertEquals(ToolsClientErrors.PAIR_START_NEEDS_ADMIN_KEY, minted.message)
            val paired = assertFailsWith<ToolsException> { rig.client.pair("desktop") }
            assertEquals(ToolsClientErrors.PAIR_START_NEEDS_ADMIN_KEY, paired.message)
            assertEquals(listOf("/api/v1/pair/start", "/api/v1/pair/start"), rig.paths)
            assertEquals(listOf<String?>(null, null), rig.adminKeys, "the desktop sends no admin key")
        }
    }

    @Test
    fun theSentenceSaysWhatToDoAndIsNotReadAsALostPairing() {
        val text = ToolsClientErrors.PAIR_START_NEEDS_ADMIN_KEY
        assertTrue(text.contains("MODELRIG_ADMIN_KEY"))
        assertTrue(text.contains("modelrig-server -pair"))
        assertFalse(text.contains("401"), "apiErrorHint reads (401) as refused access")
        assertFalse(text.contains("(403)"), "apiErrorHint reads (403) as the tool layer being off")
        assertFalse(text.contains("udløbet"))
        assertEquals(text, ClientErrorCopy.safeOrNull(text), "the text passes the copy allowlist as is")
    }

    /** start gives a code, claim refuses it: about the code, not about this desktop's access. */
    @Test
    fun aRefusedClaimIsAboutTheCodeAllTheWayToTheScreen() {
        val said = mapOf(401 to ToolsClientErrors.PAIR_CLAIM_REFUSED, 429 to ToolsClientErrors.PAIR_CLAIM_THROTTLED,
            400 to ToolsClientErrors.PAIR_CLAIM_FAILED, 500 to ToolsClientErrors.PAIR_CLAIM_FAILED, 503 to ToolsClientErrors.PAIR_CLAIM_FAILED)
        for ((status, text) in said) {
            Fake(200, """{"code":"ABCD-1234"}""", claimStatus = status).use { rig ->
                val e = assertFailsWith<ToolsException> { rig.client.pair("desktop") }
                assertEquals(listOf("/api/v1/pair/start", "/api/v1/pair/claim"), rig.paths)
                assertEquals(text, dk.ternedal.modelrig.desktop.apiErrorHint(e.message), "$status, as the settings screen shows it")
            }
        }
    }

    @Test
    fun anyOtherPairStartFailureKeepsTheGenericText() {
        for (status in listOf(403, 500, 503)) {
            Fake(status, """{"error":"x"}""").use { rig ->
                val e = assertFailsWith<ToolsException> { rig.client.mintPairingCode() }
                assertEquals("pair/start failed ($status)", e.message)
            }
        }
        assertEquals("pair/start failed (403)", ToolsClientErrors.pairStart(403))
        assertEquals(ToolsClientErrors.PAIR_START_NEEDS_ADMIN_KEY, ToolsClientErrors.pairStart(401))
    }
}
