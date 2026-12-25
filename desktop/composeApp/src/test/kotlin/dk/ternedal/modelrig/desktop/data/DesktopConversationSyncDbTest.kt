package dk.ternedal.modelrig.desktop.data

import dk.ternedal.modelrig.desktop.ConversationRecording.Binding
import dk.ternedal.modelrig.desktop.net.ConversationClient.RemoteConversation
import dk.ternedal.modelrig.desktop.net.ConversationClient.RemoteMessage
import dk.ternedal.modelrig.desktop.net.DesktopMediaContract
import dk.ternedal.modelrig.desktop.net.DesktopMediaJobRef
import dk.ternedal.modelrig.desktop.net.DesktopMediaKind
import dk.ternedal.modelrig.desktop.net.DesktopRecentMediaJob
import java.nio.file.Files
import java.nio.file.Path
import java.sql.DriverManager
import java.util.Collections
import kotlin.io.path.deleteIfExists
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * U1-S4: the desktop database as the local side of a sync from the rig (real SQLite), with
 * the rules Android has after its review (#2610): atomic pages, the rig's text winning over
 * a provisional or different local copy, media shown once, one rig per conversation.
 */
class DesktopConversationSyncDbTest {
    private val ref = "aaaaaaaa-0000-4000-8000-000000000001"
    private val rigA = "rig-a"
    private val conv = RemoteConversation(ref, "Ferie", "rig", "qwen", 0)
    private val u = "cccccccc-0000-4000-8000-000000000001"
    private val a = "cccccccc-0000-4000-8000-000000000002"
    private val job = DesktopMediaJobRef("0123456789abcdef0123456789abcdef", DesktopMediaKind.IMAGE)
    private val job2 = DesktopMediaJobRef("fedcba9876543210fedcba9876543210", DesktopMediaKind.VIDEO)

    private fun idOf(db: DesktopChatDb): Long? = db.listConversations().firstOrNull { db.conversationRef(it.id) == ref }?.id

    private fun bound(db: DesktopChatDb): Long {
        val id = db.newConversation("rig", "qwen", "Ferie")
        withSql(db) { it.prepareStatement("UPDATE conversation SET ref=? WHERE id=?").use { ps -> ps.setString(1, ref); ps.setLong(2, id); ps.executeUpdate() } }
        assertTrue(db.bindRig(id, rigA))
        return id
    }

    private var path: Path? = null
    private fun <T> withSql(db: DesktopChatDb, block: (java.sql.Connection) -> T): T =
        DriverManager.getConnection("jdbc:sqlite:$path").use(block)

    private fun rows(db: DesktopChatDb, id: Long): List<List<String>> =
        withSql(db) { c ->
            c.prepareStatement("SELECT IFNULL(client_id,''), content, provisional, media_jobs FROM message WHERE conv_id=? ORDER BY id").use { ps ->
                ps.setLong(1, id)
                ps.executeQuery().use { rs -> buildList { while (rs.next()) add(listOf(rs.getString(1), rs.getString(2), rs.getInt(3).toString(), rs.getString(4))) } }
            }
        }

    @Test
    fun aConversationFromTheRigIsKeptOnceUnderItsRigId() = withDatabase { db ->
        val local = db.syncLocal()
        assertEquals(0L, local.rigSeq(ref, rigA))
        val r = local.applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "Hvor?", "phone", u), RemoteMessage(2, "assistant", "Bornholm", "phone", a)), 2)
        assertTrue(r.accepted && r.created)
        assertEquals(2, r.added)
        val id = idOf(db)!!
        assertEquals(listOf("user" to "Hvor?", "assistant" to "Bornholm"), db.loadMessages(id).map { it.role to it.content })
        assertEquals(2L, local.rigSeq(ref, rigA))
        assertEquals(0, local.applyFromRig(conv, rigA, listOf(RemoteMessage(2, "assistant", "Bornholm", "phone", a)), 1).added)
        assertEquals(2L, local.rigSeq(ref, rigA), "never backwards")
        db.addMessage(id, "assistant", "Bornholm", clientId = a)
        assertEquals(2, rows(db, id).size, "own save after the sync is not a second row")
        assertEquals(Binding.Bound(rigA), db.bindingOf(id))
    }

    @Test
    fun aProvisionalReplyIsReplacedByTheRigsCompleteOne() = withDatabase { db ->
        val id = bound(db)
        db.addMessage(id, "user", "Hvor?", clientId = u)
        db.addMessage(id, "assistant", "Born\n[afbrudt]", clientId = a, provisional = true)
        val r = db.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "Hvor?", "p", u), RemoteMessage(2, "assistant", "Bornholm", "p", a)), 2)
        assertEquals(0, r.added)
        assertEquals(1, r.replaced)
        assertEquals(listOf(listOf(u, "Hvor?", "0", ""), listOf(a, "Bornholm", "0", "")), rows(db, id))
        assertEquals(0, db.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(2, "assistant", "Bornholm", "p", a)), 2).replaced)
    }

    @Test
    fun anotherRigsConversationIsLeftAlone() = withDatabase { db ->
        val id = db.newConversation("rig", "qwen", "Ferie")
        withSql(db) { it.prepareStatement("UPDATE conversation SET ref=? WHERE id=?").use { ps -> ps.setString(1, ref); ps.setLong(2, id); ps.executeUpdate() } }
        assertTrue(db.bindRig(id, "rig-b"))
        assertFalse(db.bindRig(id, rigA))
        assertNull(db.syncLocal().rigSeq(ref, rigA))
        assertFalse(db.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "x", "p", u)), 1).accepted)
        assertTrue(rows(db, id).isEmpty())
        assertEquals(Binding.Bound("rig-b"), db.bindingOf(id))
        db.deleteConversation(id)
        assertEquals(Binding.Gone, db.bindingOf(id))
        assertFalse(db.bindRig(id, rigA))
    }

    /** Anders 24/12: a conversation removed here never comes back, not even from a page on the way. */
    @Test
    fun aConversationRemovedHereStaysRemoved() = withDatabase { db ->
        val local = db.syncLocal()
        val page = listOf(RemoteMessage(1, "user", "Hej", "p", u))
        assertTrue(local.applyFromRig(conv, rigA, page, 1).created)
        val id = idOf(db)!!
        assertFalse(local.removedHere(ref))
        assertEquals(dk.ternedal.modelrig.desktop.ConversationSync.Removed(ref, rigA), db.deleteConversation(id), "a rig has it")
        assertTrue(rows(db, id).isEmpty(), "no message is left either")
        assertTrue(local.removedHere(ref))
        assertEquals(1, withSql(db) { c -> c.createStatement().use { s -> s.executeQuery("SELECT COUNT(*) FROM removed_conversation").use { it.next(); it.getInt(1) } } }, "in the file")
        for (rig in listOf(rigA, "rig-b")) {
            assertNull(local.rigSeq(ref, rig))
            assertFalse(local.applyFromRig(conv, rig, page, 1).accepted)
        }
        assertNull(idOf(db))
        assertNull(db.deleteConversation(id), "removing it twice is harmless")
    }

    /** The rig is asked at once only when one is known to have it; it is remembered either way. */
    @Test
    fun removingFollowsTheBinding() = withDatabase { db ->
        val unbound = db.newConversation("rig", "qwen", "Løs")
        val unboundRef = db.conversationRef(unbound)
        assertNull(db.deleteConversation(unbound))
        if (unboundRef != null) assertTrue(db.syncLocal().removedHere(unboundRef))
        val id = bound(db)
        assertTrue(db.markRigDeleted(id, rigA))
        assertNull(db.deleteConversation(id), "already deleted there")
        assertTrue(db.syncLocal().removedHere(ref))
    }

    /** The other half: one that cannot be removed is not remembered, or the rig would lose it. */
    @Test
    fun aConversationThatCannotBeRemovedIsNotDeletedOnTheRig() = withDatabase { db ->
        val id = bound(db)
        withSql(db) { c -> c.createStatement().use { it.execute("CREATE TRIGGER stuck BEFORE DELETE ON conversation BEGIN SELECT RAISE(ABORT, 'stuck'); END") } }
        assertTrue(runCatching { db.deleteConversation(id) }.isFailure)
        assertEquals(id, idOf(db))
        assertFalse(db.syncLocal().removedHere(ref))
    }

    @Test
    fun aRemovalThatCannotBeRememberedRemovesNothing() = withDatabase { db ->
        val id = bound(db)
        db.addMessage(id, "user", "Hej", clientId = u)
        withSql(db) { c -> c.createStatement().use { it.execute("CREATE TRIGGER full BEFORE INSERT ON removed_conversation BEGIN SELECT RAISE(ABORT, 'full'); END") } }
        assertTrue(runCatching { db.deleteConversation(id) }.isFailure)
        assertEquals(1, rows(db, id).size)
        assertFalse(db.syncLocal().removedHere(ref))
    }

    @Test
    fun restoreThenPullShowsTheJobOnce() = withDatabase { db ->
        val id = bound(db)
        assertEquals(listOf(job), db.addMissingMediaJobs(id, listOf(DesktopRecentMediaJob(job, ref))))
        val r = db.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "assistant", "Her", "p", a, listOf(job))), 1)
        assertEquals(1, r.replaced)
        assertEquals(listOf(listOf(a, "Her", "0", DesktopMediaContract.encodeRefs(listOf(job)))), rows(db, id))
    }

    @Test
    fun pullThenRestoreShowsTheJobOnce() = withDatabase { db ->
        val id = bound(db)
        db.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "assistant", "", "p", a, listOf(job))), 1)
        assertEquals(emptyList(), db.addMissingMediaJobs(id, listOf(DesktopRecentMediaJob(job, ref))))
        assertEquals(1, rows(db, id).size)
    }

    @Test
    fun aRowWithItsOwnWordsIsNotAdopted() = withDatabase { db ->
        val id = bound(db)
        db.addMessage(id, "assistant", "Lokal tekst", DesktopMediaContract.encodeRefs(listOf(job)))
        val r = db.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "assistant", "Rig svar", "p", a, listOf(job))), 1)
        assertEquals(1, r.added)
        assertEquals(listOf(listOf("", "Lokal tekst", "0", DesktopMediaContract.encodeRefs(listOf(job))), listOf(a, "Rig svar", "0", "")), rows(db, id))
    }

    @Test
    fun refsAreMergedInBothOrders() = withDatabase { db ->
        val id = bound(db)
        db.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "assistant", "Rig tekst", "p", a, listOf(job))), 1)
        db.addMessage(id, "assistant", "lokal", DesktopMediaContract.encodeRefs(listOf(job2)), clientId = a, provisional = true)
        assertEquals(listOf(listOf(a, "Rig tekst", "0", DesktopMediaContract.encodeRefs(listOf(job, job2)))), rows(db, id))

        val other = "cccccccc-0000-4000-8000-000000000009"
        val j3 = DesktopMediaJobRef("bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", DesktopMediaKind.IMAGE)
        db.addMessage(id, "assistant", "lokal 2", DesktopMediaContract.encodeRefs(listOf(j3)), clientId = other, provisional = true)
        val j4 = DesktopMediaJobRef("cccccccccccccccccccccccccccccccc", DesktopMediaKind.IMAGE)
        db.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(2, "assistant", "Rig 2", "p", other, listOf(j4, job))), 2)
        assertEquals(listOf(other, "Rig 2", "0", DesktopMediaContract.encodeRefs(listOf(j3, j4))), rows(db, id)[1])
    }

    @Test
    fun aFailedInsertRollsBackThePageAndTheCursor() = withDatabase { db ->
        val id = bound(db)
        withSql(db) { it.createStatement().use { st -> st.execute("CREATE TRIGGER boom BEFORE INSERT ON message WHEN NEW.content='boom' BEGIN SELECT RAISE(ABORT, 'boom'); END") } }
        val page = listOf(RemoteMessage(1, "user", "ok", "p", u), RemoteMessage(2, "assistant", "boom", "p", a))
        assertTrue(runCatching { db.syncLocal().applyFromRig(conv, rigA, page, 2) }.isFailure)
        assertTrue(rows(db, id).isEmpty())
        assertEquals(0L, db.syncLocal().rigSeq(ref, rigA))
        withSql(db) { it.createStatement().use { st -> st.execute("DROP TRIGGER boom") } }
        assertEquals(2, db.syncLocal().applyFromRig(conv, rigA, page, 2).added)
        assertEquals(2L, db.syncLocal().rigSeq(ref, rigA))
    }

    @Test
    fun concurrentAppliesAndSavesGiveOneRowPerId() = withDatabase { db ->
        val id = bound(db)
        val page = (1..6).map { RemoteMessage(it.toLong(), "user", "m$it", "p", "cccccccc-0000-4000-8000-00000000001$it") }
        val failures = Collections.synchronizedList(mutableListOf<Throwable>())
        val threads = (1..4).map { n ->
            Thread {
                try {
                    if (n == 4) page.forEach { db.addMessage(id, it.role, it.content, clientId = it.clientMessageId) }
                    else check(db.syncLocal().applyFromRig(conv, rigA, page, 6).accepted)
                } catch (t: Throwable) {
                    failures.add(t)
                }
            }
        }
        threads.forEach { it.start() }
        threads.forEach { it.join(10_000) }
        assertTrue(threads.none { it.isAlive })
        assertEquals(emptyList(), failures.toList())
        assertEquals(page.map { it.clientMessageId }, rows(db, id).map { it[0] }.sorted())
    }

    private fun trigger(db: DesktopChatDb, sql: String) = withSql(db) { it.createStatement().use { st -> st.execute(sql) } }

    /**
     * #2613 P2.1: one operation against the shared connection while a sync transaction is
     * held open (test seam) and then rolled back. The operation runs alone in its own
     * thread: it must wait (BLOCKED, not yet returned) while the sync is open, and run on its
     * own afterwards. Returns what [op] returned.
     */
    private fun <T> duringARolledBackSync(db: DesktopChatDb, syncConvId: Long, op: () -> T): T {
        trigger(db, "CREATE TRIGGER boom BEFORE INSERT ON message WHEN NEW.content='boom' BEGIN SELECT RAISE(ABORT, 'boom'); END")
        val inTx = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        db.syncWriteHook = { inTx.countDown(); release.await(5, java.util.concurrent.TimeUnit.SECONDS) }
        val syncResult = java.util.concurrent.atomic.AtomicReference<Result<Any>>()
        val sync = Thread {
            syncResult.set(runCatching {
                db.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "ok", "p", u), RemoteMessage(2, "assistant", "boom", "p", a)), 2)
            })
        }
        sync.start()
        assertTrue(inTx.await(5, java.util.concurrent.TimeUnit.SECONDS), "the sync holds an open transaction")
        db.syncWriteHook = null
        val returned = java.util.concurrent.atomic.AtomicBoolean(false)
        val result = java.util.concurrent.atomic.AtomicReference<Result<T>>()
        val worker = Thread { result.set(runCatching(op)); returned.set(true) }
        worker.start()
        val deadline = System.currentTimeMillis() + 5000
        while (worker.state != Thread.State.BLOCKED && worker.isAlive && System.currentTimeMillis() < deadline) Thread.sleep(5)
        val stateDuring = worker.state
        val returnedDuring = returned.get()
        release.countDown()
        sync.join(5000); worker.join(5000)
        trigger(db, "DROP TRIGGER boom")
        assertEquals(Thread.State.BLOCKED, stateDuring, "the operation waits for the open sync")
        assertFalse(returnedDuring, "no return inside the sync's transaction")
        assertTrue(syncResult.get().isFailure, "the sync rolled back")
        assertTrue(rows(db, syncConvId).isEmpty(), "nothing of the sync is left")
        assertEquals(0L, db.syncLocal().rigSeq(ref, rigA))
        return result.get().getOrThrow()
    }

    @Test
    fun aNewConversationWaitsForTheSyncAndSurvivesItsRollback() = withDatabase { db ->
        val id = bound(db)
        val created = duringARolledBackSync(db, id) { db.newConversation("cloud", "c", "Ny") }
        assertTrue(db.listConversations().any { it.id == created && it.title == "Ny" })
    }

    @Test
    fun aRenameWaitsForTheSyncAndSurvivesItsRollback() = withDatabase { db ->
        val id = bound(db)
        val other = db.newConversation("rig", "qwen", "Anden")
        duringARolledBackSync(db, id) { db.renameConversation(other, "Omdøbt") }
        assertEquals("Omdøbt", db.listConversations().single { it.id == other }.title)
    }

    @Test
    fun aRouteChangeWaitsForTheSyncAndSurvivesItsRollback() = withDatabase { db ->
        val id = bound(db)
        val other = db.newConversation("rig", "qwen", "Anden")
        duringARolledBackSync(db, id) { db.updateConversationRoute(other, "cloud", "cloud-model") }
        val meta = db.listConversations().single { it.id == other }
        assertEquals("cloud" to "cloud-model", meta.source to meta.model)
    }

    @Test
    fun aDeleteWaitsForTheSyncAndSurvivesItsRollback() = withDatabase { db ->
        val id = bound(db)
        val other = db.newConversation("rig", "qwen", "Anden")
        duringARolledBackSync(db, id) { db.deleteConversation(other) }
        assertTrue(db.listConversations().none { it.id == other })
    }

    @Test
    fun aSettingWaitsForTheSyncAndSurvivesItsRollback() = withDatabase { db ->
        val id = bound(db)
        duringARolledBackSync(db, id) { db.putSetting("u1Probe", "ja") }
        assertEquals("ja", db.getSetting("u1Probe"))
    }

    @Test
    fun aReadWaitsForTheSyncAndNeverSeesItsRolledBackRows() = withDatabase { db ->
        val id = bound(db)
        assertEquals(emptyList(), duringARolledBackSync(db, id) { db.loadMessages(id) })
        assertEquals(emptyList(), duringARolledBackSync(db, id) { db.listConversations().filter { it.id != id } })
        assertEquals(Binding.Bound(rigA), duringARolledBackSync(db, id) { db.bindingOf(id) })
    }

    // check(...) on every write: an insert or an update SQLite silently ignores aborts the
    // page and keeps the cursor (RAISE(IGNORE) would pass without the checks).
    @Test
    fun anIgnoredWriteAbortsThePage() = withDatabase { db ->
        val id = bound(db)
        trigger(db, "CREATE TRIGGER skip BEFORE INSERT ON message WHEN NEW.content='skip' BEGIN SELECT RAISE(IGNORE); END")
        val page = listOf(RemoteMessage(1, "user", "ok", "p", u), RemoteMessage(2, "assistant", "skip", "p", a))
        assertTrue(runCatching { db.syncLocal().applyFromRig(conv, rigA, page, 2) }.isFailure)
        assertTrue(rows(db, id).isEmpty())
        assertEquals(0L, db.syncLocal().rigSeq(ref, rigA))
        trigger(db, "DROP TRIGGER skip")

        db.addMessage(id, "assistant", "lokal", clientId = a, provisional = true)
        trigger(db, "CREATE TRIGGER keep BEFORE UPDATE ON message BEGIN SELECT RAISE(IGNORE); END")
        assertTrue(runCatching { db.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(2, "assistant", "Rig", "p", a)), 2) }.isFailure)
        assertEquals(listOf(listOf(a, "lokal", "2", "")), rows(db, id)) // 2: PROVISIONAL_TEXT_ONLY
        assertEquals(0L, db.syncLocal().rigSeq(ref, rigA))
    }

    // The provisional flag alone makes a local copy give way, and a different complete
    // local copy gives way too.
    @Test
    fun provisionalAloneAndDifferentTextEachGiveWay() = withDatabase { db ->
        val id = bound(db)
        db.addMessage(id, "assistant", "Bornholm", clientId = a, provisional = true)
        assertEquals(1, db.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(2, "assistant", "Bornholm", "p", a)), 2).replaced)
        assertEquals(listOf(listOf(a, "Bornholm", "0", "")), rows(db, id))
        db.addMessage(id, "user", "lokal tekst", clientId = u)
        assertEquals(1, db.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(3, "user", "riggens tekst", "p", u)), 3).replaced)
        assertEquals("riggens tekst", rows(db, id)[1][1])
    }

    /** N7 on #2668: both formats of an interrupted reply give way to the rig's: with its line in the text (1), and without (2). */
    @Test
    fun bothFormatsOfAnInterruptedReplyGiveWay() = withDatabase { db ->
        val id = bound(db)
        for (format in listOf(DesktopChatDb.PROVISIONAL_WITH_LINE, DesktopChatDb.PROVISIONAL_TEXT_ONLY)) {
            db.addMessage(id, "assistant", "Bornholm", clientId = a, provisional = true)
            withSql(db) { c -> c.createStatement().use { it.executeUpdate("UPDATE message SET content='Born', provisional=$format WHERE client_id='$a'") } }
            assertEquals(format.toString(), rows(db, id).single()[2])
            assertEquals(1, db.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(2, "assistant", "Bornholm", "p", a)), 2).replaced)
            assertEquals(listOf(listOf(a, "Bornholm", "0", "")), rows(db, id))
        }
    }

    // The unique indexes themselves: one row per client id per conversation, one conversation
    // per rig id; rows without an id are free.
    @Test
    fun theUniqueIndexesHold() = withDatabase { db ->
        val id = bound(db)
        withSql(db) { c ->
            fun insert(cid: String?) = runCatching {
                c.prepareStatement("INSERT INTO message(conv_id, role, content, created_at, media_jobs, client_id) VALUES (?,?,?,?,?,?)").use { ps ->
                    ps.setLong(1, id); ps.setString(2, "user"); ps.setString(3, "x"); ps.setLong(4, 1); ps.setString(5, ""); ps.setString(6, cid)
                    ps.executeUpdate()
                }
            }
            assertTrue(insert(u).isSuccess)
            assertTrue(insert(u).isFailure)
            assertTrue(insert(null).isSuccess && insert(null).isSuccess)
            assertTrue(insert("").isSuccess && insert("").isSuccess)
            val dup = runCatching {
                c.prepareStatement("INSERT INTO conversation(title, source, model, created_at, updated_at, ref) VALUES ('t','rig','q',1,1,?)").use { ps ->
                    ps.setString(1, ref); ps.executeUpdate()
                }
            }
            assertTrue(dup.isFailure)
        }
    }

    private fun withDatabase(block: (DesktopChatDb) -> Unit) {
        val p = Files.createTempFile("modelrig-sync-", ".db")
        path = p
        try {
            DesktopChatDb(p.toString()).use(block)
        } finally {
            p.deleteIfExists()
            Path.of("$p-journal").deleteIfExists()
            Path.of("$p-shm").deleteIfExists()
            Path.of("$p-wal").deleteIfExists()
        }
    }
}
