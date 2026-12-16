package dk.ternedal.modelrig.desktop.net

import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.ConversationRecording
import dk.ternedal.modelrig.desktop.ConversationSync
import java.net.InetSocketAddress
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.atomic.AtomicInteger
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * Unified U1-S4: the desktop's side of the rig's conversation authority. The same
 * contract as Android (U1-S3), against real HTTP servers standing in for the rig and
 * the cloud.
 */
class ConversationAuthorityClientTest {
    private val conv = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    private val userId = "11111111-2222-4333-8444-555555555555"
    private val turn = listOf(ChatMessage("user", "Hvor skal vi hen?"))

    private class Seen(val method: String, val path: String, val headers: Map<String, String>, val body: String)

    /** A rig whose answers are scripted by path and method. */
    private class Rig(val answer: (method: String, path: String) -> Pair<Int, String>) : AutoCloseable {
        val seen = ConcurrentLinkedQueue<Seen>()
        val hits = AtomicInteger()
        private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/") { ex ->
                hits.incrementAndGet()
                val body = ex.requestBody.readAllBytes().toString(Charsets.UTF_8)
                val path = ex.requestURI.toString()
                val hdrs = ex.requestHeaders.entries.associate { it.key.lowercase() to it.value.first() }
                seen.add(Seen(ex.requestMethod, path, hdrs, body))
                val (status, out) = answer(ex.requestMethod, path)
                val bytes = out.toByteArray()
                ex.sendResponseHeaders(status, if (bytes.isEmpty()) -1 else bytes.size.toLong())
                if (bytes.isNotEmpty()) ex.responseBody.use { it.write(bytes) } else ex.close()
            }
            start()
        }
        val base get() = "http://127.0.0.1:${server.address.port}"
        override fun close() = server.stop(0)
    }

    private val reply = "{\"message\":{\"role\":\"assistant\",\"content\":\"Bornholm\"},\"done\":true}\n"

    @Test
    fun replyIdMatchesTheRigsDerivation() {
        assertEquals("45d77eb3-a27a-8d1b-9dc3-71d14f67b5ef", ConversationClient.replyMessageId(userId))
    }

    @Test
    fun titlesAndLabelsAreWhatTheRigAccepts() {
        assertEquals("Hvor skal vi hen", ConversationClient.titleFor("Hvor skal\nvi\they\u0007".replace("hey", "hen")))
        val t = ConversationClient.titleFor("æ".repeat(150) + "😀".repeat(100))
        assertEquals(200, t.codePointCount(0, t.length))
        assertEquals("", ConversationClient.labelFor("med mellemrum"))
    }

    @Test
    fun aRecordedTurnCarriesTheHeadersAndTheSameBody() = Rig { _, _ -> 200 to reply }.use { rig ->
        OllamaClient(rig.base, "/api/v1/chat", "t").chatStream("qwen", turn, record = RecordedTurn(conv, userId)) {}
        OllamaClient(rig.base, "/api/v1/chat", "t").chatStream("qwen", turn) {}
        val (recorded, plain) = rig.seen.toList()
        assertEquals(conv, recorded.headers["x-kaliv-conversation-id"])
        assertEquals(userId, recorded.headers["x-kaliv-client-message-id"])
        assertNull(plain.headers["x-kaliv-conversation-id"])
        assertEquals(plain.body, recorded.body)
    }

    @Test
    fun theRigsReasonsAreTypedAndNeverReachTheCloud() {
        val cases = listOf(
            409 to """{"reason":"turn_already_recorded"}""",
            409 to """{"reason":"turn_in_progress"}""",
            400 to """{"reason":"unrecordable_turn","detail":"token=super-secret"}""",
            503 to """{"error":"conversation store unavailable"}""",
            410 to """{"error":"conversation deleted"}""",
        )
        for ((status, body) in cases) {
            Rig { _, _ -> status to body }.use { rig ->
                Rig { _, _ -> 200 to reply }.use { cloud ->
                    val e = assertFailsWith<RuntimeException> {
                        ChatRouter(
                            local = OllamaClient(rig.base, "/api/v1/chat", "t"), localModel = "qwen",
                            cloud = OllamaClient(cloud.base, "/api/chat", "k", think = false), cloudModel = "c",
                            autoFallback = true, localRecord = RecordedTurn(conv, userId),
                        ).chatStream(turn) { _, _ -> }
                    }
                    assertTrue(e is ConversationTurnRefusedException || e is ConversationGoneException, "HTTP $status: $e")
                    assertTrue(!e.message.orEmpty().contains("super-secret"))
                    assertEquals(0, cloud.hits.get(), "HTTP $status reached the cloud")
                }
            }
        }
    }

    @Test
    fun theCloudNeverGetsTheRecordingHeaders() = Rig { _, _ -> 502 to "" }.use { rig ->
        Rig { _, _ -> 200 to reply }.use { cloud ->
            ChatRouter(
                local = OllamaClient(rig.base, "/api/v1/chat", "t"), localModel = "qwen",
                cloud = OllamaClient(cloud.base, "/api/chat", "k", think = false), cloudModel = "c",
                autoFallback = true, localRecord = RecordedTurn(conv, userId),
            ).chatStream(turn) { _, _ -> }
            assertNull(cloud.seen.single().headers["x-kaliv-conversation-id"])
        }
    }

    // O6: only when the local source is the rig and the rig keeps conversations.
    @Test
    fun recordingFollowsTheRig() {
        Rig { _, _ -> 404 to "" }.use { rig ->
            val c = ConversationClient(rig.base, "t")
            assertNull(ConversationRecording.forRigTurn(c, true, conv, userId, "Hej", "Hej", "qwen"))
            assertNull(ConversationRecording.forRigTurn(c, false, conv, userId, "Hej", "Hej", "qwen"))
            assertEquals(1, rig.hits.get(), "a local source that is not the rig is not even probed")
        }
        Rig { m, p -> if (m == "GET") 200 to """{"conversations":[]}""" else 201 to "" }.use { rig ->
            val c = ConversationClient(rig.base, "t")
            assertEquals(RecordedTurn(conv, userId), ConversationRecording.forRigTurn(c, true, conv, userId, "Hej", "Hej", "qwen"))
            assertEquals("PUT", rig.seen.last().method)
        }
        Rig { m, _ -> if (m == "GET") 200 to """{"conversations":[]}""" else 507 to "" }.use { rig ->
            val e = assertFailsWith<ConversationTurnRefusedException> {
                ConversationRecording.forRigTurn(ConversationClient(rig.base, "t"), true, conv, userId, "Hej", "Hej", "qwen")
            }
            assertEquals(ConversationTurnRefusedException.STORE_UNAVAILABLE, e.reason)
        }
    }

    // O5: user first, the reply under the rig's own derived id.
    @Test
    fun aCloudTurnIsWrittenToTheRig() = Rig { m, _ -> if (m == "GET") 200 to """{"conversations":[]}""" else 201 to "" }.use { rig ->
        assertTrue(ConversationRecording.recordCloudTurn(ConversationClient(rig.base, "t"), true, conv, userId, "Hej", "Sky", "Hej", "c"))
        val posts = rig.seen.filter { it.method == "POST" }
        assertTrue(posts[0].body.contains(userId) && posts[0].body.contains("\"user\""))
        assertTrue(posts[1].body.contains(ConversationClient.replyMessageId(userId)) && posts[1].body.contains("Sky"))
    }

    private class FakeLocal : ConversationSync.Local {
        val convs = mutableMapOf<Long, String>()
        val msgs = mutableMapOf<Long, MutableList<String>>()
        val ids = mutableMapOf<Long, MutableSet<String>>()
        val seqs = mutableMapOf<Long, Long>()
        private var next = 1L
        override fun byRef(ref: String) = convs.entries.firstOrNull { it.value == ref }?.key
        override fun create(ref: String, title: String, source: String, model: String) = (next++).also { convs[it] = ref }
        override fun clientIds(convId: Long): Set<String> = ids[convId].orEmpty()
        override fun rigSeq(convId: Long) = seqs[convId] ?: 0L
        override fun addFromRig(convId: Long, messages: List<ConversationClient.RemoteMessage>, lastSeq: Long) {
            msgs.getOrPut(convId) { mutableListOf() }.addAll(messages.map { it.content })
            ids.getOrPut(convId) { mutableSetOf() }.addAll(messages.map { it.clientMessageId })
            seqs[convId] = maxOf(seqs[convId] ?: 0L, lastSeq)
        }
    }

    // The journey: Android writes, the desktop opens its list and sees it once.
    @Test
    fun aConversationFromAnotherDeviceAppearsOnce() {
        val m1 = "cccccccc-0000-4000-8000-000000000001"
        val m2 = "cccccccc-0000-4000-8000-000000000002"
        Rig { _, p ->
            when {
                p.startsWith("/api/v1/conversations?") ->
                    200 to """{"conversations":[{"id":"$conv","title":"Ferie","source":"rig","model":"qwen","last_seq":2}],"has_more":false}"""
                p.contains("after_seq=0") -> 200 to """{"messages":[
                    {"seq":1,"role":"user","content":"Hvor?","device_id":"phone","client_message_id":"$m1"},
                    {"seq":2,"role":"assistant","content":"Bornholm","device_id":"phone","client_message_id":"$m2"}],"has_more":false}"""
                else -> 200 to """{"messages":[],"has_more":false}"""
            }
        }.use { rig ->
            val local = FakeLocal()
            assertEquals(ConversationSync.Result(1, 2), ConversationSync.pull(ConversationClient(rig.base, "t"), local))
            assertEquals<List<String>?>(listOf("Hvor?", "Bornholm"), local.msgs[local.byRef(conv)!!])
            assertEquals(ConversationSync.Result(0, 0), ConversationSync.pull(ConversationClient(rig.base, "t"), local))
        }
    }
}
