package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.RagStreamParser
import dk.ternedal.modelrig.desktop.net.ToolsClientErrors
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class ClientErrorCopyTest {
    @Test
    fun clientVocabularyPassesThrough() {
        listOf(
            "chat failed (500)",
            "rag chat failed (worker error)",
            "models failed (invalid response)",
            "pull unavailable",
            "pair/start failed (403)",
            "tools chat failed (remote error)",
            "all chat sources failed: chat failed (502)",
            "all chat sources failed: none configured",
            "stream interrupted from LOCAL: chat stream failed (remote error)",
            RagStreamParser.INTERRUPTED,
            RagStreamParser.EMPTY,
            ToolsClientErrors.INTERRUPTED,
        ).forEach { assertEquals(it, ClientErrorCopy.safeOrNull(it), it) }
    }

    @Test
    fun arbitraryTextIsNeverEchoed() {
        listOf(
            "C:\\Users\\an001\\AppData\\secret.db is locked",
            "cannot reach http://100.64.0.7:8080/api/v1?token=abc",
            "java.io.IOException: /srv/private/key",
            "Bearer 0123456789abcdef0123456789abcdef",
            "chat failed (500): token=leak",
            "secret_token_abc123 failed (500)",
            "an001 unavailable",
            "http://10.0.0.1/x failed (invalid response)",
            "all chat sources failed: secret_token_abc123 failed (502)",
            "chat  failed (500)",
            "chats failed (500)",
            "all chat sources failed: java.lang.IllegalStateException: boom",
            "stream interrupted from LOCAL: Unexpected JSON token at offset 3: {\"secret\"",
            "x".repeat(400),
        ).forEach {
            assertNull(ClientErrorCopy.safeOrNull(it), it)
            assertEquals(ClientErrorCopy.NEUTRAL, ClientErrorCopy.boundedOrNeutral(it))
        }
    }

    /** Every operation literal the client sources build errors from is allow-listed. */
    @Test
    fun allowListCoversEveryClientOperation() {
        val net = java.io.File("src/main/kotlin/dk/ternedal/modelrig/desktop/net")
        kotlin.test.assertTrue(net.isDirectory, net.absolutePath)
        val call = Regex("""(?:ClientErrors\.[a-zA-Z]+|endpoint)\("([^"]+)"""")
        val found = net.listFiles { f -> f.name.endsWith(".kt") }!!
            .flatMap { f -> call.findAll(f.readText()).map { it.groupValues[1] }.toList() }
            .filterNot { it.startsWith("/") }
            .toSet()
        kotlin.test.assertTrue(found.size >= 10, found.toString())
        val missing = found - ClientErrorCopy.operations
        kotlin.test.assertTrue(missing.isEmpty(), "operations not allow-listed: $missing")
    }
}
