package dk.ternedal.modelrig.desktop.net

import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.ClientErrorCopy
import dk.ternedal.modelrig.desktop.ForbiddenText
import dk.ternedal.modelrig.desktop.apiErrorHint
import java.net.InetSocketAddress
import java.util.concurrent.atomic.AtomicInteger
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertSame
import kotlin.test.assertTrue

/**
 * A refusal by the rig is never answered by the cloud (#2576).
 *
 * The automatic cloud fallback (opt-in) answers a rig that failed before it
 * produced anything. The Ollama egress lock refuses in order to keep the
 * conversation on the machine, and its refusal looked like any other failure:
 * HTTP 403 became "chat failed (403)" and the router moved on to the cloud.
 *
 * Two real servers stand in for the rig and the cloud. The cloud server's
 * request count is the evidence that nothing was sent there.
 */
class ChatRouterRefusalTest {
    private val turn = listOf(ChatMessage("user", "hvad står der i mine noter?"))
    private val secret = "token=super-secret C:\\Users\\an001\\private"
    private val refusal =
        """{"error":"the Ollama egress lock is not verified; nothing was sent","reason":"egress_lock_unverified","detail":"$secret"}"""
            .replace("\\", "\\\\")
    private val cloudStream = "{\"message\":{\"role\":\"assistant\",\"content\":\"sky\"},\"done\":true}\n"

