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
    /**
     * P2.1 on #2679: this pc's database drops the reply, the conversation is writable and the rig
     * is up: the rig still gets the cloud's answer (O5). A read-only conversation is not written.
     */
    @Test
    fun aReplyThisPcCouldNotStoreIsStillRecordedOnTheRig() = Rig { m, _ -> if (m == "GET") 200 to """{"conversations":[]}""" else 201 to "" }.use { rig ->
        val path = java.nio.file.Files.createTempFile("modelrig-o5-", ".db").toString()
        dk.ternedal.modelrig.desktop.data.DesktopChatDb(path).use { db ->
            val cid = db.newConversation("cloud", "c", "Hej")
            java.sql.DriverManager.getConnection("jdbc:sqlite:$path").use { c -> c.createStatement().use {
                it.executeUpdate("CREATE TRIGGER dropped BEFORE INSERT ON message BEGIN SELECT RAISE(IGNORE); END")
            } }
            fun turn(): Pair<String?, Boolean> {
                val failure = dk.ternedal.modelrig.desktop.saveReply(
                    save = { dk.ternedal.modelrig.desktop.requireSaved(db.addMessage(cid, "assistant", "Sky")) { db.takesMessages(cid) } }, afterwards = {},
                )
                return failure?.message to ConversationRecording.recordCloudTurn(ConversationClient(rig.base, "t"), true, conv, userId, "Hej", "Sky", "Hej", "c",
                    stillWritable = { !db.isRigDeleted(cid) })
            }
            assertEquals("beskeden kunne ikke skrives i databasen" to true, turn())
            assertTrue(db.bindRig(cid, "rig-a") && db.markRigDeleted(cid, "rig-a"))
            assertEquals("samtalen er slettet eller skrivebeskyttet på denne pc" to false, turn())
        }
    }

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
        val deleted = mutableSetOf<String>()
        override fun removedHere(ref: String) = false
        @Synchronized override fun rigSeq(ref: String, rigKey: String): Long? = when {
            ref !in convs -> 0L
            ref in deleted -> null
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
        @Synchronized override fun boundRefs(rigKey: String): List<String> =
            convs.filter { it.value == rigKey && it.key !in deleted }.keys.toList()
        @Synchronized override fun markRigDeleted(ref: String, rigKey: String): Boolean =
            convs[ref] == rigKey && deleted.add(ref)
    }

    private fun twoMessageRig(media: Boolean = false): Rig {
        val m1 = "cccccccc-0000-4000-8000-000000000001"
        val m2 = "cccccccc-0000-4000-8000-000000000002"
        val mediaJobs = if (media) ""","media_jobs":[{"job_id":"0123456789abcdef0123456789abcdef","kind":"image"}]""" else ""
        return Rig { _, p ->
            when {
                p.startsWith("/api/v1/conversations?") ->
                    200 to """{"conversations":[{"id":"$conv","title":"Ferie","source":"rig","model":"qwen","last_seq":2}],"has_more":false,"next_cursor":""}"""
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

    // --- #2613 review (P2.2/P2.3/P2.4) ---

    // Each status gives its exact reason (a generic refusal for all would not pass).
    @Test
    fun eachAnswerGivesItsExactReason() {
        val R = ConversationTurnRefusedException
        val expected = listOf(
            Triple(409, """{"reason":"turn_already_recorded"}""", R.ALREADY_RECORDED),
            Triple(409, """{"reason":"turn_in_progress"}""", R.IN_PROGRESS),
            Triple(409, "", R.CONFLICT),
            Triple(400, """{"reason":"unrecordable_turn"}""", R.UNRECORDABLE),
            Triple(400, "", R.INVALID),
            Triple(413, "", R.INVALID),
            Triple(401, "", R.REFUSED),
            Triple(403, "", R.REFUSED),
            Triple(404, "", R.STORE_UNAVAILABLE),
            Triple(503, "", R.STORE_UNAVAILABLE),
            Triple(507, "", R.LIMIT),
            Triple(500, """{"error":"conversation write failed"}""", R.UNCERTAIN),
            Triple(502, "", R.UNCERTAIN),
        )
        for ((status, body, reason) in expected) {
            Rig { _, _ -> status to body }.use { rig ->
                val e = assertFailsWith<ConversationTurnRefusedException>("HTTP $status") {
                    OllamaClient(rig.base, "/api/v1/chat", "t").chatStream("qwen", turn, record = RecordedTurn(conv, userId)) {}
                }
                assertEquals(reason, e.reason, "HTTP $status <$body>")
            }
        }
        Rig { _, _ -> 410 to """{"error":"conversation deleted"}""" }.use { rig ->
            assertFailsWith<ConversationGoneException> {
                OllamaClient(rig.base, "/api/v1/chat", "t").chatStream("qwen", turn, record = RecordedTurn(conv, userId)) {}
            }
        }
        // U1-S3c-2: any other 410 is not the authority's word that the conversation is deleted.
        for (body in listOf("", """{"error":"gone"}""", """{"error":"conversation deleted","x":1}""", "conversation deleted")) {
            Rig { _, _ -> 410 to body }.use { rig ->
                val e = assertFailsWith<ConversationTurnRefusedException>("<$body>") {
                    OllamaClient(rig.base, "/api/v1/chat", "t").chatStream("qwen", turn, record = RecordedTurn(conv, userId)) {}
                }
                assertEquals(ConversationTurnRefusedException.REFUSED, e.reason)
            }
        }
        Rig { _, _ -> 403 to """{"error":"refused","reason":"egress_lock_unverified"}""" }.use { rig ->
            val e = assertFailsWith<RigRefusedException> {
                OllamaClient(rig.base, "/api/v1/chat", "t").chatStream("qwen", turn, record = RecordedTurn(conv, userId)) {}
            }
            assertEquals(RigRefusal.EGRESS_LOCK, e.refusal)
        }
    }

    // P2.3: done=true without a reply the rig records is not an answer.
    @Test
    fun aTerminalStreamWithoutAReplyIsUncertain() {
        val bodies = listOf(
            "{\"done\":true}\n",
            "{\"message\":{\"role\":\"assistant\",\"content\":\"\"},\"done\":true}\n",
            "{\"message\":{\"role\":\"assistant\",\"content\":\"  \\n \"},\"done\":true}\n",
        )
        for (b in bodies) {
            Rig { _, _ -> 200 to b }.use { rig ->
                Rig { _, _ -> 200 to reply }.use { cloud ->
                    val e = assertFailsWith<ConversationTurnRefusedException>("body <$b>") {
                        routerTo(rig, cloud, RecordedTurn(conv, userId)).chatStream(turn) { _, _ -> }
                    }
                    assertEquals(ConversationTurnRefusedException.UNCERTAIN, e.reason)
                    assertEquals(0, cloud.hits.get())
                }
            }
        }
        // Unrecorded: unchanged (an empty terminal reply stays what it was before U1).
        Rig { _, _ -> 200 to "{\"done\":true}\n" }.use { rig ->
            OllamaClient(rig.base, "/api/v1/chat", "t").chatStream("qwen", turn) {}
        }
    }

    // P2.3: a request that cannot be built, or a rig that cannot be reached, on a recorded
    // turn is uncertain and never reaches the cloud.
    @Test
    fun aRequestThatFailsBeforeAnyByteIsUncertain() {
        Rig { _, _ -> 200 to reply }.use { cloud ->
            for (base in listOf("http://bad host", "http://127.0.0.1:1")) {
                val e = assertFailsWith<ConversationTurnRefusedException>(base) {
                    ChatRouter(
                        local = OllamaClient(base, "/api/v1/chat", "t"), localModel = "qwen",
                        cloud = OllamaClient(cloud.base, "/api/chat", "k", think = false), cloudModel = "c",
                        autoFallback = true, localRecord = RecordedTurn(conv, userId),
                    ).chatStream(turn) { _, _ -> }
                }
                assertEquals(ConversationTurnRefusedException.UNCERTAIN, e.reason)
            }
            assertEquals(0, cloud.hits.get())
        }
    }

    // Cloud first, the cloud fails, the rig (recorded) refuses: one cloud try, no re-fallback;
    // the cloud never sees either header, the rig sees both.
    @Test
    fun cloudFirstThenARecordedRefusalTriesTheCloudOnce() = Rig { _, _ -> 409 to """{"reason":"turn_in_progress"}""" }.use { rig ->
        Rig { _, _ -> 502 to "" }.use { cloud ->
            val e = assertFailsWith<ConversationTurnRefusedException> {
                routerTo(rig, cloud, RecordedTurn(conv, userId), preferLocal = false).chatStream(turn) { _, _ -> }
            }
            assertEquals(ConversationTurnRefusedException.IN_PROGRESS, e.reason)
            assertEquals(1, cloud.hits.get())
            val c = cloud.seen.single()
            assertNull(c.headers["x-kaliv-conversation-id"])
            assertNull(c.headers["x-kaliv-client-message-id"])
            val r = rig.seen.single()
            assertEquals(conv, r.headers["x-kaliv-conversation-id"])
            assertEquals(userId, r.headers["x-kaliv-client-message-id"])
        }
    }

    // Two pulls held at the same time never apply concurrently.
    @Test
    fun pullsRunOneAtATime() = twoMessageRig().use { rig ->
        val inside = java.util.concurrent.atomic.AtomicInteger()
        val most = java.util.concurrent.atomic.AtomicInteger()
        val entered = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        val base = FakeLocal()
        val local = object : ConversationSync.Local {
            override fun removedHere(ref: String) = base.removedHere(ref)
            override fun rigSeq(ref: String, rigKey: String) = base.rigSeq(ref, rigKey)
            override fun boundRefs(rigKey: String) = base.boundRefs(rigKey)
            override fun markRigDeleted(ref: String, rigKey: String) = base.markRigDeleted(ref, rigKey)
            override fun applyFromRig(conv: ConversationClient.RemoteConversation, rigKey: String,
                                      messages: List<ConversationClient.RemoteMessage>, lastSeq: Long): ConversationSync.Applied {
                most.accumulateAndGet(inside.incrementAndGet(), ::maxOf)
                entered.countDown()
                release.await(5, java.util.concurrent.TimeUnit.SECONDS)
                try { return base.applyFromRig(conv, rigKey, messages, lastSeq) } finally { inside.decrementAndGet() }
            }
        }
        val t1 = Thread { ConversationSync.pull(ConversationClient(rig.base, "t"), local, keyA) }
        val t2 = Thread { ConversationSync.pull(ConversationClient(rig.base, "t"), local, keyA) }
        t1.start()
        assertTrue(entered.await(5, java.util.concurrent.TimeUnit.SECONDS))
        t2.start()
        val deadline = System.currentTimeMillis() + 5000
        while (t2.state != Thread.State.BLOCKED && System.currentTimeMillis() < deadline) Thread.sleep(5)
        assertEquals(Thread.State.BLOCKED, t2.state, "the second pull waits")
        release.countDown()
        t1.join(5000); t2.join(5000)
        assertEquals(1, most.get())
        assertEquals(listOf("Hvor?", "Bornholm"), base.rows[conv]!!.values.toList())
    }

    // P2.4: what the chat shows for each refusal: the app's own sentence by type; never the
    // exception's or the server's text.
    @Test
    fun theChatShowsEachRefusalByType() {
        val safe: (String?) -> String = { "SAFE" }
        val R = ConversationTurnRefusedException
        for (reason in listOf(R.ALREADY_RECORDED, R.IN_PROGRESS, R.UNRECORDABLE, R.STORE_UNAVAILABLE, R.CONFLICT,
            R.LIMIT, R.INVALID, R.REFUSED, R.UNCERTAIN, R.OTHER_RIG)) {
            assertEquals(R.textFor(reason), dk.ternedal.modelrig.desktop.ChatErrorText.of(ConversationTurnRefusedException(reason), safe))
        }
        assertTrue(dk.ternedal.modelrig.desktop.ChatErrorText.of(ConversationTurnRefusedException(R.ALREADY_RECORDED), safe).contains("Åbn samtalen igen"))
        val unknown = dk.ternedal.modelrig.desktop.ChatErrorText.of(ConversationTurnRefusedException("token=super-secret"), safe)
        assertEquals(R.textFor("anything"), unknown)
        assertTrue(!unknown.contains("super-secret"))
        assertEquals(ConversationGoneException.TEXT, dk.ternedal.modelrig.desktop.ChatErrorText.of(ConversationGoneException(), safe))
        assertEquals("SAFE", dk.ternedal.modelrig.desktop.ChatErrorText.of(OllamaException("raw super-secret"), safe))
    }

    // --- P2.2: the shared turn, route-aware ---

    private fun config(local: Rig, cloud: Rig, path: String, preferLocal: Boolean, cloudKey: String = "k") = dk.ternedal.modelrig.desktop.KalivChatTurnConfig(
        localUrl = local.base, localPath = path, localModel = "qwen", deviceToken = "t",
        cloudKey = cloudKey, cloudModel = "c", localSystem = "", cloudSystem = "",
        preferLocal = preferLocal, autoCloudFallback = true, toolsMode = false, ragMode = false, ragSourceFilter = null,
    )

    // A conversation bound to rig A, the local source switched to a direct Ollama, rig A's
    // token still in the settings: nothing goes out, not to the model, not to the cloud.
    @Test
    fun aRigBoundConversationDoesNotFollowTheTokenToADirectOllama() {
        for (preferLocal in listOf(true, false)) {
            Rig { _, _ -> 200 to reply }.use { ollama ->
                Rig { _, _ -> 200 to reply }.use { cloud ->
                    val e = assertFailsWith<ConversationTurnRefusedException>("preferLocal=$preferLocal") {
                        dk.ternedal.modelrig.desktop.DesktopChatTurn.run(
                            config(ollama, cloud, "/api/chat", preferLocal), conv, userId, "ny",
                            listOf(ChatMessage("user", "fra A"), ChatMessage("assistant", "svar fra A"), ChatMessage("user", "ny")),
                            binding = { ConversationRecording.Binding.Bound(keyA) }, bind = { true },
                            cloudBaseUrl = cloud.base,
                        ) { _, _ -> }
                    }
                    assertEquals(ConversationTurnRefusedException.OTHER_RIG, e.reason)
                    assertEquals(0, ollama.hits.get())
                    assertEquals(0, cloud.hits.get())
                }
            }
        }
    }

    // An unbound conversation on a direct Ollama works as before: no conversation probe.
    @Test
    fun anUnboundConversationOnADirectOllamaIsUnchanged() = Rig { _, p ->
        // #2545: a direct Ollama is first asked whether the model runs on it.
        when (p) {
            "/api/tags" -> 200 to """{"models":[{"name":"qwen:latest","size":5,"details":{"format":"gguf"}}]}"""
            "/api/show" -> 200 to """{"details":{"format":"gguf"},"modelfile":"FROM x"}"""
            else -> 200 to reply
        }
    }.use { ollama ->
        Rig { _, _ -> 200 to reply }.use { cloud ->
            var bound = false
            val src = dk.ternedal.modelrig.desktop.DesktopChatTurn.run(
                config(ollama, cloud, "/api/chat", true), conv, userId, "Hej", turn,
                binding = { ConversationRecording.Binding.Unbound }, bind = { bound = true; true },
                cloudBaseUrl = cloud.base,
            ) { _, _ -> }
            assertEquals(ChatResult.Source.LOCAL, src)
            assertTrue(ollama.seen.none { it.path.startsWith("/api/v1/conversations") })
            assertEquals(1, ollama.seen.count { it.path == "/api/chat" })
            assertTrue(ollama.seen.none { "x-kaliv-conversation-id" in it.headers })
            assertTrue(!bound)
        }
    }

    // On the rig itself, the same conversation is recorded and sent.
    @Test
    fun aRigBoundConversationOnItsRigIsRecorded() = Rig { m, p ->
        when {
            m == "GET" -> 200 to """{"conversations":[]}"""
            m == "PUT" -> 201 to ""
            else -> 200 to reply
        }
    }.use { rig ->
        Rig { _, _ -> 200 to reply }.use { cloud ->
            dk.ternedal.modelrig.desktop.DesktopChatTurn.run(
                config(rig, cloud, "/api/v1/chat", true), conv, userId, "Hej", turn,
                binding = { ConversationRecording.Binding.Bound(keyA) }, bind = { it == keyA },
                cloudBaseUrl = cloud.base,
            ) { _, _ -> }
            assertEquals(userId, rig.seen.last().headers["x-kaliv-client-message-id"])
            assertEquals(0, cloud.hits.get())
        }
    }

    // --- Codex P2 on #2613 ---

    private fun provenanceRig() = Rig { m, p ->
        when {
            m == "GET" -> 200 to """{"conversations":[]}"""
            m == "PUT" -> 201 to ""
            p == "/api/v1/chat" -> 200 to reply
            p.endsWith("/messages") -> 201 to ""
            else -> 404 to ""
        }
    }

    private fun turnOn(rig: Rig, cloud: Rig, preferLocal: Boolean, cloudKey: String = "k", bind: () -> Boolean = { true }) =
        dk.ternedal.modelrig.desktop.DesktopChatTurn.run(
            config(rig, cloud, "/api/v1/chat", preferLocal, cloudKey), conv, userId, "Hej", turn,
            binding = { ConversationRecording.Binding.Unbound }, bind = { bind() },
            cloudBaseUrl = cloud.base,
        ) { _, _ -> }

    private fun createdAs(rig: Rig): Pair<String, String>? = rig.seen.singleOrNull { it.method == "PUT" }?.body?.let { b ->
        val o = kotlinx.serialization.json.Json.parseToJsonElement(b) as kotlinx.serialization.json.JsonObject
        (o["source"] as kotlinx.serialization.json.JsonPrimitive).content to (o["model"] as kotlinx.serialization.json.JsonPrimitive).content
    }

    // #2613 review 6388292107: a conversation is created on the rig as the route that
    // actually answers -- read off the wire together with who answered.
    @Test
    fun aConversationIsCreatedAsTheRouteThatAnswers() {
        // Local first, the rig answers: created as the rig's.
        provenanceRig().use { rig -> Rig { _, _ -> 200 to reply }.use { cloud ->
            assertEquals(ChatResult.Source.LOCAL, turnOn(rig, cloud, preferLocal = true))
            assertEquals("rig" to "qwen", createdAs(rig))
            assertEquals(0, cloud.hits.get())
        } }
        // Cloud first, the cloud answers: the rig is only asked (read-only), nothing is
        // created or sent there during the turn (O5 creates it afterwards, as the cloud's).
        provenanceRig().use { rig -> Rig { _, _ -> 200 to reply }.use { cloud ->
            assertEquals(ChatResult.Source.CLOUD, turnOn(rig, cloud, preferLocal = false))
            assertTrue(rig.seen.all { it.method == "GET" }, "${rig.seen.map { it.method + " " + it.path }}")
            assertTrue(rig.seen.any { it.path == "/api/v1/conversations/$conv" }, "the authority was asked")
            assertNull(createdAs(rig))
        } }
        // Cloud first, the cloud fails, the rig answers: created as the rig's, recorded.
        provenanceRig().use { rig -> Rig { _, _ -> 502 to "" }.use { cloud ->
            assertEquals(ChatResult.Source.LOCAL, turnOn(rig, cloud, preferLocal = false))
            assertEquals("rig" to "qwen", createdAs(rig))
            assertEquals(1, cloud.hits.get())
            assertEquals(userId, rig.seen.single { it.path == "/api/v1/chat" }.headers["x-kaliv-client-message-id"])
        } }
        // Cloud first without a cloud key: the rig answers, created as the rig's.
        provenanceRig().use { rig -> Rig { _, _ -> 200 to reply }.use { cloud ->
            assertEquals(ChatResult.Source.LOCAL, turnOn(rig, cloud, preferLocal = false, cloudKey = ""))
            assertEquals("rig" to "qwen", createdAs(rig))
            assertEquals(0, cloud.hits.get())
        } }
    }

    // The preflight is fail-closed wherever it runs: anything it throws is the rig's
    // refusal, and the next source is not tried.
    @Test
    fun aFailingPreflightEndsTheTurn() = provenanceRig().use { rig ->
        Rig { _, _ -> 200 to reply }.use { cloud ->
            val e = assertFailsWith<ConversationTurnRefusedException> {
                turnOn(rig, cloud, preferLocal = true, bind = { throw java.sql.SQLException("disk") })
            }
            assertEquals(ConversationTurnRefusedException.REFUSED, e.reason)
            assertEquals(0, cloud.hits.get())
            assertTrue(rig.seen.none { it.path == "/api/v1/chat" })
        }
    }

    // #2613 review 6388492104: cloud first, the authority's refusal still comes before the
    // cloud -- a conversation the rig deleted, a store it cannot answer for -- and nothing is
    // created by the check. A new conversation, or a rig that keeps none, lets the cloud answer.
    @Test
    fun cloudFirstStillHonoursTheAuthority() {
        fun rigWith(get: Int) = Rig { m, p ->
            when {
                m == "GET" && p.startsWith("/api/v1/conversations?") -> 200 to """{"conversations":[]}"""
                m == "GET" -> get to (if (get == 410) """{"error":"conversation deleted"}""" else "")
                m == "PUT" -> 201 to ""
                p == "/api/v1/chat" -> 200 to reply
                else -> 201 to ""
            }
        }
        rigWith(410).use { rig -> Rig { _, _ -> 200 to reply }.use { cloud ->
            assertFailsWith<ConversationGoneException> { turnOn(rig, cloud, preferLocal = false) }
            assertEquals(0, cloud.hits.get())
            assertTrue(rig.seen.none { it.method == "PUT" || it.path == "/api/v1/chat" })
        } }
        for (status in listOf(503, 500, 401)) {
            rigWith(status).use { rig -> Rig { _, _ -> 200 to reply }.use { cloud ->
                val e = assertFailsWith<ConversationTurnRefusedException>("GET $status") { turnOn(rig, cloud, preferLocal = false) }
                assertEquals(ConversationTurnRefusedException.STORE_UNAVAILABLE, e.reason)
                assertEquals(0, cloud.hits.get())
            } }
        }
        for (status in listOf(404, 200)) {
            rigWith(status).use { rig -> Rig { _, _ -> 200 to reply }.use { cloud ->
                var bound = 0
                assertEquals(ChatResult.Source.CLOUD, turnOn(rig, cloud, preferLocal = false, bind = { bound++; true }), "GET $status")
                assertTrue(rig.seen.any { it.method == "GET" && it.path == "/api/v1/conversations/$conv" }, "GET $status: the authority was asked")
                assertTrue(rig.seen.none { it.method == "PUT" }, "the check creates nothing")
                assertEquals(1, bound, "bound locally before the cloud")
            } }
        }
        Rig { _, _ -> 404 to "" }.use { off -> Rig { _, _ -> 200 to reply }.use { cloud ->
            var bound = 0
            assertEquals(ChatResult.Source.CLOUD, turnOn(off, cloud, preferLocal = false, bind = { bound++; true }))
            assertEquals(1, off.hits.get(), "only the probe")
            assertEquals(0, bound, "no local binding while the rig keeps no conversations")
        } }
    }

    // #2613 review 6388845975: cloud first, the local binding is made before the cloud. A
    // binding that cannot be made, or that changes after the rig was asked, ends the turn.
    @Test
    fun cloudFirstBindsBeforeTheCloud() {
        provenanceRig().use { rig -> Rig { _, _ -> 200 to reply }.use { cloud ->
            val e = assertFailsWith<ConversationTurnRefusedException> {
                turnOn(rig, cloud, preferLocal = false, bind = { throw java.sql.SQLException("disk") })
            }
            assertEquals(ConversationTurnRefusedException.REFUSED, e.reason)
            assertEquals(0, cloud.hits.get())
        } }
        provenanceRig().use { rig -> Rig { _, _ -> 200 to reply }.use { cloud ->
            val e = assertFailsWith<ConversationTurnRefusedException> { turnOn(rig, cloud, preferLocal = false, bind = { false }) }
            assertEquals(ConversationTurnRefusedException.OTHER_RIG, e.reason)
            assertEquals(0, cloud.hits.get())
        } }
        provenanceRig().use { rig -> Rig { _, _ -> 200 to reply }.use { cloud ->
            var asked = false
            val e = assertFailsWith<ConversationTurnRefusedException> {
                dk.ternedal.modelrig.desktop.DesktopChatTurn.run(
                    config(rig, cloud, "/api/v1/chat", false), conv, userId, "Hej", turn,
                    binding = { if (asked) ConversationRecording.Binding.Bound("rig-b") else ConversationRecording.Binding.Unbound },
                    bind = { asked = true; true },
                    cloudBaseUrl = cloud.base,
                ) { _, _ -> }
            }
            assertEquals(ConversationTurnRefusedException.OTHER_RIG, e.reason)
            assertEquals(0, cloud.hits.get())
        } }
    }

    // #2613 review 6389671763: the binding changes while the probe runs and the rig keeps no
    // conversations (OFF, unavailable, unreachable): read again, nothing reaches the cloud.
    @Test
    fun aBindingChangedDuringAnUnavailableProbeKeepsTheCloudOut() {
        for (probe in listOf(404, 503, 401)) {
            var probed = false
            Rig { _, _ -> probed = true; probe to "" }.use { rig -> Rig { _, _ -> 200 to reply }.use { cloud ->
                val e = assertFailsWith<ConversationTurnRefusedException>("probe $probe") {
                    dk.ternedal.modelrig.desktop.DesktopChatTurn.run(
                        config(rig, cloud, "/api/v1/chat", false), conv, userId, "Hej", turn,
                        binding = { if (probed) ConversationRecording.Binding.Bound("rig-b") else ConversationRecording.Binding.Unbound },
                        bind = { true },
                        cloudBaseUrl = cloud.base,
                    ) { _, _ -> }
                }
                assertEquals(ConversationTurnRefusedException.OTHER_RIG, e.reason)
                assertEquals(0, cloud.hits.get(), "probe $probe: the cloud got nothing")
            } }
        }
    }

    // Cloud first, the cloud fails: the deferred preflight is fail-closed there too.
    @Test
    fun aFailingDeferredPreflightEndsTheTurn() = provenanceRig().use { rig ->
        Rig { _, _ -> 502 to "" }.use { cloud ->
            // The binding before the cloud succeeds; the one in the deferred preflight fails.
            var calls = 0
            val e = assertFailsWith<ConversationTurnRefusedException> {
                turnOn(rig, cloud, preferLocal = false, bind = { if (calls++ == 0) true else throw java.sql.SQLException("disk") })
            }
            assertEquals(ConversationTurnRefusedException.REFUSED, e.reason)
            assertEquals(2, calls)
            assertEquals(1, cloud.hits.get())
            assertTrue(rig.seen.none { it.path == "/api/v1/chat" })
        }
    }

    // O5: a cloud turn writes the conversation as the cloud's.
    @Test
    fun aCloudTurnCreatesACloudConversation() = provenanceRig().use { rig ->
        assertTrue(ConversationRecording.recordCloudTurn(ConversationClient(rig.base, "t"), true, conv, userId, "Hej", "Sky", "Hej", "c"))
        assertEquals("cloud" to "c", createdAs(rig))
    }

    // The conversation list is walked to its end: more pages than the per-conversation
    // message budget, and a rig that repeats its cursor does not loop.
    @Test
    fun theWholeConversationListIsWalked() {
        val n = 60
        fun cid(i: Int) = "aaaaaaaa-0000-4000-8000-%012d".format(i)
        Rig { _, p ->
            when {
                p.startsWith("/api/v1/conversations?") -> {
                    val i = Regex("cursor=p(\\d+)").find(p)?.groupValues?.get(1)?.toInt() ?: 0
                    val more = i + 1 < n
                    200 to """{"conversations":[{"id":"${cid(i)}","title":"T$i","source":"rig","model":"q","last_seq":1}],""" +
                        """"has_more":$more,"next_cursor":"${if (more) "p${i + 1}" else ""}"}"""
                }
                else -> {
                    val id = p.substringAfter("/conversations/").substringBefore("/")
                    200 to """{"messages":[{"seq":1,"role":"user","content":"x","device_id":"p","client_message_id":"${id.replaceRange(0, 8, "cccccccc")}"}],"has_more":false}"""
                }
            }
        }.use { rig ->
            val local = FakeLocal()
            assertEquals(ConversationSync.Result(n, n), ConversationSync.pull(ConversationClient(rig.base, "t"), local, keyA, maxPages = 50))
            assertEquals(n, local.rows.size)
        }
        Rig { _, p ->
            if (p.startsWith("/api/v1/conversations?")) 200 to """{"conversations":[],"has_more":true,"next_cursor":"same"}"""
            else 200 to """{"messages":[],"has_more":false}"""
        }.use { rig ->
            assertEquals(ConversationSync.Result(0, 0), ConversationSync.pull(ConversationClient(rig.base, "t"), FakeLocal(), keyA))
            assertTrue(rig.hits.get() <= 3, "a repeated cursor ends the walk: ${rig.hits.get()}")
        }
    }

    // The list guard itself: a rig that keeps handing out new cursors is stopped by it.
    @Test
    fun theListGuardStopsAnEndlessRig() {
        val n = java.util.concurrent.atomic.AtomicInteger()
        Rig { _, p ->
            if (p.startsWith("/api/v1/conversations?")) 200 to """{"conversations":[],"has_more":true,"next_cursor":"c${n.incrementAndGet()}"}"""
            else 200 to """{"messages":[],"has_more":false}"""
        }.use { rig ->
            assertEquals(ConversationSync.Result(0, 0), ConversationSync.pull(ConversationClient(rig.base, "t"), FakeLocal(), keyA, maxListPages = 7))
            assertEquals(1 + 7, rig.hits.get(), "probe + exactly the guard's pages")
        }
    }
}
