package dk.ternedal.modelrig.desktop.data

import dk.ternedal.modelrig.desktop.ConversationRecording.Binding
import dk.ternedal.modelrig.desktop.DesktopTurnAdmission
import dk.ternedal.modelrig.desktop.net.ConversationClient.RemoteConversation
import dk.ternedal.modelrig.desktop.net.ConversationClient.RemoteMessage
import dk.ternedal.modelrig.desktop.net.DesktopMediaJobRef
import dk.ternedal.modelrig.desktop.net.DesktopMediaKind
import java.nio.file.Files
import java.nio.file.Path
import java.sql.DriverManager
import kotlin.io.path.deleteIfExists
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * U1-S3c-2: a conversation deleted on the rig in the desktop's database (real SQLite): kept
 * with every message, and read-only -- no write reaches it, by a turn, a sync or a restore.
 */
class DesktopRigDeletionDbTest {
    private val ref = "aaaaaaaa-0000-4000-8000-000000000001"
    private val rigA = "rig-a"
    private val u = "cccccccc-0000-4000-8000-000000000001"
    private var path: Path? = null

    private fun sql(block: (java.sql.Connection) -> Unit) = DriverManager.getConnection("jdbc:sqlite:$path").use(block)

    private fun bound(db: DesktopChatDb): Long {
        val id = db.newConversation("rig", "qwen", "Ferie")
        sql { c -> c.prepareStatement("UPDATE conversation SET ref=? WHERE id=?").use { ps -> ps.setString(1, ref); ps.setLong(2, id); ps.executeUpdate() } }
        assertTrue(db.bindRig(id, rigA))
        assertTrue(db.addMessage(id, "user", "Hvor?", clientId = u))
        return id
    }

    @Test
    fun aMarkedConversationIsKeptAndReadOnly() = withDatabase { db ->
        val id = bound(db)
        val local = db.syncLocal()
        assertEquals(listOf(ref), local.boundRefs(rigA))
        assertFalse(local.markRigDeleted(ref, "rig-b"), "another rig's word does not mark it")
        assertTrue(local.markRigDeleted(ref, rigA))
        assertFalse(local.markRigDeleted(ref, rigA), "marked once")
        // Kept, with its messages, and shown as deleted on the rig.
        assertEquals(listOf("Hvor?"), db.loadMessages(id).map { it.content })
        assertNotNull(db.listConversations().single { it.id == id }.rigDeletedAt)
        assertNotNull(db.conversationMeta(id)?.rigDeletedAt)
        assertTrue(db.isRigDeleted(id))
        assertEquals(Binding.DeletedOnRig, db.bindingOf(id))
        // Read-only: nothing writes to it.
        assertFalse(db.addMessage(id, "user", "mere"))
        assertFalse(db.addMessage(id, "user", "Hvor?", clientId = u), "not even a message it already has")
        assertFalse(db.bindRig(id, rigA))
        db.updateConversationRoute(id, "cloud", "other")
        assertEquals("rig", db.conversationMeta(id)?.source)
        assertTrue(db.addMissingMediaJobs(id, listOf(
            dk.ternedal.modelrig.desktop.net.DesktopRecentMediaJob(DesktopMediaJobRef("0123456789abcdef0123456789abcdef", DesktopMediaKind.IMAGE), ref),
        )).isEmpty())
        assertEquals(listOf("Hvor?"), db.loadMessages(id).map { it.content })
        // The sync takes nothing more for it, and does not ask for it again.
        assertNull(local.rigSeq(ref, rigA))
        val applied = local.applyFromRig(RemoteConversation(ref, "Ferie", "rig", "qwen", 2), rigA,
            listOf(RemoteMessage(2, "assistant", "Bornholm", "phone", "cccccccc-0000-4000-8000-000000000002")), 2)
        assertFalse(applied.accepted)
        assertTrue(local.boundRefs(rigA).isEmpty())
        // Admission refuses it before writing.
        assertEquals(DesktopTurnAdmission.Result.DeletedOnRig,
            DesktopTurnAdmission.admit(id, { db.isRigDeleted(it) }, { error("x") }) { c -> db.addMessage(c, "user", "hej") })
    }

