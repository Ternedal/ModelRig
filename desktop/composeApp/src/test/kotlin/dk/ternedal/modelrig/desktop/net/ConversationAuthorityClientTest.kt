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

    private fun routerTo(rig: Rig, cloud: Rig, record: RecordedTurn?, preferLocal: Boolean = true) = ChatRouter(
        local = OllamaClient(rig.base, "/api/v1/chat", "t"), localModel = "qwen",
        cloud = OllamaClient(cloud.base, "/api/chat", "k", think = false), cloudModel = "c",
        preferLocal = preferLocal, autoFallback = true, localRecord = record,
    )

    // As Android after #2610 (P2.4): every answer to a recorded turn is typed, and none
    // reaches the cloud -- the authority's reasons, missing reasons, 4xx and every 5xx.
    @Test
    fun theRigsAnswersToARecordedTurnAreTypedAndNeverReachTheCloud() {
        val cases = listOf(
            409 to """{"reason":"turn_already_recorded"}""",
            409 to """{"reason":"turn_in_progress"}""",
            409 to "",
            400 to """{"reason":"unrecordable_turn","detail":"token=super-secret"}""",
            400 to "not json",
            401 to "", 403 to "", 404 to "", 413 to "",
            503 to """{"error":"conversation store unavailable"}""",
            507 to """{"error":"budget"}""",
            410 to """{"error":"conversation deleted"}""",
            500 to """{"error":"conversation write failed"}""",
            502 to "<html>super-secret</html>", 504 to "",
        )
        for ((status, body) in cases) {
            Rig { _, _ -> status to body }.use { rig ->
                Rig { _, _ -> 200 to reply }.use { cloud ->
                    val e = assertFailsWith<RuntimeException> {
                        routerTo(rig, cloud, RecordedTurn(conv, userId)).chatStream(turn) { _, _ -> }
                    }
                    assertTrue(e is ConversationTurnRefusedException || e is ConversationGoneException, "HTTP $status: $e")
                    assertTrue(!e.message.orEmpty().contains("super-secret"))
                    assertEquals(0, cloud.hits.get(), "HTTP $status reached the cloud")
                }
            }
        }
    }

    // P2.4b: an empty, cut or error 200 stream before any answer is uncertain, not the cloud's.
    @Test
    fun anAmbiguousStreamOnARecordedTurnIsUncertain() {
        val bodies = listOf(
            "",
            "{\"error\":\"model failed\"}\n",
            "{\"message\":{\"role\":\"assistant\",\"content\":\"\"},\"done\":false}\n",
            "not json\n",
        )
        for (b in bodies) {
            Rig { _, _ -> 200 to b }.use { rig ->
                Rig { _, _ -> 200 to reply }.use { cloud ->
                    val e = assertFailsWith<ConversationTurnRefusedException> {
                        routerTo(rig, cloud, RecordedTurn(conv, userId)).chatStream(turn) { _, _ -> }
                    }
                    assertEquals(ConversationTurnRefusedException.UNCERTAIN, e.reason, "body <$b>")
                    assertEquals(0, cloud.hits.get())
                }
            }
        }
    }

    // An unrecorded turn keeps the opt-in fallback, as before U1.
    @Test
    fun anUnrecordedTurnStillFallsBack() {
        for (status in listOf(409, 500, 507)) {
            Rig { _, _ -> status to "" }.use { rig ->
                Rig { _, _ -> 200 to reply }.use { cloud ->
                    assertEquals(ChatResult.Source.CLOUD, routerTo(rig, cloud, null).chatStream(turn) { _, _ -> })
                }
            }
        }
    }

    @Test
    fun theCloudNeverGetsTheRecordingHeaders() = Rig { _, _ -> 200 to reply }.use { rig ->
        Rig { _, _ -> 200 to reply }.use { cloud ->
            routerTo(rig, cloud, RecordedTurn(conv, userId), preferLocal = false).chatStream(turn) { _, _ -> }
            assertNull(cloud.seen.single().headers["x-kaliv-conversation-id"])
            assertEquals(0, rig.hits.get())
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

    private val keyA = ConversationSync.rigKey("t")!!

    private fun prepare(rig: Rig, binding: () -> ConversationRecording.Binding, bind: () -> Boolean = { true }) =
        ConversationRecording.prepareTurn(
            ConversationClient(rig.base, "t"), true, conv, userId, "Hej", "qwen", keyA, binding, bind,
        )

    // As Android after #2610 (P2.5a): a conversation bound to another rig sends nothing
    // here, however this rig's probe would answer; one that cannot be bound while this rig
    // keeps conversations stops the turn; the binding is read again after the preflight.
    @Test
    fun aConversationOfAnotherRigSendsNothingHere() {
        for (probe in listOf(200, 404, 503)) {
            Rig { m, _ -> if (m == "GET") probe to """{"conversations":[]}""" else 201 to "" }.use { rig ->
                val e = assertFailsWith<ConversationTurnRefusedException> {
                    prepare(rig, { ConversationRecording.Binding.Bound("rig-b") })
                }
                assertEquals(ConversationTurnRefusedException.OTHER_RIG, e.reason)
                assertEquals(0, rig.hits.get())
            }
        }
        Rig { m, _ -> if (m == "GET") 200 to """{"conversations":[]}""" else 201 to "" }.use { rig ->
            val e = assertFailsWith<ConversationTurnRefusedException> {
                prepare(rig, { ConversationRecording.Binding.Unbound }, bind = { false })
            }
            assertEquals(ConversationTurnRefusedException.OTHER_RIG, e.reason)
            assertTrue(rig.seen.none { it.method == "PUT" }, "no create")
        }
        Rig { _, _ -> 404 to "" }.use { rig ->
            var calls = 0
            val e = assertFailsWith<ConversationTurnRefusedException> {
                prepare(rig, { if (calls++ == 0) ConversationRecording.Binding.Unbound else ConversationRecording.Binding.Bound("rig-b") })
            }
            assertEquals(ConversationTurnRefusedException.OTHER_RIG, e.reason)
        }
        Rig { _, _ -> 404 to "" }.use { rig ->
            val e = assertFailsWith<ConversationTurnRefusedException> { prepare(rig, { ConversationRecording.Binding.Gone }) }
            assertEquals(ConversationTurnRefusedException.REFUSED, e.reason)
            assertEquals(0, rig.hits.get())
        }
        Rig { m, _ -> if (m == "GET") 200 to """{"conversations":[]}""" else 201 to "" }.use { rig ->
            assertEquals(RecordedTurn(conv, userId), prepare(rig, { ConversationRecording.Binding.Bound(keyA) }))
        }
    }

    // O5: user first, the reply under the rig's own derived id; not for another rig's conversation.
    @Test
    fun aCloudTurnIsWrittenToTheRig() = Rig { m, _ -> if (m == "GET") 200 to """{"conversations":[]}""" else 201 to "" }.use { rig ->
        assertTrue(ConversationRecording.recordCloudTurn(ConversationClient(rig.base, "t"), true, conv, userId, "Hej", "Sky", "Hej", "c"))
        val posts = rig.seen.filter { it.method == "POST" }
        assertTrue(posts[0].body.contains(userId) && posts[0].body.contains("\"user\""))
        assertTrue(posts[1].body.contains(ConversationClient.replyMessageId(userId)) && posts[1].body.contains("Sky"))
        val before = rig.hits.get()
        assertTrue(!ConversationRecording.recordCloudTurn(ConversationClient(rig.base, "t"), true, conv, userId, "Hej", "Sky", "Hej", "c",
            boundToThisRig = { false }))
        assertTrue(rig.seen.toList().drop(before).none { it.method != "GET" })
    }

    private class FakeLocal : ConversationSync.Local {
        val convs = mutableMapOf<String, String?>()
        val rows = mutableMapOf<String, LinkedHashMap<String, String>>()
        val seqs = mutableMapOf<String, Long>()
        @Synchronized override fun rigSeq(ref: String, rigKey: String): Long? = when {
            ref !in convs -> 0L
            convs[ref] != null && convs[ref] != rigKey -> null
            else -> seqs[ref] ?: 0L
        }
        @Synchronized override fun applyFromRig(
            conv: ConversationClient.RemoteConversation, rigKey: String,
            messages: List<ConversationClient.RemoteMessage>, lastSeq: Long,
        ): ConversationSync.Applied {
            if (convs[conv.id] != null && convs[conv.id] != rigKey) return ConversationSync.Applied(false, false, 0, 0)
            var created = false; var added = 0
            for (m in messages) {
                if (rows[conv.id]?.containsKey(m.clientMessageId) == true) continue
                if (conv.id !in convs) { convs[conv.id] = rigKey; created = true }
                rows.getOrPut(conv.id) { LinkedHashMap() }[m.clientMessageId] = m.content; added++
            }
            if (conv.id in convs) seqs[conv.id] = maxOf(seqs[conv.id] ?: 0L, lastSeq)
            return ConversationSync.Applied(true, created, added, 0)
        }
    }

    private fun twoMessageRig(media: Boolean = false): Rig {
        val m1 = "cccccccc-0000-4000-8000-000000000001"
        val m2 = "cccccccc-0000-4000-8000-000000000002"
        val mediaJobs = if (media) ""","media_jobs":[{"job_id":"0123456789abcdef0123456789abcdef","kind":"image"}]""" else ""
        return Rig { _, p ->
            when {
                p.startsWith("/api/v1/conversations?") ->
                    200 to """{"conversations":[{"id":"$conv","title":"Ferie","source":"rig","model":"qwen","last_seq":2}],"has_more":false}"""
                p.contains("after_seq=0") -> 200 to """{"messages":[
                    {"seq":1,"role":"user","content":"Hvor?","device_id":"phone","client_message_id":"$m1"},
                    {"seq":2,"role":"assistant","content":"${if (media) "" else "Bornholm"}","device_id":"phone","client_message_id":"$m2"$mediaJobs}],"has_more":false}"""
                else -> 200 to """{"messages":[],"has_more":false}"""
            }
        }
    }

    // The journey: Android writes, the desktop opens its list and sees it once.
    @Test
    fun aConversationFromAnotherDeviceAppearsOnce() = twoMessageRig().use { rig ->
        val local = FakeLocal()
        assertEquals(ConversationSync.Result(1, 2), ConversationSync.pull(ConversationClient(rig.base, "t"), local, keyA))
        assertEquals(listOf("Hvor?", "Bornholm"), local.rows[conv]!!.values.toList())
        assertEquals(ConversationSync.Result(0, 0), ConversationSync.pull(ConversationClient(rig.base, "t"), local, keyA))
    }

    // A media-only message from the rig is taken with its job, not dropped.
    @Test
    fun aMediaOnlyMessageIsTaken() = twoMessageRig(media = true).use { rig ->
        val page = ConversationClient(rig.base, "t").messages(conv, 0)
        assertEquals("0123456789abcdef0123456789abcdef", page.items[1].mediaJobs.single().jobId)
        assertEquals(ConversationSync.Result(1, 2), ConversationSync.pull(ConversationClient(rig.base, "t"), FakeLocal(), keyA))
    }

    // Another rig's conversation is left alone.
    @Test
    fun anotherRigsConversationIsLeftAlone() = twoMessageRig().use { rig ->
        val local = FakeLocal().apply { convs[conv] = "rig-b" }
        assertEquals(ConversationSync.Result(0, 0), ConversationSync.pull(ConversationClient(rig.base, "t"), local, keyA))
        assertTrue(conv !in local.rows)
    }
}
