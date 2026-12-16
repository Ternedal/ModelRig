package dk.ternedal.modelrig.net

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/**
 * The 18 non-streaming calls look at the status before they read an answer (#2589).
 *
 * They used to read the whole answer with `resp.body?.string()` first, also when it was an
 * error, so a faulty or compromised rig could make the app hold an answer of any size before
 * its own error handling ran. Now an error answer is not read at all, except by `chat` and
 * `toolsChat`, which look in it for the egress lock's refusal and read it through the same
 * bound as the saves in Viden (one byte past [RigRefusal.MAX_BODY_BYTES], measured on bytes).
 *
 * [HoldingServer] declares 1 MiB, sends one byte past the bound and holds the connection: a
 * call that reads on is still waiting when the time is up. The time is counted from the
 * moment the server wrote its last byte.
 */
class BoundedErrorReadTest {
    private val bound = RigRefusal.MAX_BODY_BYTES.toInt()

    /** One call: its name, the failure it must end with, and how to make it. */
    private class Call(val name: String, val failed: String, val make: (ModelRigClient) -> Unit)

    private val calls = listOf(
        Call("claimPairing", "pairing failed (403)") { it.claimPairing("telefon", "123456") },
        Call("chat", "chat failed (403)") { it.chat("rig-model", listOf("user" to "hej")) },
        Call("voiceStatus", "voice status failed (403)") { it.voiceStatus() },
        Call("listRagSourceDetails", "rag sources failed (403)") { it.listRagSourceDetails() },
        Call("setRagSourceEnabled", "rag source toggle failed (403)") { it.setRagSourceEnabled("noter.md", false) },
        Call("deleteRagSource", "rag delete failed (403)") { it.deleteRagSource("noter.md") },
        Call("listRagSources", "rag sources failed (403)") { it.listRagSources() },
        Call("listModels", "models failed (403)") { it.listModels() },
        Call("listModelsDetailed", "models failed (403)") { it.listModelsDetailed() },
        Call("listRunningModels", "running models failed (403)") { it.listRunningModels() },
        Call("listDevices", "devices failed (403)") { it.listDevices() },
        Call("unloadModels", "unload failed (403)") { it.unloadModels() },
        Call("systemStatus", "system status failed (403)") { it.systemStatus() },
        Call("toolsChat", "tools chat failed (403)") { it.toolsChat("hej") },
        Call("toolsConfirm", "confirm failed (403)") { it.toolsConfirm("c-1", approve = false) },
        Call("toolsList", "tools list failed (403)") { it.toolsList() },
        Call("setToolsEnabled", "tools toggle failed (403)") { it.setToolsEnabled(false) },
        Call("toolsAudit", "audit failed (403)") { it.toolsAudit() },
    )

    @Test
    fun `every call fails on an error answer without reading the rest of it`() {
        assertEquals(18, calls.size)
        for (call in calls) {
            val failure = failureWhileHeld(bound + 1, call.name) { call.make(it) }
            assertTrue("${call.name}: ${failure::class.java.name}: ${failure.message}", failure is ModelRigException)
            assertEquals(call.name, call.failed, failure.message)
        }
    }

    // ---- chat and toolsChat still recognise the lock's refusal, inside the bound --------------------

    private fun withServer(status: Int, body: String, block: (ModelRigClient) -> Unit) {
        val server = MockWebServer().apply { start() }
        try {
            server.enqueue(MockResponse().setResponseCode(status).setBody(body))
            block(ModelRigClient(server.url("/").toString().trimEnd('/'), "device-token"))
        } finally {
            server.shutdown()
        }
    }

    private fun refusalOf(size: Int): String {
        val head = """{"reason":"egress_lock_unverified","detail":""""
        return (head + "x".repeat(size - head.length - 2) + "\"}").also { assertEquals(size, it.toByteArray().size) }
    }

    private val refusingCalls = listOf(
        Call("chat", "chat failed (403)") { it.chat("rig-model", listOf("user" to "hej")) },
        Call("toolsChat", "tools chat failed (403)") { it.toolsChat("hej") },
    )

    @Test
    fun `a refusal exactly as long as the bound is a refusal, one byte longer is not`() {
        for (call in refusingCalls) {
            withServer(403, refusalOf(bound)) { client ->
                try {
                    call.make(client)
                    fail("${call.name}: expected the refusal")
                } catch (e: RigRefusedException) {
                    assertSame(call.name, RigRefusal.EGRESS_LOCK, e.refusal)
                }
            }
            withServer(403, refusalOf(bound) + " ") { client ->
                try {
                    call.make(client)
                    fail("${call.name}: expected a failure")
                } catch (e: RigRefusedException) {
                    fail("${call.name}: an answer past the bound was taken for a refusal")
                } catch (e: ModelRigException) {
                    assertEquals(call.name, call.failed, e.message)
                }
            }
        }
    }

    @Test
    fun `a successful answer is still read whole`() {
        val big = "x".repeat(bound * 4)
        withServer(200, """{"message":{"content":"$big"}}""") { client ->
            assertEquals(big, client.chat("rig-model", listOf("user" to "hej")))
        }
    }
}