    /** Anders 24/12: what the rig said is deleted goes here too; everything else stays. */
    @Test
    fun whatTheRigDeletedIsRemovedHereToo() = withDatabase { db ->
        val id = bound(db)
        val other = db.newConversation("rig", "qwen", "Bliver")
        val local = db.syncLocal()
        assertEquals(emptyList(), db.removeDeletedOnRig(), "nothing is marked")
        assertTrue(local.markRigDeleted(ref, rigA))
        assertEquals(listOf(id), db.removeDeletedOnRig())
        assertEquals(listOf(other), db.listConversations().map { it.id })
        assertTrue(db.loadMessages(id).isEmpty(), "no message is left")
        assertTrue(local.removedHere(ref), "and it stays gone")
        assertFalse(local.applyFromRig(RemoteConversation(ref, "Ferie", "rig", "qwen", 1), rigA,
            listOf(RemoteMessage(1, "user", "Hej", "phone", "cccccccc-0000-4000-8000-000000000001")), 1).accepted)
        assertEquals(emptyList(), db.removeDeletedOnRig(), "once")
    }

    /** P2.2 on 37b1f05d: a removal that fails is said, removes nothing, and is done by the next opening. */
    @Test
    fun aRemovalThatFailsIsSaidAndTriedAgain() = withDatabase { db ->
        val id = bound(db)
        fun open(mayChange: Boolean = true, recorded: MutableList<Throwable> = mutableListOf()) =
            dk.ternedal.modelrig.desktop.RemovalOnOpening.run(mayChange, db::removeDeletedOnRig) { recorded.add(it) }.let { Triple(it.ids, it.notice, it.error) } to recorded.size
        val nothing = Triple(emptyList<Long>(), null as String?, null as String?)
        val said = dk.ternedal.modelrig.desktop.DeleteConversationText
        assertEquals(nothing to 0, open(), "not confirmed by the rig: it stays")
        assertFalse(db.markRigDeleted(id, "paired-again"), "nor is a rig believed about another pairing's")
        assertEquals(nothing to 0, open())
        assertTrue(db.markRigDeleted(id, rigA))
        assertEquals(nothing to 0, open(mayChange = false), "a turn is running")
        assertTrue(db.isRigDeleted(id))
        fun sql(text: String) = java.sql.DriverManager.getConnection("jdbc:sqlite:$path").use { c -> c.createStatement().use { it.execute(text) } }
        sql("CREATE TRIGGER full BEFORE INSERT ON removed_conversation BEGIN SELECT RAISE(ABORT, 'full'); END")
        assertEquals(Triple(emptyList<Long>(), null, said.NOT_REMOVED) to 1, open(), "an error, and no notice of success")
        assertTrue(db.isRigDeleted(id) && db.loadMessages(id).isNotEmpty(), "all of it is still here")
        sql("DROP TRIGGER full")
        assertEquals(Triple(listOf(id), said.removed(1), null) to 0, open())
        assertTrue(db.listConversations().isEmpty())
    }

