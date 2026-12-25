package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationClient
import dk.ternedal.modelrig.net.ConversationClient.RemoteConversation
import dk.ternedal.modelrig.net.ConversationClient.RemoteMessage
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Unified U1-S3b: what the rig holds reaches the phone, atomically per page, deduped by
 * client id, the rig winning over a provisional or different local copy, bound to one rig.
 * The real client against a MockWebServer rig with two-message pages; the phone's database
 * is a fake with the same rules as ChatDb.applyFromRig (that one is pinned by
 * ConversationSyncPersistenceTest).
 */
class ConversationSyncTest {
    private lateinit var server: MockWebServer
    private val rigA = "rig-a"
    private val convA = "aaaaaaaa-0000-4000-8000-000000000001"
    private val convB = "bbbbbbbb-0000-4000-8000-000000000002"
    private val rig = linkedMapOf<String, MutableList<JSONObject>>()
    private var available = true
    private val gone = mutableSetOf<String>()
    private val deletes = java.util.concurrent.CopyOnWriteArrayList<String>()
    @Volatile private var deleteFails = false
    @Volatile private var unknown = false
    @Volatile private var broken: String? = null
    @Volatile private var onePerPage = false

    private data class Row(val content: String, val provisional: Boolean, val media: Int)

    private class FakeLocal : ConversationSync.Local {
        val convs = mutableMapOf<String, String?>() // ref -> rig key
        val seqs = mutableMapOf<String, Long>()
        val rows = mutableMapOf<String, LinkedHashMap<String, Row>>() // ref -> client id -> row
        var failNext = 0
        val deleted = mutableSetOf<String>()
        val removed = mutableSetOf<String>()
        @Volatile var unreadable: Exception? = null
        @Synchronized override fun removedHere(ref: String): Boolean { unreadable?.let { throw it }; return ref in removed }
        @Synchronized override fun rigSeq(ref: String, rigKey: String): Long? = when {
            ref in removed -> null
            ref !in convs -> 0L
            convs[ref] != null && convs[ref] != rigKey -> null
            ref in deleted -> null
            else -> seqs[ref] ?: 0L
        }
        @Synchronized override fun applyFromRig(conv: RemoteConversation, rigKey: String, messages: List<RemoteMessage>, lastSeq: Long): ConversationSync.Applied {
            if (failNext > 0) { failNext--; throw IllegalStateException("insert failed") }
            if (conv.id in convs && convs[conv.id] != null && convs[conv.id] != rigKey) return ConversationSync.Applied(false, false, 0, 0)
            var created = false; var added = 0; var replaced = 0
            for (m in messages) {
                val existing = rows[conv.id]?.get(m.clientMessageId)
                when {
                    existing == null -> {
                        if (conv.id !in convs) { convs[conv.id] = rigKey; created = true }
                        rows.getOrPut(conv.id) { LinkedHashMap() }[m.clientMessageId] = Row(m.content, false, m.mediaJobs.size); added++
                    }
                    existing.provisional || existing.content != m.content -> {
                        rows[conv.id]!![m.clientMessageId] = Row(m.content, false, m.mediaJobs.size); replaced++
                    }
                }
            }
            if (conv.id in convs) { convs[conv.id] = convs[conv.id] ?: rigKey; seqs[conv.id] = maxOf(seqs[conv.id] ?: 0L, lastSeq) }
            return ConversationSync.Applied(true, created, added, replaced)
        }
        @Synchronized override fun boundRefs(rigKey: String): List<String> =
            convs.filter { it.value == rigKey && it.key !in deleted }.keys.toList()
        @Synchronized override fun markRigDeleted(ref: String, rigKey: String): Boolean =
            convs[ref] == rigKey && deleted.add(ref)
        @Synchronized fun hold(ref: String, clientId: String, content: String, provisional: Boolean = false, rigKey: String? = null) {
            if (ref !in convs) convs[ref] = rigKey
            rows.getOrPut(ref) { LinkedHashMap() }[clientId] = Row(content, provisional, 0)
        }
        fun texts(ref: String) = rows[ref]?.values?.map { it.content }.orEmpty()
    }

    private var nextId = 1
    private fun msg(conv: String, role: String, content: String, media: Boolean = false): String {
        val list = rig.getOrPut(conv) { mutableListOf() }
        val id = "cccccccc-0000-4000-8000-%012d".format(nextId++)
        val o = JSONObject().put("seq", list.size + 1).put("role", role).put("content", content)
            .put("device_id", "windows").put("client_message_id", id)
        if (media) o.put("media_jobs", JSONArray().put(JSONObject().put("job_id", "job$nextId").put("kind", "image")))
        list.add(o)
        return id
    }