    private class Fake(status: Int, body: String) : AutoCloseable {
        val hits = AtomicInteger()
        private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/") { exchange ->
                hits.incrementAndGet()
                exchange.requestBody.readAllBytes()
                val bytes = body.toByteArray()
                exchange.sendResponseHeaders(status, bytes.size.toLong())
                exchange.responseBody.use { it.write(bytes) }
            }
            start()
        }
        val base get() = "http://127.0.0.1:${server.address.port}"
        override fun close() = server.stop(0)
    }

    private fun router(rig: Fake, cloud: Fake, autoFallback: Boolean = true, preferLocal: Boolean = true) = ChatRouter(
        local = OllamaClient(baseUrl = rig.base, chatPath = "/api/v1/chat", bearer = "device-token"),
        localModel = "qwen3:14b",
        cloud = OllamaClient(baseUrl = cloud.base, chatPath = "/api/chat", bearer = "cloud-key", think = false),
        cloudModel = "cloud-model",
        preferLocal = preferLocal,
        autoFallback = autoFallback,
    )

    @Test
    fun streamRefusalIsNotAnsweredByTheCloud() = Fake(403, refusal).use { rig ->
        Fake(200, cloudStream).use { cloud ->
            val out = StringBuilder()
            val e = assertFailsWith<RigRefusedException> {
                router(rig, cloud).chatStream(turn) { _, d -> out.append(d) }
            }
            assertSame(RigRefusal.EGRESS_LOCK, e.refusal)
            assertEquals(1, rig.hits.get())
            assertEquals(0, cloud.hits.get(), "the fallback is on and a key is set; the refusal must still stop here")
            assertEquals("", out.toString())
        }
    }

    @Test
    fun nonStreamingRefusalIsNotAnsweredByTheCloud() = Fake(403, refusal).use { rig ->
        Fake(200, "{\"message\":{\"role\":\"assistant\",\"content\":\"sky\"}}").use { cloud ->
            val e = assertFailsWith<RigRefusedException> { router(rig, cloud).chat(turn) }
            assertSame(RigRefusal.EGRESS_LOCK, e.refusal)
            assertEquals(0, cloud.hits.get())
        }
    }

    @Test
    fun theRefusalIsShownAsItsOwnFixedSentence() = Fake(403, refusal).use { rig ->
        Fake(200, cloudStream).use { cloud ->
            val e = assertFailsWith<RigRefusedException> {
                router(rig, cloud, autoFallback = false).chatStream(turn) { _, _ -> }
            }
            assertEquals(RigRefusalText.EGRESS_LOCK, e.message)
            assertEquals(e.message, ClientErrorCopy.safeOrNull(e.message.orEmpty()), "the screen shows it verbatim")
            assertFalse(e.message.orEmpty().contains("super-secret"), "nothing the server sent is shown")
            // apiErrorHint explains "(403)" by its number alone and any "401" as
            // a pairing problem; the sentence carries no status and no digits at all.
            assertFalse(e.message.orEmpty().contains("(403)"), "it must not be read as 'tool layer off'")
            assertFalse(e.message.orEmpty().any { it.isDigit() }, "no status code may leak into the status mapping")
        }
    }

    @Test
    fun aRefusalAfterAFailedCloudFirstAttemptIsStillARefusal() = Fake(403, refusal).use { rig ->
        Fake(500, "{}").use { cloud ->
            assertFailsWith<RigRefusedException> {
                router(rig, cloud, preferLocal = false).chatStream(turn) { _, _ -> }
            }
            assertEquals(1, cloud.hits.get(), "cloud first is the user's own choice and is unchanged")
            assertEquals(1, rig.hits.get())
        }
    }

    // #2545: the backend says the chosen model is not local. It read as "(403)" -- the tool
    // layer being off -- and the opt-in fallback answered it.
    @Test
    fun aModelTheRigWillNotRunIsARefusalWithItsOwnSentence() {
        val cases = mapOf(
            "model_cloud_tagged" to (RigRefusal.MODEL_CLOUD to RigRefusalText.MODEL_CLOUD),
            "model_not_local" to (RigRefusal.MODEL_NOT_LOCAL to RigRefusalText.MODEL_NOT_LOCAL),
        )
        for ((reason, expected) in cases) {
            Fake(403, "{\"error\":\"the model is not verified as local; nothing was sent\",\"reason\":\"$reason\"}").use { rig ->
                Fake(200, cloudStream).use { cloud ->
                    val e = assertFailsWith<RigRefusedException>(reason) { router(rig, cloud).chatStream(turn) { _, _ -> } }
                    assertSame(expected.first, e.refusal)
                    assertEquals(expected.second, e.message)
                    assertEquals(e.message, ClientErrorCopy.safeOrNull(e.message.orEmpty()), "the screen shows it verbatim")
                    assertFalse(e.message.orEmpty().any { it.isDigit() }, "no status code may leak into the status mapping")
                    assertEquals(0, cloud.hits.get(), reason)
                }
            }
        }
        assertTrue("Ollama Cloud" in RigRefusalText.MODEL_CLOUD)
        assertFalse("Ollama Cloud" in RigRefusalText.MODEL_NOT_LOCAL)
    }

    @Test
    fun otherFailuresStillFallBack() {
        val cases = listOf(
            502 to "{\"detail\":\"cannot reach Ollama\"}",
            403 to "{\"detail\":\"the tool layer is disabled\"}",
            403 to "{\"error\":\"the model is not verified as local; nothing was sent\",\"reason\":\"model_unverified\"}",
            403 to "{\"error\":\"the model is not verified as local; nothing was sent\",\"reason\":\"model_not_installed\"}",
            403 to "not json at all",
            403 to "{\"reason\":42}",
            403 to "[\"egress_lock_unverified\"]",
            502 to refusal,
        )
        for ((status, body) in cases) {
            Fake(status, body).use { rig ->
                Fake(200, cloudStream).use { cloud ->
                    val out = StringBuilder()
                    val source = router(rig, cloud).chatStream(turn) { _, d -> out.append(d) }
                    assertEquals(ChatResult.Source.CLOUD, source, "$status $body")
                    assertEquals("sky", out.toString(), "$status $body")
                    assertEquals(1, cloud.hits.get(), "$status $body")
                }
            }
        }
    }

    // #2545: a model that is missing or could not be checked read as "(403)", which the screen
    // explains as the tool layer being off. The status now is the one that explains it.
    @Test
    fun aMissingOrUncheckedModelIsNotTheToolLayer() {
        val cases = listOf(
            Triple("model_not_installed", 404, ConversationTurnRefusedException.MODEL_MISSING),
            Triple("model_unverified", 502, ConversationTurnRefusedException.MODEL_UNCHECKED),
        )
        for ((reason, status, code) in cases) {
            val body = "{\"error\":\"the model is not verified as local; nothing was sent\",\"reason\":\"$reason\"}"
            Fake(403, body).use { rig ->
                Fake(200, cloudStream).use { cloud ->
                    val routed = router(rig, cloud, autoFallback = false)
                    for (call in listOf<() -> Unit>({ routed.chatStream(turn) { _, _ -> } }, { routed.chat(turn) })) {
                        val e = assertFailsWith<OllamaException>(reason) { call() }
                        assertEquals("all chat sources failed: chat failed ($status)", e.message)
                        assertEquals(e.message, ClientErrorCopy.safeOrNull(e.message.orEmpty()))
                    }
                    assertEquals(0, cloud.hits.get())
                    // A recorded turn: the same reason, typed, in its own words.
                    val recorded = assertFailsWith<ConversationTurnRefusedException> {
                        OllamaClient(rig.base, "/api/v1/chat", "t").chatStream("m", turn, record = RecordedTurn("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", "11111111-2222-4333-8444-555555555555")) {}
                    }
                    assertEquals(code, recorded.reason)
                    assertTrue("blev ikke sendt" in recorded.message.orEmpty())
                    assertFalse(recorded.message.orEmpty().any { it.isDigit() })
                }
            }
            assertEquals(500, RigRefusal.chatStatus(500, body), "only on a 403")
        }
        val disabled = "{\"detail\":\"the tool layer is disabled\"}"
        assertEquals(ConversationTurnRefusedException.REFUSED, ConversationTurnRefusedException.fromResponse(403, disabled).reason)
        assertEquals(403, RigRefusal.chatStatus(403, disabled))
        assertEquals(403, RigRefusal.chatStatus(403, null))
    }

    // Review 6552313104 on #2778: these servers are not the rig, and the user must not read that it refused.
    @Test
    fun aRefusalFromAnotherServerIsNotSaidToBeTheRigs() = Fake(403, "{\"error\":\"forbidden\"}").use { refusing ->
        Fake(503, "{}").use { down ->
            val direct = OllamaClient(refusing.base, "/api/chat")
            fun direct(first: Fake, fallback: Boolean) = ChatRouter(
                local = OllamaClient(first.base, "/api/chat"), localModel = "qwen3:14b",
                cloud = OllamaClient(refusing.base, "/api/chat", "cloud-key"), cloudModel = "cloud-model",
                preferLocal = true, autoFallback = fallback,
            )
            val calls = mapOf<String, () -> Unit>(
                "pull" to { direct.pullModel("m") { _, _, _ -> } },
                "direct Ollama" to { direct(refusing, false).chatStream(turn) { _, _ -> } },
                "the cloud after a local failure" to { direct(down, true).chatStream(turn) { _, _ -> } },
                "the cloud, not streamed" to { direct(down, true).chat(turn) },
            )
            for ((name, call) in calls) {
                val said = apiErrorHint(assertFailsWith<OllamaException>(name) { call() }.message)
                assertEquals(ForbiddenText.REFUSED, said, name)
                assertFalse(said.startsWith("Rig'en"), name)
            }
            assertEquals(2, down.hits.get(), "the local server was asked first")
        }
    }

    // #2684 P2.1: the same client talks to a direct Ollama and to the cloud. Only the rig's own
    // endpoint, also behind a prefix, answers with these reasons.
    @Test
    fun theModelReasonsAreReadOnTheRigsEndpointOnly() {
        for (reason in listOf("model_not_installed", "model_unverified")) {
            Fake(403, "{\"reason\":\"$reason\"}").use { server ->
                val status = if (reason == "model_not_installed") 404 else 502
                for ((path, expected) in listOf("/api/chat" to 403, "/ollama/api/chat" to 403, "/other" to 403,
                    "/api/v1/chat" to status, "/kaliv/api/v1/chat" to status, "/api/v1/chat/" to status)) {
                    val client = OllamaClient(server.base, path, "k")
                    for (call in listOf<() -> Unit>({ client.chat("m", turn) }, { client.chatStream("m", turn) {} })) {
                        assertEquals("chat failed ($expected)", assertFailsWith<OllamaException> { call() }.message, "$path $reason")
                    }
                }
            }
        }
        // Through the router: the cloud's 403 is the cloud's.
        Fake(403, "{\"reason\":\"model_not_installed\"}").use { cloud ->
            Fake(502, "{}").use { rig ->
                val e = assertFailsWith<OllamaException> { router(rig, cloud).chatStream(turn) { _, _ -> } }
                assertEquals("all chat sources failed: chat failed (403)", e.message)
            }
        }
    }

    @Test
    fun withoutTheOptInNothingReachesTheCloudEitherWay() = Fake(502, "{}").use { rig ->
        Fake(200, cloudStream).use { cloud ->
            assertFailsWith<OllamaException> {
                router(rig, cloud, autoFallback = false).chatStream(turn) { _, _ -> }
            }
            assertEquals(0, cloud.hits.get())
        }
    }

    @Test
    fun onlyAKnownReasonInASmall403ObjectIsARefusal() {
        assertSame(RigRefusal.EGRESS_LOCK, RigRefusal.fromErrorBody(403, "{\"reason\":\"egress_lock_unverified\"}"))
        assertNull(RigRefusal.fromErrorBody(403, null))
        assertNull(RigRefusal.fromErrorBody(403, ""))
        assertNull(RigRefusal.fromErrorBody(403, "{\"reason\":\"EGRESS_LOCK_UNVERIFIED\"}"))
        assertNull(RigRefusal.fromErrorBody(403, "{\"detail\":\"egress_lock_unverified\"}"))
        assertNull(RigRefusal.fromErrorBody(200, "{\"reason\":\"egress_lock_unverified\"}"))
        assertNull(RigRefusal.fromErrorBody(502, "{\"reason\":\"egress_lock_unverified\"}"))
        val padded = "{\"reason\":\"egress_lock_unverified\",\"detail\":\"" + "x".repeat(RigRefusal.MAX_BODY_CHARS) + "\"}"
        assertNull(RigRefusal.fromErrorBody(403, padded), "an oversized body is not read as a refusal")
    }
}