    /**
     * Rev. 2 (review): the mark takes the same lock as every write. While a sync holds it in
     * its open transaction, neither mark can slip in; each lands once the sync is done.
     */
    @Test
    fun aMarkWaitsForTheLockEveryWriteHolds() = withDatabase { db ->
        val id = bound(db)
        val local = db.syncLocal()
        val inside = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        db.syncWriteHook = { inside.countDown(); release.await(5, java.util.concurrent.TimeUnit.SECONDS) }
        val sync = Thread {
            local.applyFromRig(RemoteConversation(ref, "Ferie", "rig", "qwen", 2), rigA,
                listOf(RemoteMessage(2, "assistant", "Bornholm", "phone", "cccccccc-0000-4000-8000-000000000002")), 2)
        }.apply { start() }
        assertTrue(inside.await(5, java.util.concurrent.TimeUnit.SECONDS))
        // Both marks are under way (started) before the wait begins (review: a start barrier).
        val started = java.util.concurrent.CountDownLatch(2)
        val byId = java.util.concurrent.CompletableFuture.supplyAsync { started.countDown(); db.markRigDeleted(id, rigA) }
        val byRef = java.util.concurrent.CompletableFuture.supplyAsync { started.countDown(); local.markRigDeleted(ref, rigA) }
        assertTrue(started.await(5, java.util.concurrent.TimeUnit.SECONDS))
        Thread.sleep(300)
        assertFalse(byId.isDone, "markRigDeleted(id) ran inside the sync's transaction")
        assertFalse(byRef.isDone, "markRigDeleted(ref) ran inside the sync's transaction")
        db.syncWriteHook = null
        release.countDown()
        sync.join(5000)
        assertEquals(1, listOf(byId.get(5, java.util.concurrent.TimeUnit.SECONDS), byRef.get(5, java.util.concurrent.TimeUnit.SECONDS)).count { it })
        // The sync's page landed before the mark, and nothing after it.
        assertEquals(listOf("Hvor?", "Bornholm"), db.loadMessages(id).map { it.content })
        assertFalse(db.addMessage(id, "user", "mere"))
    }

    /**
     * Rev. 3 (review P2.2), deterministic: the turn is admitted (its message stored), then a
     * sync marks the conversation, then the RAG turn runs with the screen's own check -- and
     * the rig gets no request.
     */
    @Test
    fun aRagTurnMarkedAfterAdmissionReachesNoRig() = withDatabase { db ->
        val id = bound(db)
        val admitted = DesktopTurnAdmission.admit(id, { db.isRigDeleted(it) }, { error("x") }) { c -> db.addMessage(c, "user", "hej") }
        assertEquals(DesktopTurnAdmission.Result.Admitted(id), admitted)
        assertTrue(db.syncLocal().markRigDeleted(ref, rigA))
        val hits = java.util.concurrent.atomic.AtomicInteger()
        val server = com.sun.net.httpserver.HttpServer.create(java.net.InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/") { ex -> hits.incrementAndGet(); ex.sendResponseHeaders(200, -1); ex.close() }
            start()
        }
        try {
            val e = runCatching {
                dk.ternedal.modelrig.desktop.DesktopRagTurn.run(
                    dk.ternedal.modelrig.desktop.net.RagClient("http://127.0.0.1:${server.address.port}", "t"),
                    "hej", "q", null,
                    stillWritable = { runCatching { !db.isRigDeleted(id) }.getOrDefault(false) },
                    onSources = {}, onPhase = {},
                ) {}
            }.exceptionOrNull()
            assertTrue(e is dk.ternedal.modelrig.desktop.net.ConversationGoneException && !e.fromRig, "$e")
            assertEquals(0, hits.get())
        } finally {
            server.stop(0)
        }
    }

    /**
     * Review recommendation (non-blocking, rev. 3): a real database failure while reading the
     * mark refuses the RAG turn -- the screen's own check fails closed -- and the rig gets no
     * request.
     */
    @Test
    fun aDatabaseFailureReadingTheMarkRefusesTheRagTurn() = withDatabase { db ->
        val id = bound(db)
        sql { it.createStatement().use { st -> st.execute("ALTER TABLE conversation RENAME TO conversation_gone") } }
        assertTrue(runCatching { db.isRigDeleted(id) }.isFailure, "the read itself fails")
        val hits = java.util.concurrent.atomic.AtomicInteger()
        val server = com.sun.net.httpserver.HttpServer.create(java.net.InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/") { ex -> hits.incrementAndGet(); ex.sendResponseHeaders(200, -1); ex.close() }
            start()
        }
        try {
            val e = runCatching {
                dk.ternedal.modelrig.desktop.DesktopRagTurn.run(
                    dk.ternedal.modelrig.desktop.net.RagClient("http://127.0.0.1:${server.address.port}", "t"),
                    "hej", "q", null,
                    stillWritable = { runCatching { !db.isRigDeleted(id) }.getOrDefault(false) },
                    onSources = {}, onPhase = {},
                ) {}
            }.exceptionOrNull()
            assertTrue(e is dk.ternedal.modelrig.desktop.net.ConversationGoneException && !e.fromRig, "$e")
            assertEquals(0, hits.get())
        } finally {
            server.stop(0)
        }
    }