    @Before
    fun setUp() {
        server = MockWebServer().apply {
            dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val path = request.path.orEmpty()
                    if (!available) return MockResponse().setResponseCode(404)
                    if (request.method == "DELETE") {
                        val id = path.substringAfterLast("/")
                        deletes.add(id)
                        if (unknown) return MockResponse().setResponseCode(404).setBody("""{"error":"unknown conversation"}""")
                        if (deleteFails) return MockResponse().setResponseCode(503).setBody("""{"error":"conversation log unavailable"}""")
                        synchronized(rig) { rig.remove(id) }
                        gone.add(id)
                        return MockResponse().setBody("""{"deleted":true,"purged":true,"already_deleted":false}""")
                    }
                    if (path.startsWith("/api/v1/conversations?")) {
                        val arr = JSONArray()
                        val second = "cursor=p2" in path
                        val shown = synchronized(rig) { if (!onePerPage) rig.toMap() else rig.entries.toList().let { l -> if (second) l.drop(1) else l.take(1) }.associate { it.key to it.value } }
                        val more = onePerPage && !second && rig.size > 1
                        run { shown.forEach { (id, m) -> arr.put(JSONObject().put("id", id).put("title", "T").put("source", "rig").put("model", "qwen").put("last_seq", m.size)) } }
                        return MockResponse().setBody(JSONObject().put("conversations", arr).put("has_more", more).put("next_cursor", if (more) "p2" else "").toString())
                    }
                    val m = Regex("/api/v1/conversations/([0-9a-f-]+)/messages\\?after_seq=(\\d+)&limit=(\\d+)").find(path)
                        ?: return MockResponse().setResponseCode(404)
                    val id = m.groupValues[1]
                    if (id == broken) return MockResponse().setResponseCode(503).setBody("""{"error":"conversation log unavailable"}""")
                    if (id in gone) return MockResponse().setResponseCode(410).setBody("""{"error":"conversation deleted"}""")
                    val after = m.groupValues[2].toLong()
                    val all = synchronized(rig) { rig[id].orEmpty().filter { it.getLong("seq") > after } }
                    val page = all.take(2)
                    val arr = JSONArray(); page.forEach { arr.put(it) }
                    val next = page.lastOrNull()?.getLong("seq") ?: after
                    return MockResponse().setBody(JSONObject().put("messages", arr).put("next_after_seq", next).put("has_more", all.size > 2).toString())
                }
            }
            start()
        }
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    private fun client() = ConversationClient(server.url("/").toString(), "t")
    private fun pull(local: FakeLocal) = ConversationSync.pull(client(), local, rigA)

    /** Anders 24/12: what was removed on the phone is deleted on the rig, and never taken from it. */
    @Test
    fun aConversationRemovedHereIsDeletedOnTheRigNotTaken() {
        msg(convA, "user", "a1"); msg(convB, "user", "b1")
        val local = FakeLocal().apply { removed.add(convA) }
        val r = pull(local)
        assertEquals(ConversationSync.Result(1, 1, deletedOnRig = 1), r)
        assertEquals(listOf(convA), deletes)
        assertEquals("only that one", setOf(convB), rig.keys)
        assertEquals(emptyList<String>(), local.texts(convA))
        assertEquals(listOf("b1"), local.texts(convB))
        assertEquals("settled: the rig is not asked again", 0, pull(local).deletedOnRig)
        assertEquals(1, deletes.size)
    }

    /** A conversation the rig cannot give does not keep the removed ones there, wherever they are listed. */
    @Test
    fun aFailedPullStillDeletesWhatWasRemoved() {
        msg(convB, "user", "b1"); msg(convA, "user", "a1")
        broken = convB
        onePerPage = true // the pull ends on the first page and never comes to the second
        val local = FakeLocal().apply { removed.add(convA) }
        try {
            pull(local); org.junit.Assert.fail("the failure is still the caller's")
        } catch (_: dk.ternedal.modelrig.net.ModelRigException) {
        }
        assertEquals(listOf(convA), deletes)
        assertEquals(setOf(convB), rig.keys)
        // P2.1 on 80906718: the database fails too, on the way out. The first failure is the one given.
        val second = IllegalStateException("database is locked")
        local.unreadable = second
        try {
            pull(local); org.junit.Assert.fail("the failure is still the caller's")
        } catch (first: dk.ternedal.modelrig.net.ModelRigException) {
            assertEquals(listOf<Throwable>(second), first.suppressed.toList())
        }
    }

    /** "I never had it" settles it only from the rig that is known to have it. */
    @Test
    fun onlyTheConversationsOwnRigCanSayItIsNotThere() {
        val removed = ConversationSync.Removed(convA, rigA)
        available = false // no such route: not an answer
        assertEquals(false, ConversationSync.deletedNow(client(), removed, rigA))
        available = true
        unknown = true
        assertEquals(true, ConversationSync.deletedNow(client(), removed, rigA))
        assertEquals("another rig", false, ConversationSync.deletedNow(client(), removed, "rig-b"))
        assertEquals("no pairing", false, ConversationSync.deletedNow(client(), removed, null))
        unknown = false
        assertEquals("deleted is deleted, also after pairing anew", true, ConversationSync.deletedNow(client(), removed, "rig-a-paired-again"))
        deleteFails = true
        assertEquals(false, ConversationSync.deletedNow(client(), removed, rigA))
        assertEquals("no rig", false, ConversationSync.deletedNow(null, removed, rigA))
    }

    /** The rig could not delete it: it stays away from the phone, and the next pull tries again. */
    @Test
    fun aDeletionTheRigRefusesIsTriedAgain() {
        msg(convA, "user", "a1")
        val local = FakeLocal().apply { removed.add(convA) }
        deleteFails = true
        repeat(2) { assertEquals(ConversationSync.Result(0, 0), pull(local)) }
        assertEquals(listOf(convA, convA), deletes)
        assertEquals(emptyList<String>(), local.texts(convA))
        // Paired anew meanwhile: the same rig under another key still gets it.
        deleteFails = false
        assertEquals(1, ConversationSync.pull(client(), local, "rig-a-paired-again").deletedOnRig)
        assertTrue(rig.isEmpty())
    }

    /** U1-S3e rev. 4: the receipt's read of one conversation, after a recorded voice turn. */
    @Test
    fun pullOneTakesOnlyThatConversationsNewMessages() {
        msg(convA, "user", "a1"); msg(convA, "assistant", "a2"); msg(convA, "user", "a3")
        msg(convB, "user", "b1")
        val local = FakeLocal()
        local.hold(convA, "x", "a1", rigKey = rigA)
        local.seqs[convA] = 1
        val conv = RemoteConversation(convA, "T", "rig", "m", 0)
        assertEquals(ConversationSync.One(ConversationSync.Result(0, 2, 0), complete = true), ConversationSync.pullOne(client(), local, rigA, conv))
        assertEquals(listOf("a1", "a2", "a3"), local.texts(convA))
        assertTrue("another conversation is not touched", local.texts(convB).isEmpty())
        // Another rig's conversation: nothing is taken.
        val other = FakeLocal().apply { hold(convA, "x", "mine", rigKey = "rig-b") }
        assertEquals(ConversationSync.One(ConversationSync.Result(0, 0), complete = false), ConversationSync.pullOne(client(), other, rigA, conv))
        assertEquals(listOf("mine"), other.texts(convA))
        // A rig that cannot be read throws; the caller keeps what it has.
        available = false
        val fresh = FakeLocal().apply { hold(convA, "x", "a1", rigKey = rigA) }
        try {
            ConversationSync.pullOne(client(), fresh, rigA, conv); org.junit.Assert.fail("expected a failed read")
        } catch (_: dk.ternedal.modelrig.net.ModelRigException) {
        }
        assertEquals(listOf("a1"), fresh.texts(convA))
    }

    /** Rev. 6 (P2.4f): only pages exactly as the rig writes them end a read as complete. */
    @Test
    fun aMalformedPageNeverEndsAReadAsComplete() {
        val u = "dddddddd-0000-4000-8000-000000000001"
        val v = "dddddddd-0000-4000-8000-000000000002"
        fun row(seq: Any?, cid: String = u, role: String = "user", content: Any? = "Hej", jobs: String = "") =
            """{${if (seq != null) "\"seq\":$seq," else ""}"role":"$role",${if (content != null) "\"content\":${JSONObject.quote(content.toString())}," else ""}"device_id":"pc","client_message_id":"$cid"$jobs}"""
        // next_after_seq as the rig writes it: the last row's seq, or after_seq (0) when empty.
        fun page(vararg rows: String, more: String = "false"): String {
            val next = Regex("\"seq\":(\\d+)").findAll(rows.lastOrNull().orEmpty()).lastOrNull()?.groupValues?.get(1) ?: "0"
            return """{"messages":[${rows.joinToString(",")}],"next_after_seq":$next,"has_more":$more}"""
        }
        val cases = linkedMapOf(
            "empty object" to "{}",
            "no has_more" to """{"messages":[]}""",
            "has_more not a boolean" to """{"messages":[],"has_more":"false"}""",
            "messages null" to """{"messages":null,"has_more":false}""",
            "an empty page that says more" to page(more = "true"),
            "a row that is not an object" to """{"messages":[1],"has_more":false}""",
            "a row with another role" to page(row(1, role = "system")),
            "a row without a valid id" to page(row(1, cid = "nope")),
            "a row without seq" to page(row(null)),
            "a seq that does not rise" to page(row(2), row(2, cid = v)),
            "a seq not past after_seq" to page(row(0)),
            "a fractional seq" to page(row("1.5")),
            "content that is not a string" to page(row(1, content = null)),
            "media_jobs that is not an array" to page(row(1, jobs = ",\"media_jobs\":{}")),
            "a media job that cannot be read" to page(row(1, jobs = ",\"media_jobs\":[{\"kind\":\"image\"}]")),
            // Rev. 7 (P2.4g, N6)
            "a gap from after_seq" to page(row(3)),
            "a gap between rows" to page(row(1), row(3, cid = v)),
            "no next_after_seq" to """{"messages":[${row(1)}],"has_more":false}""",
            "next_after_seq not the last seq" to page(row(1)).replace("\"next_after_seq\":1", "\"next_after_seq\":2"),
            "next_after_seq on an empty page not after_seq" to page().replace("\"next_after_seq\":0", "\"next_after_seq\":4"),
            "a numeric job id" to page(row(1, jobs = ",\"media_jobs\":[{\"job_id\":7,\"kind\":\"image\"}]")),
        )
        val single = MockWebServer()
        var body = ""
        single.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest) = MockResponse().setBody(body)
        }
        single.start()
        try {
            val c = ConversationClient(single.url("/").toString(), "t")
            val conv = RemoteConversation(convA, "T", "rig", "m", 0)
            for ((name, b) in cases) {
                body = b
                val local = FakeLocal().apply { convs[convA] = rigA }
                org.junit.Assert.assertFalse(name, ConversationSync.pullOne(c, local, rigA, conv).complete)
            }
            // The sync still takes the valid rows of a page with an invalid one, as before.
            body = page(row(1), row(2, cid = v, role = "system"))
            val mixed = FakeLocal().apply { convs[convA] = rigA }
            val r = ConversationSync.pullOne(c, mixed, rigA, conv)
            assertEquals(listOf("Hej"), mixed.texts(convA))
            org.junit.Assert.assertFalse(r.complete)
            // Rev. 7 (P2.4g): a page with a gap gives its rows but never moves the read position,
            // so the next read starts where the last trusted one ended and can be complete.
            body = page(row(3, cid = v))
            val gapped = FakeLocal().apply { convs[convA] = rigA }
            val first = ConversationSync.pullOne(c, gapped, rigA, conv)
            org.junit.Assert.assertFalse(first.complete)
            assertEquals(0L, gapped.seqs[convA] ?: 0L)
            body = page(row(1), row(2, cid = "dddddddd-0000-4000-8000-000000000003", role = "assistant"), row(3, cid = v))
            val second = ConversationSync.pullOne(c, gapped, rigA, conv)
            assertTrue("the next read is complete", second.complete)
            assertEquals(3L, gapped.seqs[convA])
            assertEquals(3, gapped.rows[convA]!!.size)
            // A page with a gap that says more: the read stops there, so a following valid page
            // (asked after the gap) cannot carry the position past the missing rows either.
            val asked = mutableListOf<String>()
            single.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val after = Regex("after_seq=(\\d+)").find(request.path.orEmpty())!!.groupValues[1]
                    asked.add(after)
                    return MockResponse().setBody(
                        if (after == "0") page(row(3, cid = v), more = "true")
                        else page(row(4, cid = "dddddddd-0000-4000-8000-000000000004")).replace("\"seq\":4", "\"seq\":4"),
                    )
                }
            }
            val stopped = FakeLocal().apply { convs[convA] = rigA }
            org.junit.Assert.assertFalse(ConversationSync.pullOne(c, stopped, rigA, conv).complete)
            assertEquals(listOf("0"), asked)
            assertEquals(0L, stopped.seqs[convA] ?: 0L)
            single.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest) = MockResponse().setBody(body)
            }
            // Rev. 8 (P2.4h): rows the phone cannot process, before a valid one, on a page whose
            // seq is contiguous: the valid row is taken, the position stays before them.
            for (bad in listOf(row(1, cid = "nope"), row(1, role = "system"), row(1, content = null),
                row(1, jobs = ",\"media_jobs\":[{\"job_id\":\"j\",\"kind\":\"hologram\"}]"))) {
                body = page(bad, row(2, cid = v))
                val held = FakeLocal().apply { convs[convA] = rigA }
                val first = ConversationSync.pullOne(c, held, rigA, conv)
                org.junit.Assert.assertFalse(bad, first.complete)
                assertEquals(bad, 0L, held.seqs[convA] ?: 0L)
                assertTrue(bad, held.rows[convA].orEmpty().containsKey(v))
                // The next read, of the same journal now readable, starts at 0 and completes.
                body = page(row(1), row(2, cid = v))
                assertTrue(ConversationSync.pullOne(c, held, rigA, conv).complete)
                assertEquals(2L, held.seqs[convA])
            }
            // A row that is not an object at all, ahead of a valid one: the position stays.
            body = page("7", row(1, cid = v))
            val notObject = FakeLocal().apply { convs[convA] = rigA }
            ConversationSync.pullOne(c, notObject, rigA, conv)
            assertEquals(0L, notObject.seqs[convA] ?: 0L)
            // A valid run, then a row it cannot process: the position stops at the run's end.
            body = page(row(1), row(2, cid = v, role = "system"), row(3, cid = "dddddddd-0000-4000-8000-000000000003"))
            val run = FakeLocal().apply { convs[convA] = rigA }
            ConversationSync.pullOne(c, run, rigA, conv)
            assertEquals(1L, run.seqs[convA])
            // A wrong next_after_seq does not move it either.
            body = page(row(1)).replace("\"next_after_seq\":1", "\"next_after_seq\":9")
            val wrongNext = FakeLocal().apply { convs[convA] = rigA }
            ConversationSync.pullOne(c, wrongNext, rigA, conv)
            assertEquals(0L, wrongNext.seqs[convA] ?: 0L)
            // As the rig writes them: complete, also with media_jobs null or absent (older rows).
            for (b in listOf(
                page(),
                page(row(1), row(2, cid = v, role = "assistant", jobs = ",\"media_jobs\":null")),
                page(row(1, jobs = ",\"media_jobs\":[]")),
                page(row(1, jobs = ",\"media_jobs\":[{\"job_id\":\"j1\",\"kind\":\"image\"}]")),
            )) {
                body = b
                assertTrue(b, ConversationSync.pullOne(c, FakeLocal().apply { convs[convA] = rigA }, rigA, conv).complete)
            }
        } finally {
            single.shutdown()
        }
    }

    /** Rev. 5 (P2.4d, N5): complete only when the journal was read to its end. */
    @Test
    fun pullOneSaysWhetherItReadTheJournalToItsEnd() {
        repeat(5) { msg(convA, if (it % 2 == 0) "user" else "assistant", "m$it") }
        val conv = RemoteConversation(convA, "T", "rig", "m", 0)
        fun bound() = FakeLocal().apply { convs[convA] = rigA }
        // Three two-message pages: the page limit stops it short.
        val capped = ConversationSync.pullOne(client(), bound(), rigA, conv, maxPages = 2)
        assertEquals(ConversationSync.Result(0, 4, 0), capped.result)
        org.junit.Assert.assertFalse("a page limit is not the end", capped.complete)
        assertTrue(ConversationSync.pullOne(client(), bound(), rigA, conv, maxPages = 3).complete)
        // Nothing new after the local seq: an empty last page is the end.
        val upToDate = bound().apply { seqs[convA] = 5 }
        assertEquals(ConversationSync.One(ConversationSync.Result(0, 0), complete = true), ConversationSync.pullOne(client(), upToDate, rigA, conv))
        // A page the database refuses (the conversation became another rig's meanwhile).
        val refusing = object : ConversationSync.Local by bound() {
            override fun applyFromRig(conv: RemoteConversation, rigKey: String, messages: List<RemoteMessage>, lastSeq: Long) =
                ConversationSync.Applied(false, false, 0, 0)
        }
        org.junit.Assert.assertFalse(ConversationSync.pullOne(client(), refusing, rigA, conv).complete)
        // Deleted on the rig between the turn and the read (its 410): not complete.
        gone.add(convA)
        org.junit.Assert.assertFalse(ConversationSync.pullOne(client(), bound(), rigA, conv).complete)
        gone.remove(convA)
        // Another rig's, or one deleted on the rig: no call to the rig at all.
        val before = server.requestCount
        val others = FakeLocal().apply { convs[convA] = "rig-b" }
        val deleted = bound().apply { this.deleted.add(convA) }
        for (l in listOf(others, deleted)) {
            assertEquals(ConversationSync.One(ConversationSync.Result(0, 0), complete = false), ConversationSync.pullOne(client(), l, rigA, conv))
        }
        assertEquals("no request", before, server.requestCount)
    }

    @Test
    fun aConversationFromAnotherDeviceAppearsOnce() {
        msg(convA, "user", "Hvor skal vi hen?")
        msg(convA, "assistant", "Bornholm")
        msg(convA, "user", "Hvornår?")
        val local = FakeLocal()
        assertEquals(ConversationSync.Result(1, 3, 0), pull(local))
        assertEquals(listOf("Hvor skal vi hen?", "Bornholm", "Hvornår?"), local.texts(convA))
        assertEquals(ConversationSync.Result(0, 0, 0), pull(local))
        msg(convA, "assistant", "I juli")
        assertEquals(ConversationSync.Result(0, 1, 0), pull(local))
    }

    @Test
    fun whatThePhoneAlreadyHoldsIsNotAddedTwice() {
        val local = FakeLocal()
        local.hold(convB, msg(convB, "user", "fra telefonen"), "fra telefonen")
        local.hold(convB, msg(convB, "assistant", "svar"), "svar")
        msg(convB, "user", "fra pc'en")
        assertEquals(ConversationSync.Result(0, 1, 0), pull(local))
        assertEquals(listOf("fra telefonen", "svar", "fra pc'en"), local.texts(convB))
    }

    // P2.1: the phone saved a stopped/partial reply under the reply's id; the rig holds the
    // complete one. The rig's replaces it, once.
    @Test
    fun aProvisionalReplyIsReplacedByTheRigsCompleteOne() {
        val local = FakeLocal()
        local.hold(convB, msg(convB, "user", "spørgsmål"), "spørgsmål")
        val replyId = msg(convB, "assistant", "det fulde svar")
        local.hold(convB, replyId, "det ful\n\n_[afbrudt]_", provisional = true)
        assertEquals(ConversationSync.Result(0, 0, 1), pull(local))
        assertEquals(listOf("spørgsmål", "det fulde svar"), local.texts(convB))
        assertEquals(ConversationSync.Result(0, 0, 0), pull(local))
    }

    // The rig is the authority: a local copy with other text under the same id gives way.
    @Test
    fun aDifferentLocalCopyGivesWayToTheRig() {
        val local = FakeLocal()
        local.hold(convB, msg(convB, "assistant", "riggens svar"), "skyens svar")
        assertEquals(ConversationSync.Result(0, 0, 1), pull(local))
        assertEquals(listOf("riggens svar"), local.texts(convB))
    }

    // The display form is applied before comparing, so the phone's own (stripped) reply is
    // not rewritten on every sync.
    @Test
    fun theDisplayFormIsComparedNotTheRawText() {
        val local = FakeLocal()
        local.hold(convB, msg(convB, "assistant", "Hej 👋"), "Hej")
        val r = ConversationSync.pull(client(), local, rigA, normalize = { it.replace(" 👋", "") })
        assertEquals(ConversationSync.Result(0, 0, 0), r)
    }

    // P2.1b: only the reply is cleaned for display; the user's own words are kept exactly,
    // imported or already on the phone, and a repeated pull changes nothing.
    @Test
    fun theUsersWordsAreNeverCleaned() {
        val local = FakeLocal()
        local.hold(convB, msg(convB, "user", "Hej 👋  der"), "Hej 👋  der")
        msg(convB, "assistant", "Svar 👋")
        msg(convB, "user", "Ny 🎉 ")
        val clean: (String) -> String = { it.replace(" 👋", "").replace(" 🎉", "") }
        assertEquals(ConversationSync.Result(0, 2, 0), ConversationSync.pull(client(), local, rigA, normalize = clean))
        assertEquals(listOf("Hej 👋  der", "Svar", "Ny 🎉 "), local.texts(convB))
        assertEquals(ConversationSync.Result(0, 0, 0), ConversationSync.pull(client(), local, rigA, normalize = clean))
    }

    // P2.2: a page that fails to apply is not acknowledged; the next pull reads it again.
    @Test
    fun aFailedPageIsReadAgain() {
        msg(convA, "user", "a")
        msg(convA, "assistant", "b")
        val local = FakeLocal()
        local.failNext = 1
        runCatching { pull(local) }
        assertEquals(0L, local.seqs[convA] ?: 0L)
        assertEquals(ConversationSync.Result(1, 2, 0), pull(local))
    }

    // P2.2: a media-only message between two texts is taken, not acknowledged and dropped.
    @Test
    fun aMediaOnlyMessageIsTaken() {
        msg(convA, "user", "lav et billede")
        msg(convA, "assistant", "", media = true)
        msg(convA, "user", "tak")
        val local = FakeLocal()
        assertEquals(ConversationSync.Result(1, 3, 0), pull(local))
        assertEquals(1, local.rows[convA]!!.values.toList()[1].media)
    }

    // P2.2: pulls at the same moment take each message once.
    @Test
    fun concurrentPullsTakeEachMessageOnce() {
        repeat(5) { msg(convA, if (it % 2 == 0) "user" else "assistant", "m$it") }
        val local = FakeLocal()
        val pool = Executors.newFixedThreadPool(4)
        val start = CountDownLatch(1)
        val results = (1..4).map { pool.submit<ConversationSync.Result> { start.await(); pull(local) } }
        start.countDown()
        val added = results.sumOf { it.get(10, TimeUnit.SECONDS).messagesAdded }
        pool.shutdown()
        assertEquals(5, added)
        assertEquals(5, local.texts(convA).size)
    }

    // P2.5: a conversation bound to another rig is left alone.
    @Test
    fun anotherRigsConversationIsLeftAlone() {
        msg(convA, "user", "fra rig A")
        val local = FakeLocal()
        local.hold(convA, "dddddddd-0000-4000-8000-000000000009", "min", rigKey = "rig-b")
        assertEquals(ConversationSync.Result(0, 0, 0), pull(local))
        assertEquals(listOf("min"), local.texts(convA))
    }

    @Test
    fun noSyncWithoutTheRig() {
        msg(convA, "user", "x")
        available = false
        val local = FakeLocal()
        assertEquals(ConversationSync.Result(0, 0, 0), pull(local))
        assertEquals("only the probe", 1, server.requestCount)
    }

    @Test
    fun aConversationDeletedMeanwhileIsSkipped() {
        msg(convA, "user", "x")
        msg(convB, "user", "y")
        gone.add(convA)
        val local = FakeLocal()
        assertEquals(ConversationSync.Result(1, 1, 0), pull(local))
        assertTrue(convA !in local.convs)
    }

    @Test
    fun theRigKeyIsStableAndNeedsAToken() {
        assertEquals(ConversationSync.rigKey("tok"), ConversationSync.rigKey("tok"))
        assertTrue(ConversationSync.rigKey("tok") != ConversationSync.rigKey("other"))
        assertEquals(null, ConversationSync.rigKey(null))
        assertEquals(null, ConversationSync.rigKey(" "))
    }

    @Test
    fun aRetrySendsOnlyWhatCameBeforeItsQuestion() {
        // A fails, then B fails; retrying A must not send B as the current question.
        data class M(val role: String, val text: String, val error: Boolean = false)
        val screen = listOf(M("user", "A"), M("assistant", "fejl A", true), M("user", "B"), M("assistant", "fejl B", true))
        val h = TurnHistory.forRetry(screen, 1) { it.error }
        assertEquals(listOf(M("user", "A")), h)
        val h2 = TurnHistory.forRetry(screen, 3) { it.error }
        assertEquals(listOf(M("user", "A"), M("user", "B")), h2)
    }

    private fun listRig(handler: (String) -> MockResponse): MockWebServer = MockWebServer().apply {
        dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse = handler(request.path.orEmpty())
        }
        start()
    }

    // Codex P2 on #2613, same on Android: the conversation list is walked to its end --
    // more list pages than the message-page budget -- and a repeated cursor ends it.
    @Test
    fun theWholeConversationListIsWalked() {
        val n = 60
        fun cid(i: Int) = "aaaaaaaa-0000-4000-8000-%012d".format(i)
        val server = listRig { path ->
            if (path.startsWith("/api/v1/conversations?")) {
                val i = Regex("cursor=p(\\d+)").find(path)?.groupValues?.get(1)?.toInt() ?: 0
                val o = JSONObject().put("conversations", JSONArray().put(
                    JSONObject().put("id", cid(i)).put("title", "T").put("source", "rig").put("model", "q").put("last_seq", 1),
                )).put("has_more", i + 1 < n)
                // The rig's own format (conversations.go): "" on the last page.
                o.put("next_cursor", if (i + 1 < n) "p${i + 1}" else "")
                MockResponse().setBody(o.toString())
            } else {
                val id = path.substringAfter("/conversations/").substringBefore("/")
                val m = JSONObject().put("seq", 1).put("role", "user").put("content", "x").put("device_id", "p")
                    .put("client_message_id", "cccccccc" + id.substring(8))
                MockResponse().setBody(JSONObject().put("messages", JSONArray().put(m)).put("has_more", false).toString())
            }
        }
        try {
            val local = FakeLocal()
            val r = ConversationSync.pull(ConversationClient(server.url("/").toString(), "t"), local, rigA, maxPages = 50)
            assertEquals(ConversationSync.Result(n, n, 0), r)
            assertEquals(n, local.convs.size)
        } finally {
            server.shutdown()
        }
        val same = listRig { path ->
            if (path.startsWith("/api/v1/conversations?")) MockResponse().setBody("""{"conversations":[],"has_more":true,"next_cursor":"same"}""")
            else MockResponse().setBody("""{"messages":[],"has_more":false}""")
        }
        try {
            assertEquals(ConversationSync.Result(0, 0, 0), ConversationSync.pull(ConversationClient(same.url("/").toString(), "t"), FakeLocal(), rigA))
            assertTrue("a repeated cursor ends the walk: ${same.requestCount}", same.requestCount <= 3)
        } finally {
            same.shutdown()
        }
    }

    // The guard itself: a rig handing out new cursors forever is stopped by it.
    @Test
    fun theListGuardStopsAnEndlessRig() {
        var n = 0
        val server = listRig { path ->
            if (path.startsWith("/api/v1/conversations?")) {
                synchronized(this) { n++ }
                MockResponse().setBody("""{"conversations":[],"has_more":true,"next_cursor":"c$n"}""")
            } else MockResponse().setBody("""{"messages":[],"has_more":false}""")
        }
        try {
            assertEquals(ConversationSync.Result(0, 0, 0), ConversationSync.pull(ConversationClient(server.url("/").toString(), "t"), FakeLocal(), rigA, maxListPages = 7))
            assertEquals("probe + exactly the guard's pages", 1 + 7, server.requestCount)
        } finally {
            server.shutdown()
        }
    }

    // U1-S3c (#2541, 17/12: "markér som slettet, behold lokalt"): only the rig's own 410
    // marks a conversation deleted; absence, 404 or an error does not; another rig's
    // conversation is never asked for; an incomplete walk asks for nothing.
    @Test
    fun onlyTheRigsOwn410MarksAConversationDeleted() {
        fun cid(i: Int) = "aaaaaaaa-0000-4000-8000-%012d".format(i)
        val listed = cid(1); val gone = cid(2); val missing = cid(3); val broken = cid(4); val other = cid(5); val goneOnRead = cid(6)
        val asked = java.util.Collections.synchronizedList(mutableListOf<String>())
        val server = listRig { path ->
            if (path.startsWith("/api/v1/conversations?")) {
                MockResponse().setBody(JSONObject().put("conversations", JSONArray()
                    .put(JSONObject().put("id", listed).put("title", "T").put("source", "rig").put("model", "q").put("last_seq", 0))
                    .put(JSONObject().put("id", goneOnRead).put("title", "T").put("source", "rig").put("model", "q").put("last_seq", 5)),
                ).put("has_more", false).toString())
            } else if (path.startsWith("/api/v1/conversations/")) {
                val id = path.substringAfter("/conversations/").substringBefore("/")
                asked.add(id)
                when (id) {
                    gone, goneOnRead -> MockResponse().setResponseCode(410).setBody("""{"error":"conversation deleted"}""")
                    missing -> MockResponse().setResponseCode(404).setBody("""{"error":"not found"}""")
                    broken -> MockResponse().setResponseCode(503).setBody("""{"error":"unavailable"}""")
                    else -> MockResponse().setBody("""{"messages":[],"has_more":false}""")
                }
            } else MockResponse().setBody("""{"messages":[],"has_more":false}""")
        }
        try {
            val local = FakeLocal()
            for (ref in listOf(listed, gone, missing, broken, goneOnRead)) local.convs[ref] = rigA
            local.convs[other] = "rig-b"
            val r = ConversationSync.pull(ConversationClient(server.url("/").toString(), "t"), local, rigA)
            assertEquals(2, r.markedDeleted)
            assertEquals(setOf(gone, goneOnRead), local.deleted)
            assertTrue("another rig's conversation is never asked for: $asked", other !in asked)
            assertTrue("a listed conversation is not probed: $asked", asked.count { it == listed } == 0)
            // Marked once: the next pull neither asks again nor counts it.
            asked.clear()
            val again = ConversationSync.pull(ConversationClient(server.url("/").toString(), "t"), local, rigA)
            assertEquals(0, again.markedDeleted)
            assertTrue("a marked conversation is not asked for again: $asked", gone !in asked && goneOnRead !in asked)
        } finally {
            server.shutdown()
        }
    }

    @Test
    fun anIncompleteListWalkMarksNothing() {
        val gone = "aaaaaaaa-0000-4000-8000-000000000009"
        val server = listRig { path ->
            if (path.startsWith("/api/v1/conversations?")) MockResponse().setBody("""{"conversations":[],"has_more":true,"next_cursor":"same"}""")
            else if (path.startsWith("/api/v1/conversations/")) MockResponse().setResponseCode(410).setBody("""{"error":"conversation deleted"}""")
            else MockResponse().setBody("""{"messages":[],"has_more":false}""")
        }
        try {
            val local = FakeLocal().apply { convs[gone] = rigA }
            val r = ConversationSync.pull(ConversationClient(server.url("/").toString(), "t"), local, rigA)
            assertEquals(0, r.markedDeleted)
            assertTrue(local.deleted.isEmpty())
            val capped = ConversationSync.pull(ConversationClient(server.url("/").toString(), "t"), local, rigA, maxListPages = 1)
            assertEquals(0, capped.markedDeleted)
        } finally {
            server.shutdown()
        }
    }

    // U1-S3c (P2.5 on #2629): a page that is not a page ends the pull; nothing is asked for.
    @Test
    fun aListThatIsNotAPageAsksForNothing() {
        val gone = "aaaaaaaa-0000-4000-8000-000000000010"
        val asked = java.util.Collections.synchronizedList(mutableListOf<String>())
        val server = listRig { path ->
            if (path.startsWith("/api/v1/conversations?")) MockResponse().setBody("{}")
            else if (path.startsWith("/api/v1/conversations/")) {
                asked.add(path)
                MockResponse().setResponseCode(410).setBody("""{"error":"conversation deleted"}""")
            } else MockResponse().setBody("""{"messages":[],"has_more":false}""")
        }
        try {
            val local = FakeLocal().apply { convs[gone] = rigA }
            try {
                ConversationSync.pull(ConversationClient(server.url("/").toString(), "t"), local, rigA)
                org.junit.Assert.fail("{} was taken as a page")
            } catch (_: dk.ternedal.modelrig.net.ModelRigException) {
            }
            assertTrue(asked.isEmpty())
            assertTrue(local.deleted.isEmpty())
        } finally {
            server.shutdown()
        }
    }

    // U1-S3c (P2.5 on #2629, rev. 2): a cursor repeated onto a "last" page is not the end;
    // nothing missing is asked for.
    @Test
    fun aRepeatedCursorOntoALastPageAsksForNothing() {
        val gone = "aaaaaaaa-0000-4000-8000-000000000011"
        val asked = java.util.Collections.synchronizedList(mutableListOf<String>())
        var listCalls = 0
        val server = listRig { path ->
            if (path.startsWith("/api/v1/conversations?")) {
                listCalls++
                if (listCalls == 1) MockResponse().setBody("""{"conversations":[],"has_more":true,"next_cursor":"x"}""")
                else MockResponse().setBody("""{"conversations":[],"has_more":true,"next_cursor":"x"}""")
            } else if (path.startsWith("/api/v1/conversations/")) {
                asked.add(path)
                MockResponse().setResponseCode(410).setBody("""{"error":"conversation deleted"}""")
            } else MockResponse().setBody("""{"messages":[],"has_more":false}""")
        }
        try {
            val local = FakeLocal().apply { convs[gone] = rigA }
            val r = ConversationSync.pull(ConversationClient(server.url("/").toString(), "t"), local, rigA)
            assertEquals(0, r.markedDeleted)
            assertTrue("nothing asked for: $asked", asked.isEmpty())
        } finally {
            server.shutdown()
        }
    }

    // U1-S3c (P2.1 on #2629, rev. 2): a listed conversation whose message read answers the
    // exact 410 is marked only when the authority's own read confirms it.
    @Test
    fun aReadsOwn410MarksOnlyWhenTheAuthorityConfirms() {
        val conv = "aaaaaaaa-0000-4000-8000-000000000012"
        for (authority in listOf(410, 200)) {
            val server = listRig { path ->
                when {
                    path.startsWith("/api/v1/conversations?") -> MockResponse().setBody(JSONObject().put("conversations", JSONArray()
                        .put(JSONObject().put("id", conv).put("title", "T").put("source", "rig").put("model", "q").put("last_seq", 3)),
                    ).put("has_more", false).toString())
                    path.startsWith("/api/v1/conversations/$conv/messages") ->
                        MockResponse().setResponseCode(410).setBody("""{"error":"conversation deleted"}""")
                    path.startsWith("/api/v1/conversations/$conv") ->
                        if (authority == 410) MockResponse().setResponseCode(410).setBody("""{"error":"conversation deleted"}""")
                        else MockResponse().setBody("""{"id":"$conv"}""")
                    else -> MockResponse().setBody("""{"messages":[],"has_more":false}""")
                }
            }
            try {
                val local = FakeLocal().apply { convs[conv] = rigA }
                val r = ConversationSync.pull(ConversationClient(server.url("/").toString(), "t"), local, rigA)
                assertEquals("authority $authority", if (authority == 410) 1 else 0, r.markedDeleted)
            } finally {
                server.shutdown()
            }
        }
    }

    // U1-S3c (P2.5 on #2629, rev. 3): the rig's real last page ({"has_more":false,
    // "next_cursor":""}) ends the walk: missing conversations are asked for.
    @Test
    fun theRigsRealLastPageEndsTheWalk() {
        val gone = "aaaaaaaa-0000-4000-8000-000000000013"
        val asked = java.util.Collections.synchronizedList(mutableListOf<String>())
        val server = listRig { path ->
            if (path.startsWith("/api/v1/conversations?")) MockResponse().setBody("""{"conversations":[],"next_cursor":"","has_more":false}""")
            else if (path.startsWith("/api/v1/conversations/")) {
                asked.add(path)
                MockResponse().setResponseCode(410).setBody("""{"error":"conversation deleted"}""")
            } else MockResponse().setBody("""{"messages":[],"has_more":false}""")
        }
        try {
            val local = FakeLocal().apply { convs[gone] = rigA }
            val r = ConversationSync.pull(ConversationClient(server.url("/").toString(), "t"), local, rigA)
            assertEquals(1, r.markedDeleted)
            assertEquals(listOf("/api/v1/conversations/$gone"), asked)
        } finally {
            server.shutdown()
        }
    }

    // U1-S3c (P2.5 on #2629, rev. 4): a page that names a conversation twice is not a page;
    // a conversation named again on a later page leaves the walk incomplete. Neither asks for
    // anything missing.
    @Test
    fun repeatedConversationsAskForNothing() {
        val gone = "aaaaaaaa-0000-4000-8000-000000000014"
        val twice = "aaaaaaaa-0000-4000-8000-000000000015"
        fun item() = JSONObject().put("id", twice).put("title", "T").put("source", "rig").put("model", "q").put("last_seq", 0)
        for (samePage in listOf(true, false)) {
            val asked = java.util.Collections.synchronizedList(mutableListOf<String>())
            val server = listRig { path ->
                when {
                    path.startsWith("/api/v1/conversations?") -> {
                        val second = path.contains("cursor=p1")
                        val o = if (samePage) JSONObject().put("conversations", JSONArray().put(item()).put(item())).put("has_more", false).put("next_cursor", "")
                        else if (!second) JSONObject().put("conversations", JSONArray().put(item())).put("has_more", true).put("next_cursor", "p1")
                        else JSONObject().put("conversations", JSONArray().put(item())).put("has_more", false).put("next_cursor", "")
                        MockResponse().setBody(o.toString())
                    }
                    path.startsWith("/api/v1/conversations/$gone") -> {
                        asked.add(path)
                        MockResponse().setResponseCode(410).setBody("""{"error":"conversation deleted"}""")
                    }
                    else -> MockResponse().setBody("""{"messages":[],"has_more":false}""")
                }
            }
            try {
                val local = FakeLocal().apply { convs[gone] = rigA }
                val r = runCatching { ConversationSync.pull(ConversationClient(server.url("/").toString(), "t"), local, rigA) }
                assertTrue("samePage=$samePage asked $asked", asked.isEmpty())
                assertTrue(local.deleted.isEmpty())
                if (samePage) assertTrue("a page naming one twice is refused", r.isFailure)
                // Across pages the walk completes as a pull (the pages are applied); it only
                // does not count as having seen the whole list (rev. 5, review 6410523503).
                else assertTrue("a repeat across pages is not an error: ${r.exceptionOrNull()}", r.isSuccess)
            } finally {
                server.shutdown()
            }
        }
    }
}
