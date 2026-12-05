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
            "all chat sources failed: java.lang.IllegalStateException: boom",
            "stream interrupted from LOCAL: Unexpected JSON token at offset 3: {\"secret\"",
            "x".repeat(400),
        ).forEach {
            assertNull(ClientErrorCopy.safeOrNull(it), it)
            assertEquals(ClientErrorCopy.NEUTRAL, ClientErrorCopy.boundedOrNeutral(it))
        }
    }
}