    @Test
    fun aTurnMarkMatchesItsRigOnly() = withDatabase { db ->
        val id = bound(db)
        assertFalse(db.markRigDeleted(id, "rig-b"))
        assertFalse(db.isRigDeleted(id))
        assertTrue(db.markRigDeleted(id, rigA))
        assertFalse(db.markRigDeleted(id, rigA))
        val unbound = db.newConversation("rig", "q", "lokal")
        assertFalse(db.markRigDeleted(unbound, rigA), "an unbound conversation is no rig's")
        assertTrue(db.addMessage(unbound, "user", "stadig skrivbar"))
    }

    @Test
    fun aFailedInsertIsNotAdmittedAndAStoredRowStaysTaken() = withDatabase { db ->
        val id = db.newConversation("rig", "q", "T")
        sql { it.createStatement().use { st -> st.execute("CREATE TRIGGER refuse_insert BEFORE INSERT ON message BEGIN SELECT RAISE(IGNORE); END") } }
        assertFalse(db.addMessage(id, "user", "hej"), "an insert that stored nothing is not taken")
        assertEquals(DesktopTurnAdmission.Result.NotStored,
            DesktopTurnAdmission.admit(id, { db.isRigDeleted(it) }, { error("x") }) { c -> db.addMessage(c, "user", "hej") })
        sql { it.createStatement().use { st ->
            st.execute("DROP TRIGGER refuse_insert")
            st.execute("CREATE TRIGGER refuse_abort BEFORE INSERT ON message BEGIN SELECT RAISE(ABORT, 'refused'); END")
        } }
        assertEquals(DesktopTurnAdmission.Result.NotStored,
            DesktopTurnAdmission.admit(id, { db.isRigDeleted(it) }, { error("x") }) { c -> db.addMessage(c, "user", "hej") })
        sql { it.createStatement().use { st ->
            st.execute("DROP TRIGGER refuse_abort")
            st.execute("CREATE TRIGGER refuse_touch BEFORE UPDATE ON conversation BEGIN SELECT RAISE(ABORT, 'refused'); END")
        } }
        assertTrue(db.addMessage(id, "user", "hej"), "the row is stored; moving the conversation up is secondary")
        assertEquals(1, db.loadMessages(id).size)
    }

    @Test
    fun anOlderDatabaseGetsTheColumn() {
        val p = Files.createTempFile("modelrig-old-", ".db")
        path = p
        try {
            DriverManager.getConnection("jdbc:sqlite:$p").use { c -> c.createStatement().use { st ->
                st.execute("CREATE TABLE conversation(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, source TEXT NOT NULL, model TEXT NOT NULL, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)")
                st.execute("INSERT INTO conversation(title, source, model, created_at, updated_at) VALUES ('Gammel','rig','q',1,1)")
            } }
            DesktopChatDb(p.toString()).use { db ->
                val old = db.listConversations().single()
                assertNull(old.rigDeletedAt)
                assertFalse(db.isRigDeleted(old.id))
                assertTrue(db.addMessage(old.id, "user", "hej"))
            }
        } finally {
            p.deleteIfExists()
        }
    }

    private fun withDatabase(block: (DesktopChatDb) -> Unit) {
        val p = Files.createTempFile("modelrig-rigdel-", ".db")
        path = p
        try {
            DesktopChatDb(p.toString()).use(block)
        } finally {
            p.deleteIfExists()
            Path.of("$p-journal").deleteIfExists()
            Path.of("$p-wal").deleteIfExists()
            Path.of("$p-shm").deleteIfExists()
        }
    }
}
