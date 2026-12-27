package dk.ternedal.modelrig.desktop.net

import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.ConversationRecording
import dk.ternedal.modelrig.desktop.ConversationSync
import dk.ternedal.modelrig.desktop.DesktopChatTurn
import dk.ternedal.modelrig.desktop.DesktopTurnAdmission
import java.net.InetSocketAddress
import java.util.Collections
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * U1-S3c-2: a conversation deleted on the rig, on the desktop -- the same rules as Android
 * after #2629. Only the rig's conversation authority's own 410 (exact body, no redirect),
 * confirmed by its read of the conversation, marks it; it is then kept, read-only.
 */
class ConversationRigDeletionTest {
    private val gone = """{"error":"conversation deleted"}"""
    private val keyA = ConversationSync.rigKey("t")!!
    private val a = "aaaaaaaa-0000-4000-8000-000000000001"
    private val b = "aaaaaaaa-0000-4000-8000-000000000002"
    private val c = "aaaaaaaa-0000-4000-8000-000000000003"
    private val userId = "cccccccc-0000-4000-8000-000000000001"

    private class Rig(val answer: (method: String, path: String) -> Triple<Int, String, String?>) : AutoCloseable {
        val seen: MutableList<String> = Collections.synchronizedList(mutableListOf())
        private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/") { ex ->
                ex.requestBody.readAllBytes()
                val path = ex.requestURI.toString()
                seen.add("${ex.requestMethod} $path")
                val (status, out, location) = answer(ex.requestMethod, path)
                location?.let { ex.responseHeaders.add("Location", it) }
                val bytes = out.toByteArray()
                ex.sendResponseHeaders(status, if (bytes.isEmpty()) -1 else bytes.size.toLong())
                if (bytes.isNotEmpty()) ex.responseBody.use { it.write(bytes) } else ex.close()
            }
            start()
        }
        val base get() = "http://127.0.0.1:${server.address.port}"
        override fun close() = server.stop(0)
    }

    private fun ok(status: Int, body: String = "") = Triple(status, body, null as String?)

    private class FakeLocal(val bound: MutableMap<String, String>) : ConversationSync.Local {
        val deleted = mutableSetOf<String>()
        val removed = mutableSetOf<String>()
        var unreadable: Exception? = null
        override fun removedHere(ref: String): Boolean { unreadable?.let { throw it }; return ref in removed }
        override fun rigSeq(ref: String, rigKey: String): Long? =
            if (ref in removed || ref in deleted || (bound[ref] != null && bound[ref] != rigKey)) null else 0L
        override fun applyFromRig(
            conv: ConversationClient.RemoteConversation, rigKey: String,
            messages: List<ConversationClient.RemoteMessage>, lastSeq: Long,
        ) = ConversationSync.Applied(true, false, 0, 0)
        override fun boundRefs(rigKey: String) = bound.filter { it.value == rigKey && it.key !in deleted }.keys.toList()
        override fun markRigDeleted(ref: String, rigKey: String) = bound[ref] == rigKey && deleted.add(ref)
    }

    @Test
    fun onlyTheAuthoritysExactBodyIsADeletion() {
        assertTrue(ConversationClient.isAuthorityGone(410, gone, redirected = false))
        assertTrue(ConversationClient.isAuthorityGone(410, "$gone\n", redirected = false))
        assertFalse(ConversationClient.isAuthorityGone(410, gone, redirected = true))
        assertFalse(ConversationClient.isAuthorityGone(404, gone, redirected = false))
        for (body in listOf(null, "", "{}", """{"error":"gone"}""", """{"error":"conversation deleted","x":1}""",
            """{"error":["conversation deleted"]}""", """["conversation deleted"]""", "conversation deleted",
            """{"error":"conversation deleted"${" ".repeat(300)}}""")) {
            assertFalse(ConversationClient.isAuthorityGone(410, body, redirected = false), "<$body>")
        }
    }

    @Test
    fun confirmGoneIsTheAuthoritysOwnReadOnly() {
        Rig { _, p -> if (p.endsWith(a)) ok(410, gone) else if (p.endsWith(b)) ok(404) else ok(500) }.use { rig ->
            val client = ConversationClient(rig.base, "t")
            assertTrue(client.confirmGone(a))
            assertFalse(client.confirmGone(b))
            assertFalse(client.confirmGone(c))
            assertFalse(client.confirmGone("not-a-uuid"))
        }
        Rig { _, _ -> ok(410, """{"error":"gone"}""") }.use { rig -> assertFalse(ConversationClient(rig.base, "t").confirmGone(a)) }
        // A redirect to the authority's answer is not the authority's answer.
        Rig { _, p -> if (p == "/moved") ok(410, gone) else Triple(302, "", "/moved") }.use { rig ->
            assertFalse(ConversationClient(rig.base, "t").confirmGone(a))
            assertTrue(rig.seen.none { it.endsWith("/moved") }, "the redirect was followed: ${rig.seen}")
        }
        assertFalse(ConversationClient("http://127.0.0.1:1", "t").confirmGone(a))
    }

    @Test
    fun anotherSystems410IsNotADeletion() {
        Rig { _, _ -> ok(410, "proxy says gone") }.use { rig ->
            val client = ConversationClient(rig.base, "t")
            assertFailsWith<OllamaException> { client.ensure(a, "T", "rig", "q") }
            assertFailsWith<OllamaException> { client.append(a, userId, "user", "hej") }
            assertFailsWith<OllamaException> { client.messages(a, 0) }
            val e = assertFailsWith<ConversationTurnRefusedException> { client.existsForTurn(a) }
            assertEquals(ConversationTurnRefusedException.STORE_UNAVAILABLE, e.reason)
        }
        Rig { _, _ -> ok(410, gone) }.use { rig ->
            val client = ConversationClient(rig.base, "t")
            assertTrue(assertFailsWith<ConversationGoneException> { client.ensure(a, "T", "rig", "q") }.fromRig)
            assertFailsWith<ConversationGoneException> { client.append(a, userId, "user", "hej") }
            assertFailsWith<ConversationGoneException> { client.messages(a, 0) }
            assertFailsWith<ConversationGoneException> { client.existsForTurn(a) }
        }
    }

    @Test
    fun aListPageIsReadStrictly() {
        val item = """{"id":"$a","title":"T","source":"rig","model":"q","last_seq":1}"""
        val bad = listOf(
            "[]", "not json", """{"has_more":false}""", """{"conversations":{},"has_more":false}""",
            """{"conversations":[],"has_more":"false"}""", """{"conversations":[]}""",
            """{"conversations":[],"has_more":true}""", """{"conversations":[],"has_more":true,"next_cursor":""}""",
            """{"conversations":[],"has_more":false,"next_cursor":"x"}""", """{"conversations":[],"has_more":false,"next_cursor":1}""",
            """{"conversations":[1],"has_more":false}""", """{"conversations":[{"id":"AAAA"}],"has_more":false}""",
            """{"conversations":[{"id":"$a","last_seq":"1"}],"has_more":false}""",
            """{"conversations":[{"id":"$a","last_seq":1.5}],"has_more":false}""",
            """{"conversations":[{"id":"$a","last_seq":-1}],"has_more":false}""",
            """{"conversations":[{"id":"$a"}],"has_more":false}""",
            """{"conversations":[{"id":"$a","last_seq":1,"title":3}],"has_more":false}""",
            """{"conversations":[{"id":"$a","unavailable":"yes"}],"has_more":false}""",
            """{"conversations":[$item,$item],"has_more":false,"next_cursor":""}""",
            """{"conversations":[$item,{"id":"$a","unavailable":true}],"has_more":false,"next_cursor":""}""",
            // Review P2.1: the rig always sends the cursor as a string; null is no field's value.
            """{"conversations":[$item],"has_more":false}""",
            """{"conversations":[$item],"has_more":false,"next_cursor":null}""",
            """{"conversations":[{"id":"$a","last_seq":1,"unavailable":null}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":"$a","last_seq":1,"title":null}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":"$a","last_seq":1,"source":null}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":"$a","last_seq":1,"model":null}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":"$a","last_seq":null}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":null,"last_seq":1}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[],"has_more":null,"next_cursor":""}""",
            // Rev. 2 (review P2.1a): an unavailable item is read whole too.
            """{"conversations":[{"id":"$a","unavailable":true,"title":null}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":"$a","unavailable":true,"source":123}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":"$a","unavailable":true,"model":[]}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":"$a","unavailable":true,"last_seq":"0"}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":"$a","unavailable":true,"last_seq":-1}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":"$a","unavailable":true,"last_seq":null}],"has_more":false,"next_cursor":""}""",
        )
        for (page in bad) {
            Rig { _, _ -> ok(200, page) }.use { rig ->
                assertFailsWith<OllamaException>(page) { ConversationClient(rig.base, "t").list() }
            }
        }
        Rig { _, _ -> ok(200, """{"conversations":[$item,{"id":"$b","unavailable":true}],"has_more":false,"next_cursor":""}""") }.use { rig ->
            val page = ConversationClient(rig.base, "t").list()
            assertEquals(listOf(a), page.items.map { it.id })
            assertEquals(listOf(a, b), page.listedIds)
            assertEquals(null, page.next)
        }
        // A valid unavailable item, as the rig writes one (all fields), and a bare one, are listed.
        val rigShaped = """{"id":"$b","title":"T","source":"rig","model":"q","created_at":"2026-12-18T10:00:00Z","last_seq":0,"unavailable":true}"""
        Rig { _, _ -> ok(200, """{"conversations":[$rigShaped,{"id":"$c","unavailable":true}],"has_more":false,"next_cursor":""}""") }.use { rig ->
            val page = ConversationClient(rig.base, "t").list()
            assertTrue(page.items.isEmpty())
            assertEquals(listOf(b, c), page.listedIds)
        }
        Rig { _, _ -> ok(200, """{"conversations":[],"has_more":true,"next_cursor":"p1"}""") }.use { rig ->
            assertEquals("p1", ConversationClient(rig.base, "t").list().next)
        }
    }

    private fun listRig(pages: List<String>, gets: (String) -> Triple<Int, String, String?>): Rig = Rig { m, p ->
        when {
            p.startsWith("/api/v1/conversations?") -> {
                val i = Regex("cursor=p(\\d+)").find(p)?.groupValues?.get(1)?.toInt() ?: 0
                ok(200, pages[i])
            }
            m == "GET" && p.contains("/messages") -> ok(200, """{"messages":[],"has_more":false}""")
            else -> gets(p)
        }
    }

    private fun page(ids: List<String>, next: Int?, unavailable: List<String> = emptyList()): String {
        val items = ids.map { """{"id":"$it","title":"T","source":"rig","model":"q","last_seq":0}""" } +
            unavailable.map { """{"id":"$it","unavailable":true}""" }
        return """{"conversations":[${items.joinToString(",")}],"has_more":${next != null},"next_cursor":"${next?.let { "p$it" } ?: ""}"}"""
    }

    @Test
    fun aWalkToTheEndMarksOnlyWhatTheAuthorityConfirms() {
        // a: listed. b: not listed, the rig answers 410. c: not listed, the rig answers 404.
        listRig(listOf(page(listOf(a), 1), page(emptyList(), null))) { p ->
            if (p.endsWith(b)) ok(410, gone) else ok(404)
        }.use { rig ->
            val local = FakeLocal(mutableMapOf(a to keyA, b to keyA, c to keyA))
            val r = ConversationSync.pull(ConversationClient(rig.base, "t"), local, keyA)
            assertEquals(1, r.markedDeleted)
            assertEquals(setOf(b), local.deleted)
            assertFalse(rig.seen.any { it == "GET /api/v1/conversations/$a" }, "a listed one is not asked: ${rig.seen}")
        }
    }

    /** Anders 24/12: what was removed on the computer is deleted on the rig, also one tried in vain before. */
    @Test
    fun aConversationRemovedHereIsDeletedOnTheRig() {
        val held = Collections.synchronizedSet(linkedSetOf(a, b))
        var up = false
        Rig { m, p ->
            val id = p.substringAfterLast('/')
            when {
                m == "DELETE" && !up -> ok(503)
                m == "DELETE" -> { held.remove(id); ok(200, """{"deleted":true,"purged":true,"already_deleted":false}""") }
                p.startsWith("/api/v1/conversations?") -> ok(200, held.joinToString(",", """{"conversations":[""", """],"has_more":false,"next_cursor":""}""") {
                    """{"id":"$it","title":"T","source":"rig","model":"q","last_seq":0}""" })
                else -> ok(404)
            }
        }.use { rig ->
            val local = FakeLocal(mutableMapOf(b to keyA)).apply { removed.add(a) }
            fun pull(key: String = keyA) = ConversationSync.pull(ConversationClient(rig.base, "t"), local, key).deletedOnRig
            fun asked() = rig.seen.filter { it.startsWith("DELETE") }
            assertEquals(0, pull())
            up = true
            assertEquals(1, pull("paired-again"), "the same rig under a new pairing still gets it")
            assertEquals(setOf(b), held.toSet(), "and only that one")
            assertEquals(0, pull())
            assertEquals(List(2) { "DELETE /api/v1/conversations/$a" }, asked(), "settled: not asked again")
        }
    }

    /** A conversation the rig cannot give does not keep the removed ones there. */
    @Test
    fun aFailedPullStillDeletesWhatWasRemoved() {
        fun item(id: String) = """{"id":"$id","title":"T","source":"rig","model":"q","last_seq":1}"""
        Rig { m, p ->
            when {
                m == "DELETE" -> ok(200, """{"deleted":true}""")
                p.contains("/messages") -> ok(503, """{"error":"conversation log unavailable"}""")
                p.contains("cursor=p2") -> ok(200, """{"conversations":[${item(a)}],"has_more":false,"next_cursor":""}""")
                p.startsWith("/api/v1/conversations?") -> ok(200, """{"conversations":[${item(b)}],"has_more":true,"next_cursor":"p2"}""")
                else -> ok(404)
            }
        }.use { rig ->
            val local = FakeLocal(mutableMapOf(b to keyA)).apply { removed.add(a) }
            assertFailsWith<OllamaException> { ConversationSync.pull(ConversationClient(rig.base, "t"), local, keyA) }
            assertEquals(listOf("DELETE /api/v1/conversations/$a"), rig.seen.filter { it.startsWith("DELETE") }, "on a page the pull never came to")
            // P2.1 on 80906718: the database fails too, on the way out. The first failure is the one given.
            val second = IllegalStateException("database is locked")
            local.unreadable = second
            val first = assertFailsWith<OllamaException> { ConversationSync.pull(ConversationClient(rig.base, "t"), local, keyA) }
            assertEquals(listOf<Throwable>(second), first.suppressed.toList())
        }
    }

    /** The rig deletes it, but its answer is lost: not confirmed, and the next sync has nothing left to do. */
    @Test
    fun aLostAnswerIsNotAConfirmation() {
        val held = Collections.synchronizedSet(linkedSetOf(a))
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/") { ex ->
            if (ex.requestMethod == "DELETE") {
                held.remove(ex.requestURI.toString().substringAfterLast('/'))
                ex.close() // no answer
            } else {
                val out = held.joinToString(",", """{"conversations":[""", """],"has_more":false,"next_cursor":""}""") {
                    """{"id":"$it","title":"T","source":"rig","model":"q","last_seq":1}""" }.toByteArray()
                ex.sendResponseHeaders(200, out.size.toLong())
                ex.responseBody.use { it.write(out) }
            }
        }
        server.start()
        try {
            val client = ConversationClient("http://127.0.0.1:${server.address.port}", "t")
            assertFalse(ConversationSync.deletedNow(client, ConversationSync.Removed(a, keyA), keyA))
            assertTrue(held.isEmpty(), "control: the rig did delete it")
            assertEquals(ConversationSync.Result(0, 0), ConversationSync.pull(client, FakeLocal(mutableMapOf()).apply { removed.add(a) }, keyA))
        } finally {
            server.stop(0)
        }
    }

    /** "I never had it" settles it only from the rig that is known to have it. */
    @Test
    fun onlyTheConversationsOwnRigCanSayItIsNotThere() {
        val removed = ConversationSync.Removed(a, keyA)
        fun now(status: Int, body: String, key: String?) =
            Rig { _, _ -> ok(status, body) }.use { ConversationSync.deletedNow(ConversationClient(it.base, "t"), removed, key) }
        val unknown = """{"error":"unknown conversation"}"""
        assertTrue(now(404, unknown, keyA))
        assertFalse(now(404, unknown, "rig-b"))
        assertFalse(now(404, unknown, null))
        assertTrue(now(200, """{"deleted":true}""", "paired-again"))
        assertFalse(now(503, "{}", keyA))
        assertFalse(ConversationSync.deletedNow(null, removed, keyA))
    }

    @Test
    fun deletingBelievesOnlyTheAuthority() {
        val d = ConversationClient.Deletion.DELETED
        val n = ConversationClient.Deletion.NOT_THERE
        val f = ConversationClient.Deletion.FAILED
        for ((status, body, want) in listOf(
            Triple(200, """{"deleted":true,"purged":false,"already_deleted":true}""", d),
            Triple(404, """{"error":"unknown conversation"}""", n),
            Triple(404, "404 page not found", f), Triple(404, """{"error":"not found"}""", f),
            Triple(200, "", f), Triple(200, "[]", f), Triple(200, "{}", f), Triple(200, """{"deleted":"true"}""", f), Triple(200, """{"deleted":false}""", f),
            Triple(401, "{}", f), Triple(403, "{}", f), Triple(503, """{"deleted":true}""", f), Triple(410, gone, f),
        )) {
            Rig { _, _ -> ok(status, body) }.use { rig ->
                assertEquals(want, ConversationClient(rig.base, "t").delete(a), "$status $body")
                assertEquals(listOf("DELETE /api/v1/conversations/$a"), rig.seen.toList())
                assertEquals(f, ConversationClient(rig.base, "t").delete("../devices/x"))
                assertEquals(1, rig.seen.size)
            }
        }
        assertEquals(f, ConversationClient("http://127.0.0.1:1", "t").delete(a))
    }

    /** Anders 24/12: opening the panel removes what the rig said is deleted, after the sync, never during a turn. */
    @Test
    fun openingThePanelRemovesWhatTheRigDeleted() {
        val ui = java.io.File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText()
        assertEquals(1, Regex("""removeDeletedOnRig""").findAll(ui).count())
        val panel = ui.substring(ui.indexOf("private fun ConversationsPanel("))
        val steps = listOf("val pulled = if (client == null || key == null) null else", "ConversationSync.pull(client, db.syncLocal(), key)",
            "RemovalOnOpening.run(mayChange, db::removeDeletedOnRig)", "removal.ids.forEach(onDeleted)",
            "listState = loadConversationList", "removedNotice = removal.notice", "removal.error?.let { panelError = it }", "val convos = listState.conversations")
        var at = 0
        for (step in steps) { val i = panel.indexOf(step, at); assertTrue(i >= at, step); at = i }
        assertTrue("val mayChange by rememberUpdatedState(presentation.contextMutationEnabled)" in panel)
    }

    /** The panel: only the dialog's answer deletes, then the rig is asked, and a failure is said. */
    @Test
    fun theDialogsAnswerAlsoAsksTheRig() {
        val ui = java.io.File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText()
        assertEquals(1, Regex("""db\.deleteConversation\(""").findAll(ui).count())
        val panel = ui.substring(ui.indexOf("private fun ConversationsPanel("))
        val answer = panel.substring(panel.indexOf("confirmButton = {"))
        val steps = listOf("deletingId = null", "val onRig = db.deleteConversation(c.id)", "if (onRig != null) rigScope.launch {",
            "ConversationSync.deletedNow(syncClient, onRig, syncRigKey)", "if (!gone) {", "panelError = DeleteConversationText.RIG_LATER", "}.onFailure {")
        assertEquals(steps.map { answer.indexOf(it) }.sorted(), steps.map { answer.indexOf(it) })
        assertTrue(steps.all { it in answer })
        val said = dk.ternedal.modelrig.desktop.DeleteConversationText
        for (words in listOf("fra computeren.", "Har riggen den også", "når riggen kan nås", "når de hører det fra riggen", "ældre app", "parret på ny", "kan ikke fortrydes")) {
            assertTrue(words in said.body("Ferie", false), words)
        }
        assertTrue("allerede slettet på riggen" in said.body("Ferie", true) && "fra riggen" !in said.body("Ferie", true))
        assertTrue("ikke bekræftet" in said.RIG_LATER && "ikke slettet" !in said.RIG_LATER, "a lost answer is not a refusal")
    }

    @Test
    fun anUnfinishedOrInconsistentWalkAsksForNothing() {
        val local = { FakeLocal(mutableMapOf(b to keyA)) }
        fun probes(rig: Rig) = rig.seen.count { it == "GET /api/v1/conversations/$b" }
        // A conversation the rig lists as unavailable is still there.
        listRig(listOf(page(emptyList(), null, unavailable = listOf(b)))) { ok(410, gone) }.use { rig ->
            val l = local()
            ConversationSync.pull(ConversationClient(rig.base, "t"), l, keyA)
            assertEquals(0, probes(rig)); assertTrue(l.deleted.isEmpty())
        }
        // A repeated cursor: not walked to the end.
        listRig(listOf(page(emptyList(), 1), page(emptyList(), 1))) { ok(410, gone) }.use { rig ->
            val l = local()
            ConversationSync.pull(ConversationClient(rig.base, "t"), l, keyA)
            assertEquals(0, probes(rig)); assertTrue(l.deleted.isEmpty())
        }
        // The guard ends the walk first.
        listRig(listOf(page(emptyList(), 1), page(emptyList(), 2), page(emptyList(), null))) { ok(410, gone) }.use { rig ->
            val l = local()
            ConversationSync.pull(ConversationClient(rig.base, "t"), l, keyA, maxListPages = 2)
            assertEquals(0, probes(rig)); assertTrue(l.deleted.isEmpty())
        }
        // A conversation named again on a later page: the pull succeeds, nothing is asked.
        listRig(listOf(page(listOf(a), 1), page(listOf(a), null))) { ok(410, gone) }.use { rig ->
            val l = local()
            val r = runCatching { ConversationSync.pull(ConversationClient(rig.base, "t"), l, keyA) }
            assertTrue(r.isSuccess, "${r.exceptionOrNull()}")
            assertEquals(0, probes(rig)); assertTrue(l.deleted.isEmpty())
        }
        // A list page the client refuses ends the pull before anything is asked.
        listRig(listOf("""{"conversations":[],"has_more":false,"next_cursor":"x"}""")) { ok(410, gone) }.use { rig ->
            val l = local()
            assertTrue(runCatching { ConversationSync.pull(ConversationClient(rig.base, "t"), l, keyA) }.isFailure)
            assertEquals(0, probes(rig)); assertTrue(l.deleted.isEmpty())
        }
        // Another rig's conversation is never asked for.
        listRig(listOf(page(emptyList(), null))) { ok(410, gone) }.use { rig ->
            val l = FakeLocal(mutableMapOf(b to "rig-b"))
            ConversationSync.pull(ConversationClient(rig.base, "t"), l, keyA)
            assertEquals(0, probes(rig)); assertTrue(l.deleted.isEmpty())
        }
    }

    // Review P2.1: a last page the client refuses -- no cursor, a null cursor, a null field --
    // is no walk to the end: nothing missing is asked for, nothing is marked.
    @Test
    fun anInvalidLastPageAsksForNothing() {
        for (last in listOf(
            """{"conversations":[],"has_more":false}""",
            """{"conversations":[],"has_more":false,"next_cursor":null}""",
            """{"conversations":[{"id":"$a","last_seq":0,"unavailable":null}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":"$a","last_seq":0,"title":null}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":"$a","unavailable":true,"title":null,"source":123}],"has_more":false,"next_cursor":""}""",
        )) {
            listRig(listOf(page(listOf(c), 1), last)) { ok(410, gone) }.use { rig ->
                val l = FakeLocal(mutableMapOf(b to keyA))
                assertTrue(runCatching { ConversationSync.pull(ConversationClient(rig.base, "t"), l, keyA) }.isFailure, last)
                assertEquals(0, rig.seen.count { it == "GET /api/v1/conversations/$b" }, last)
                assertTrue(l.deleted.isEmpty(), last)
            }
        }
        // The same walk with the rig's real last page does ask, and marks.
        listRig(listOf(page(listOf(c), 1), page(emptyList(), null))) { ok(410, gone) }.use { rig ->
            val l = FakeLocal(mutableMapOf(b to keyA))
            ConversationSync.pull(ConversationClient(rig.base, "t"), l, keyA)
            assertEquals(setOf(b), l.deleted)
        }
    }

    @Test
    fun aConversationDeletedBetweenListAndReadIsMarkedOnlyWhenConfirmed() {
        for ((confirm, expected) in listOf(ok(410, gone) to setOf(a), ok(404) to emptySet())) {
            Rig { _, p ->
                when {
                    p.startsWith("/api/v1/conversations?") -> ok(200, """{"conversations":[{"id":"$a","last_seq":3}],"has_more":false,"next_cursor":""}""")
                    p.contains("/messages") -> ok(410, gone)
                    else -> confirm
                }
            }.use { rig ->
                val local = FakeLocal(mutableMapOf(a to keyA))
                ConversationSync.pull(ConversationClient(rig.base, "t"), local, keyA)
                assertEquals(expected, local.deleted)
            }
        }
    }

    @Test
    fun aConversationMarkedDeletedSendsNothingAnywhere() {
        Rig { _, _ -> ok(200, "") }.use { rig ->
            Rig { _, _ -> ok(200, "") }.use { cloud ->
                for (preferLocal in listOf(true, false)) {
                    val config = dk.ternedal.modelrig.desktop.KalivChatTurnConfig(
                        localUrl = rig.base, localPath = DesktopChatTurn.RIG_CHAT_PATH, localModel = "q", deviceToken = "t",
                        cloudKey = "k", cloudModel = "c", localSystem = "", cloudSystem = "",
                        preferLocal = preferLocal, autoCloudFallback = true, toolsMode = false, ragMode = false, ragSourceFilter = null,
                    )
                    val e = assertFailsWith<ConversationGoneException> {
                        DesktopChatTurn.run(
                            config, a, userId, "hej", listOf(ChatMessage("user", "hej")),
                            binding = { ConversationRecording.Binding.DeletedOnRig }, bind = { true },
                            cloudBaseUrl = cloud.base,
                        ) { _, _ -> }
                    }
                    assertFalse(e.fromRig, "refused here, not by the rig")
                }
                assertTrue(rig.seen.isEmpty(), "${rig.seen}")
                assertTrue(cloud.seen.isEmpty(), "${cloud.seen}")
            }
        }
    }

    @Test
    fun aCloudTurnIsNotWrittenToAConversationMarkedMeanwhile() {
        Rig { m, _ -> if (m == "GET") ok(200, """{"conversations":[],"has_more":false,"next_cursor":""}""") else ok(201) }.use { rig ->
            for (failAt in 1..5) {
                var n = 0
                val before = rig.seen.size
                val wrote = ConversationRecording.recordCloudTurn(
                    ConversationClient(rig.base, "t"), true, a, userId, "hej", "svar", "hej", "c",
                    stillWritable = { ++n < failAt },
                )
                assertFalse(wrote, "failAt=$failAt")
                val writes = rig.seen.drop(before).count { !it.startsWith("GET") }
                assertEquals(maxOf(0, failAt - 3), writes, "failAt=$failAt ${rig.seen.drop(before)}")
            }
        }
    }

    @Test
    fun aCloudTurnMarksOnlyAConfirmedDeletion() {
        for ((append, confirm, expected) in listOf(
            Triple(ok(410, gone), ok(410, gone), true),
            Triple(ok(410, gone), ok(404), false),
            Triple(ok(410, "other"), ok(410, gone), false),
        )) {
            Rig { m, p ->
                when {
                    m == "GET" && p.startsWith("/api/v1/conversations?") -> ok(200, """{"conversations":[],"has_more":false,"next_cursor":""}""")
                    m == "GET" -> confirm
                    m == "PUT" -> ok(201)
                    else -> append
                }
            }.use { rig ->
                var marked = false
                ConversationRecording.recordCloudTurn(
                    ConversationClient(rig.base, "t"), true, a, userId, "hej", "svar", "hej", "c",
                    onGone = { marked = true },
                )
                assertEquals(expected, marked)
            }
        }
    }

    @Test
    fun aTurnIsAdmittedOnlyWithItsMessageStored() {
        assertEquals(DesktopTurnAdmission.Result.Admitted(7), DesktopTurnAdmission.admit(7, { false }, { error("x") }) { true })
        var stores = 0
        assertEquals(DesktopTurnAdmission.Result.DeletedOnRig, DesktopTurnAdmission.admit(7, { true }, { error("x") }) { stores++; true })
        assertEquals(0, stores, "a marked conversation is not written to")
        assertEquals(DesktopTurnAdmission.Result.NotStored, DesktopTurnAdmission.admit(7, { false }, { error("x") }) { false })
        assertEquals(DesktopTurnAdmission.Result.NotStored, DesktopTurnAdmission.admit(7, { false }, { error("x") }) { throw java.sql.SQLException("disk") })
        assertEquals(DesktopTurnAdmission.Result.NotStored, DesktopTurnAdmission.admit(null, { false }, { throw java.sql.SQLException("x") }) { true })
        assertEquals(DesktopTurnAdmission.Result.NotStored, DesktopTurnAdmission.admit(7, { throw java.sql.SQLException("x") }, { 1 }) { true })
        // Marked while storing: the store refused because of the mark.
        var marked = false
        assertEquals(DesktopTurnAdmission.Result.DeletedOnRig, DesktopTurnAdmission.admit(7, { marked }, { 1 }) { marked = true; false })
        assertTrue(runCatching {
            DesktopTurnAdmission.admit(7, { false }, { 1 }) { throw kotlin.coroutines.cancellation.CancellationException("stop") }
        }.exceptionOrNull() is kotlin.coroutines.cancellation.CancellationException)
        assertEquals("hej", DesktopTurnAdmission.restore("", "hej"))
        assertEquals("hej\nmere", DesktopTurnAdmission.restore("mere", "hej"))
    }

    // Rev. 3 (review P2.2): a RAG turn whose conversation was marked after admission sends
    // nothing; one still writable is sent as before.
    @Test
    fun aRagTurnMarkedAfterAdmissionSendsNothing() {
        Rig { _, _ -> ok(200, "") }.use { rig ->
            val e = assertFailsWith<ConversationGoneException> {
                dk.ternedal.modelrig.desktop.DesktopRagTurn.run(
                    RagClient(rig.base, "t"), "hej", "q", null, stillWritable = { false },
                    onSources = {}, onPhase = {},
                ) {}
            }
            assertFalse(e.fromRig)
            assertTrue(rig.seen.isEmpty(), "${rig.seen}")
        }
        Rig { _, _ -> ok(200, "") }.use { rig ->
            runCatching {
                dk.ternedal.modelrig.desktop.DesktopRagTurn.run(
                    RagClient(rig.base, "t"), "hej", "q", null, stillWritable = { true },
                    onSources = {}, onPhase = {},
                ) {}
            }
            assertTrue(rig.seen.isNotEmpty(), "a writable conversation's RAG turn is sent")
        }
    }

    /**
     * The chat screen's wiring (a source check; the desktop has no Compose UI tests): both
     * turn paths are admitted through DesktopTurnAdmission, a 410 marks only after confirmGone,
     * the cloud record re-checks the mark, a card of a marked conversation is not decided,
     * and the composer is read-only.
     */
    @Test
    fun theChatScreenIsWiredThroughTheseRules() {
        val ui = java.io.File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText()
        val send = ui.substring(ui.indexOf("fun send(retry: DesktopRetry.Target? = null) {"), ui.indexOf("val chatRouteStatus"))
        assertTrue(send.contains("if (text.isEmpty() || busy || pendingCard != null || rigDeleted) return"))
        assertEquals(2, Regex("""DesktopTurnAdmission\.admit\(""").findAll(send).count(), "tools and chat paths")
        assertEquals(2, Regex("""if \(admission !is DesktopTurnAdmission\.Result\.Admitted\) \{\s*refuse\(""").findAll(send).count())
        assertTrue(Regex("""db\.addMessage\(id, "user", text""").findAll(send).count() == 2, "the user message is stored only through admission")
        assertTrue(send.contains("confirm = { ref -> rigConversations.confirmGone(ref) },"))
        assertTrue(send.contains("val marked = !err.fromRig || withContext(Dispatchers.IO) {"))
        assertTrue(send.contains("stillWritable = { !db.isRigDeleted(cid) }"))
        // Rev. 3: the RAG request goes only through DesktopRagTurn, which reads the mark first.
        assertTrue(send.contains("DesktopRagTurn.run("))
        assertTrue(send.contains("stillWritable = { writableOrUnreadable { db.isRigDeleted(cid) } }"))
        assertFalse(send.contains(".chatStream(text, turnConfig.localModel, srcFilter"), "no direct RAG request")
        val decide = ui.substring(ui.indexOf("fun decide(approve: Boolean)"))
        assertTrue(decide.indexOf("db.isRigDeleted(convId)") in 0 until decide.indexOf("busy = true"))
        assertTrue(ui.contains("enabled = chatConfirmationPresentation.newTurnEnabled && !rigDeleted"))
        assertTrue(ui.contains("input.isNotBlank() && !rigDeleted"))
    }
}
