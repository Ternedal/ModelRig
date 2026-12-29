package dk.ternedal.modelrig.data

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import dk.ternedal.modelrig.net.ConversationClient.RemoteConversation
import dk.ternedal.modelrig.net.ConversationClient.RemoteMessage
import dk.ternedal.modelrig.net.MediaJobRef
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/**
 * U1-S3b: the phone's database as the local side of a sync from the rig. Real SQLite under
 * Robolectric. The U1 columns and indexes are added in place, with no version bump, so the
 * app version before them (SCHEMA_VERSION 3) still opens and writes the file.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ConversationSyncPersistenceTest {
    private lateinit var context: Context
    private lateinit var chatDb: ChatDb
    private val ref = "aaaaaaaa-0000-4000-8000-000000000001"
    private val rigA = "rig-a"
    private val conv = RemoteConversation(ref, "Ferie", "rig", "qwen", 0)
    private val u = "cccccccc-0000-4000-8000-000000000001"
    private val a = "cccccccc-0000-4000-8000-000000000002"

    @Before
    fun setUp() {
        context = RuntimeEnvironment.getApplication()
        context.deleteDatabase("modelrig.db")
        chatDb = ChatDb(context)
    }

    @After
    fun tearDown() {
        chatDb.close()
        context.deleteDatabase("modelrig.db")
    }

    private fun idOf(r: String): Long? = chatDb.readableDatabase
        .rawQuery("SELECT id FROM conversation WHERE ref=?", arrayOf(r)).use { if (it.moveToFirst()) it.getLong(0) else null }

    private fun rows(id: Long): List<Triple<String, String, Int>> = chatDb.readableDatabase
        .rawQuery("SELECT client_id, content, provisional FROM message WHERE conv_id=? ORDER BY id", arrayOf(id.toString()))
        .use { c -> buildList { while (c.moveToNext()) add(Triple(c.getString(0) ?: "", c.getString(1), c.getInt(2))) } }

    @Test
    fun aConversationFromTheRigIsKeptOnceUnderItsRigId() {
        val local = chatDb.syncLocal()
        assertEquals(0L, local.rigSeq(ref, rigA))
        val r = local.applyFromRig(conv, rigA, listOf(
            RemoteMessage(1, "user", "Hvor?", "windows", u),
            RemoteMessage(2, "assistant", "Bornholm", "windows", a),
        ), 2)
        assertTrue(r.accepted && r.created)
        assertEquals(2, r.added)
        val id = idOf(ref)!!
        assertEquals(listOf("user" to "Hvor?", "assistant" to "Bornholm"), chatDb.loadMessages(id))
        assertEquals(2L, local.rigSeq(ref, rigA))
        // The same page again adds nothing, and the cursor never goes backwards.
        assertEquals(0, local.applyFromRig(conv, rigA, listOf(RemoteMessage(2, "assistant", "Bornholm", "windows", a)), 1).added)
        assertEquals(2L, local.rigSeq(ref, rigA))
        // The phone's own save of a message the rig already gave is not a second row.
        chatDb.addMessage(id, "assistant", "Bornholm", clientId = a)
        assertEquals(2, rows(id).size)
        // Pinned: the version the previous app knows.
        assertEquals(3, chatDb.readableDatabase.version)
    }

    // P2.1: the phone saved a stopped reply provisionally; the rig's complete one replaces it.
    @Test
    fun aProvisionalReplyIsReplacedByTheRigs() {
        val id = chatDb.newConversation("rig", "qwen", "Ferie")
        chatDb.writableDatabase.execSQL("UPDATE conversation SET ref=? WHERE id=?", arrayOf<Any>(ref, id))
        assertTrue(chatDb.bindRig(id, rigA))
        chatDb.addMessage(id, "user", "Hvor?", clientId = u)
        chatDb.addMessage(id, "assistant", "Born", clientId = a, provisional = true)
        val r = chatDb.syncLocal().applyFromRig(conv, rigA, listOf(
            RemoteMessage(1, "user", "Hvor?", "windows", u),
            RemoteMessage(2, "assistant", "Bornholm", "windows", a),
        ), 2)
        assertEquals(0, r.added)
        assertEquals(1, r.replaced)
        assertEquals(listOf(Triple(u, "Hvor?", 0), Triple(a, "Bornholm", 0)), rows(id))
        // Repeated: nothing more to do.
        assertEquals(0, chatDb.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(2, "assistant", "Bornholm", "windows", a)), 2).replaced)
    }

    // P2.2: a media-only message is kept, with its job.
    @Test
    fun aMediaOnlyMessageIsKept() {
        chatDb.syncLocal().applyFromRig(conv, rigA, listOf(
            RemoteMessage(1, "assistant", "", "windows", a, listOf(MediaJobRef("0123456789abcdef0123456789abcdef", MediaJobRef.Kind.IMAGE))),
        ), 1)
        val stored = chatDb.loadMessagesWithMedia(idOf(ref)!!)
        assertEquals(1, stored.size)
        assertEquals("0123456789abcdef0123456789abcdef", stored[0].mediaJobs.single().jobId)
    }

    // P2.5: another rig's conversation is neither merged into nor recorded on.
    @Test
    fun anotherRigsConversationIsLeftAlone() {
        val id = chatDb.newConversation("rig", "qwen", "Ferie")
        chatDb.writableDatabase.execSQL("UPDATE conversation SET ref=? WHERE id=?", arrayOf<Any>(ref, id))
        assertTrue(chatDb.bindRig(id, "rig-b"))
        assertFalse(chatDb.bindRig(id, rigA))
        assertNull(chatDb.syncLocal().rigSeq(ref, rigA))
        assertFalse(chatDb.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "x", "windows", u)), 1).accepted)
        assertTrue(rows(id).isEmpty())
    }

    // The previous app's writes (no U1 columns named) still work on the upgraded file.
    @Test
    fun theOldWriterStillWorks() {
        val db: SQLiteDatabase = chatDb.writableDatabase
        val c1 = db.insert("conversation", null, ContentValues().apply {
            put("title", "x"); put("source", "rig"); put("model", ""); put("created_at", 1L); put("updated_at", 1L); put("ref", "")
        })
        val c2 = db.insert("conversation", null, ContentValues().apply {
            put("title", "y"); put("source", "rig"); put("model", ""); put("created_at", 1L); put("updated_at", 1L); put("ref", "")
        })
        assertTrue(c1 != -1L && c2 != -1L)
        repeat(2) {
            assertTrue(db.insert("message", null, ContentValues().apply {
                put("conv_id", c1); put("role", "user"); put("content", "hej"); put("created_at", 1L)
            }) != -1L)
        }
    }

    private val job = MediaJobRef("0123456789abcdef0123456789abcdef", MediaJobRef.Kind.IMAGE)
    private val job2 = MediaJobRef("fedcba9876543210fedcba9876543210", MediaJobRef.Kind.VIDEO)

    private fun boundConversation(): Long {
        val id = chatDb.newConversation("rig", "qwen", "Ferie")
        chatDb.writableDatabase.execSQL("UPDATE conversation SET ref=? WHERE id=?", arrayOf<Any>(ref, id))
        assertTrue(chatDb.bindRig(id, rigA))
        return id
    }

    private fun jobsShown(id: Long) = chatDb.loadMessagesWithMedia(id).flatMap { m -> m.mediaJobs.map { it.jobId } }

    // P2.2b: a restore wrote the job first (no client id); the pull adopts that row under the
    // rig's id instead of a second bubble with the same job.
    @Test
    fun restoreThenPullShowsTheJobOnce() {
        val id = boundConversation()
        assertEquals(listOf(job), chatDb.addMissingMediaJobs(id, listOf(dk.ternedal.modelrig.net.RecentMediaJob(job, ref))))
        val r = chatDb.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "assistant", "Her er billedet", "windows", a, listOf(job))), 1)
        assertEquals(0, r.added)
        assertEquals(1, r.replaced)
        assertEquals(listOf(job.jobId), jobsShown(id))
        assertEquals(listOf(Triple(a, "Her er billedet", 0)), rows(id))
        // Again: nothing.
        val again = chatDb.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "assistant", "Her er billedet", "windows", a, listOf(job))), 1)
        assertEquals(0, again.added + again.replaced)
    }

    // P2.2b: the pull wrote it first; the restore then finds the job shown and adds nothing.
    @Test
    fun pullThenRestoreShowsTheJobOnce() {
        val id = boundConversation()
        chatDb.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "assistant", "", "windows", a, listOf(job))), 1)
        assertEquals(emptyList<MediaJobRef>(), chatDb.addMissingMediaJobs(id, listOf(dk.ternedal.modelrig.net.RecentMediaJob(job, ref))))
        assertEquals(listOf(job.jobId), jobsShown(id))
    }

    // P2.2b: the same id and text with other or more refs: the rig's are added, local ones kept,
    // and a job another row already shows is not shown twice.
    @Test
    fun theSameMessageWithOtherRefsIsMerged() {
        val id = boundConversation()
        chatDb.addMessage(id, "assistant", "Billeder", listOf(job), clientId = a)
        chatDb.addMessage(id, "assistant", "Andet", listOf(job2), clientId = u)
        val r = chatDb.syncLocal().applyFromRig(conv, rigA, listOf(
            RemoteMessage(2, "assistant", "Billeder", "windows", a, listOf(job2, MediaJobRef("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", MediaJobRef.Kind.IMAGE))),
        ), 2)
        assertEquals(1, r.replaced)
        assertEquals(listOf(job.jobId, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", job2.jobId), jobsShown(id))
    }

    // P2.2: a page whose second insert fails leaves nothing behind, not even the cursor; the
    // same page applies once the fault is gone.
    @Test
    fun aFailedInsertRollsBackThePageAndTheCursor() {
        val id = boundConversation()
        chatDb.writableDatabase.execSQL(
            "CREATE TRIGGER boom BEFORE INSERT ON message WHEN NEW.content='boom' BEGIN SELECT RAISE(ABORT, 'boom'); END",
        )
        val page = listOf(RemoteMessage(1, "user", "ok", "windows", u), RemoteMessage(2, "assistant", "boom", "windows", a))
        val failed = runCatching { chatDb.syncLocal().applyFromRig(conv, rigA, page, 2) }
        assertTrue(failed.isFailure)
        assertTrue(rows(id).isEmpty())
        assertEquals(0L, chatDb.syncLocal().rigSeq(ref, rigA))
        chatDb.writableDatabase.execSQL("DROP TRIGGER boom")
        assertEquals(2, chatDb.syncLocal().applyFromRig(conv, rigA, page, 2).added)
        assertEquals(2L, chatDb.syncLocal().rigSeq(ref, rigA))
    }

    // P2.2: pages applied at the same moment, and the phone's own save meanwhile, give each
    // client id one row.
    @Test
    fun concurrentApplyAndSaveGiveOneRowPerId() {
        val id = boundConversation()
        val page = (1..6).map { RemoteMessage(it.toLong(), "user", "m$it", "windows", "cccccccc-0000-4000-8000-00000000000$it") }
        val failures = java.util.Collections.synchronizedList(mutableListOf<Throwable>())
        val threads = (1..4).map { n ->
            Thread {
                try {
                    if (n == 4) page.forEach { chatDb.addMessage(id, it.role, it.content, clientId = it.clientMessageId) }
                    else assertTrue(chatDb.syncLocal().applyFromRig(conv, rigA, page, 6).accepted)
                } catch (t: Throwable) {
                    failures.add(t)
                }
            }
        }
        threads.forEach { it.start() }
        threads.forEach { it.join(10_000) }
        assertTrue("all finished", threads.none { it.isAlive })
        assertEquals("no worker failed: $failures", emptyList<Throwable>(), failures.toList())
        assertEquals(page.map { it.clientMessageId }.toSet(), rows(id).map { it.first }.toSet())
        assertEquals(6, rows(id).size)
    }

    private fun media(id: Long) = chatDb.readableDatabase
        .rawQuery("SELECT client_id, content, provisional, media_jobs FROM message WHERE conv_id=? ORDER BY id", arrayOf(id.toString()))
        .use { c -> buildList { while (c.moveToNext()) add(listOf(c.getString(0) ?: "", c.getString(1), c.getInt(2).toString(), c.getString(3))) } }

    // P2.2b.1: a row with its own words and no id (an older app) is never taken for the rig's
    // message, even when it shows the same job: both texts stay, the job is shown once.
    @Test
    fun aRowWithItsOwnWordsIsNotAdopted() {
        val id = boundConversation()
        chatDb.writableDatabase.insert("message", null, ContentValues().apply {
            put("conv_id", id); put("role", "assistant"); put("content", "Lokal tekst"); put("created_at", 1L)
            put("media_jobs", ChatDb.encodeMediaJobs(listOf(job)))
        })
        val r = chatDb.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "assistant", "Rig svar", "windows", a, listOf(job))), 1)
        assertEquals(1, r.added)
        assertEquals(0, r.replaced)
        assertEquals(listOf("Lokal tekst", "Rig svar"), chatDb.loadMessages(id).map { it.second })
        assertEquals(listOf(job.jobId), jobsShown(id))
        val again = chatDb.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "assistant", "Rig svar", "windows", a, listOf(job))), 1)
        assertEquals(0, again.added + again.replaced)
        assertEquals(1L, chatDb.syncLocal().rigSeq(ref, rigA))
    }

    // P2.2b.2: the pull came first; the phone's own later save of the same message adds the
    // refs it holds, and keeps the rig's text and complete state. Repeated: nothing more.
    @Test
    fun aLocalSaveAfterThePullAddsItsRefsAndKeepsTheRigsText() {
        val id = boundConversation()
        chatDb.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "assistant", "Rig tekst", "windows", a, listOf(job))), 1)
        chatDb.addMessage(id, "assistant", "lokal tekst", listOf(job2), clientId = a, provisional = true)
        chatDb.addMessage(id, "assistant", "lokal tekst", listOf(job2), clientId = a, provisional = true)
        val j3 = MediaJobRef("bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", MediaJobRef.Kind.IMAGE)
        chatDb.addMessage(id, "assistant", "", listOf(j3), clientId = a) // media-only save
        assertEquals(listOf(listOf(a, "Rig tekst", "0", ChatDb.encodeMediaJobs(listOf(job, job2, j3)))), media(id))
    }

    // P2.2b: the local save came first with other refs and other text: the rig's text wins,
    // both sets of refs are kept, once.
    @Test
    fun aLocalSaveBeforeThePullKeepsItsRefsUnderTheRigsText() {
        val id = boundConversation()
        chatDb.addMessage(id, "assistant", "lokal", listOf(job), clientId = a, provisional = true)
        chatDb.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "assistant", "Rig", "windows", a, listOf(job2))), 1)
        chatDb.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "assistant", "Rig", "windows", a, listOf(job2))), 1)
        assertEquals(listOf(listOf(a, "Rig", "0", ChatDb.encodeMediaJobs(listOf(job, job2)))), media(id))
    }

    // U1-S3c: a conversation the rig reports deleted is marked and, until the list is opened
    // (Anders 24/12), read-only with its messages (binding DeletedOnRig), takes nothing more from the rig, and is
    // marked only for the rig it is bound to. The user's own delete still removes it.
    @Test
    fun aConversationDeletedOnTheRigIsKeptReadOnly() {
        val local = chatDb.syncLocal()
        local.applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "Hej", "windows", u, emptyList())), 1)
        val id = idOf(ref)!!
        assertEquals(listOf(ref), local.boundRefs(rigA))
        assertFalse("another rig cannot mark it", local.markRigDeleted(ref, "rig-b"))
        assertFalse(chatDb.isRigDeleted(id))
        assertTrue(local.markRigDeleted(ref, rigA))
        assertFalse("marked once", local.markRigDeleted(ref, rigA))
        assertTrue(chatDb.isRigDeleted(id))
        assertEquals(dk.ternedal.modelrig.logic.RecordedRigTurn.Binding.DeletedOnRig, chatDb.bindingOf(id))
        assertNull(local.rigSeq(ref, rigA))
        assertTrue(local.boundRefs(rigA).isEmpty())
        assertFalse(local.applyFromRig(conv, rigA, listOf(RemoteMessage(2, "assistant", "Mere", "windows", a, emptyList())), 2).accepted)
        assertEquals(listOf(Triple(u, "Hej", 0)), rows(id))
        val meta = chatDb.listConversations().single()
        assertTrue(meta.rigDeletedAt != null && chatDb.conversationMeta(id)!!.rigDeletedAt != null)
        chatDb.deleteConversation(id)
        assertNull(idOf(ref))
    }

    /** Anders 24/12: what the rig said is deleted goes here too; everything else stays. */
    @Test
    fun whatTheRigDeletedIsRemovedHereToo() {
        val local = chatDb.syncLocal()
        val other = "7a1e0000-0000-4000-8000-000000000003"
        local.applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "Hej", "windows", u, emptyList())), 1)
        local.applyFromRig(conv.copy(id = other), rigA, listOf(RemoteMessage(1, "user", "Bliver", "windows", a, emptyList())), 1)
        val unbound = chatDb.newConversation("rig", "qwen", "Løs")
        val id = idOf(ref)!!
        assertEquals("nothing is marked", emptyList<Long>(), chatDb.removeDeletedOnRig())
        assertFalse("paired anew: the rig is not believed about the old binding", local.markRigDeleted(ref, "rig-a-paired-again"))
        assertEquals("so the copy stays, as the dialog says it may", emptyList<Long>(), chatDb.removeDeletedOnRig())
        assertTrue(local.markRigDeleted(ref, rigA))
        // Both or neither.
        chatDb.writableDatabase.execSQL("CREATE TRIGGER full BEFORE INSERT ON removed_conversation BEGIN SELECT RAISE(ABORT, 'full'); END")
        assertTrue(runCatching { chatDb.removeDeletedOnRig() }.isFailure)
        assertEquals(id, idOf(ref))
        chatDb.writableDatabase.execSQL("DROP TRIGGER full")
        assertEquals(listOf(id), chatDb.removeDeletedOnRig())
        assertNull(idOf(ref))
        assertEquals("no message is left", emptyList<Any>(), rows(id))
        assertEquals(setOf(idOf(other), unbound), chatDb.listConversations().map { it.id }.toSet())
        assertTrue("and it stays gone", local.removedHere(ref))
        assertFalse(local.removedHere(other))
        assertFalse(local.applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "Hej", "windows", u, emptyList())), 1).accepted)
        assertEquals("once", emptyList<Long>(), chatDb.removeDeletedOnRig())
    }

    /** The whole way with the real client and database: only the rig's own 410 leads to a removal. */
    @Test
    fun onlyAConfirmedDeletionEndsInARemoval() {
        val local = chatDb.syncLocal()
        local.applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "Hej", "windows", u, emptyList())), 1)
        val id = idOf(ref)!!
        var answer = 503 to """{"error":"conversation log unavailable"}"""
        var listed = 200
        val rig = okhttp3.mockwebserver.MockWebServer()
        rig.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest): okhttp3.mockwebserver.MockResponse =
                if (request.path.orEmpty().startsWith("/api/v1/conversations?")) okhttp3.mockwebserver.MockResponse().setResponseCode(listed)
                    .setBody("""{"conversations":[],"has_more":false,"next_cursor":""}""")
                else okhttp3.mockwebserver.MockResponse().setResponseCode(answer.first).setBody(answer.second)
        }
        rig.start()
        try {
            val client = dk.ternedal.modelrig.net.ConversationClient(rig.url("/").toString(), "t")
            fun open(key: String = rigA): List<Long> {
                runCatching { dk.ternedal.modelrig.logic.ConversationSync.pull(client, local, key) }
                return chatDb.removeDeletedOnRig()
            }
            val gone = 410 to """{"error":"conversation deleted"}"""
            for (no in listOf(answer, 404 to """{"error":"unknown conversation"}""", 410 to "proxy says gone", 200 to "{}")) {
                answer = no
                assertEquals("$no", emptyList<Long>(), open())
            }
            answer = gone
            assertEquals("paired anew: not asked about", emptyList<Long>(), open("rig-a-paired-again"))
            listed = 503
            assertEquals("the rig cannot be used", emptyList<Long>(), open())
            assertEquals(id, idOf(ref))
            listed = 200
            assertEquals(listOf(id), open())
        } finally {
            rig.shutdown()
        }
    }

    /** Anders 24/12: a conversation removed here never comes back, not even from a page already on the way. */
    @Test
    fun aConversationRemovedHereStaysRemoved() {
        val local = chatDb.syncLocal()
        val page = listOf(RemoteMessage(1, "user", "Hej", "windows", u, emptyList()))
        local.applyFromRig(conv, rigA, page, 1)
        val id = idOf(ref)!!
        assertFalse(local.removedHere(ref))
        assertEquals("a rig has it", dk.ternedal.modelrig.logic.ConversationSync.Removed(ref, rigA), chatDb.deleteConversation(id))
        assertNull(idOf(ref))
        assertEquals("no message is left either", 0, chatDb.loadMessages(id).size)
        chatDb.close()
        chatDb = ChatDb(context)
        val again = chatDb.syncLocal()
        assertTrue("remembered after a restart", again.removedHere(ref))
        for (rig in listOf(rigA, "rig-b")) {
            assertNull(again.rigSeq(ref, rig))
            assertFalse("a page that was on the way", again.applyFromRig(conv, rig, page, 1).accepted)
        }
        assertNull(idOf(ref))
        assertNull("removing it twice is harmless", chatDb.deleteConversation(id))
    }

    /** What is said, and whether the rig is asked at once, follows what is known about the rig. */
    @Test
    fun removingFollowsTheBinding() {
        fun said(id: Long) = dk.ternedal.modelrig.logic.DeleteConversationText.body("Ferie", chatDb.bindingOf(id))
        val local = chatDb.syncLocal()
        val page = listOf(RemoteMessage(1, "user", "Hej", "windows", u, emptyList()))
        // Unbound when the dialog opened, bound while it was open: the sentence shown still holds.
        val id = chatDb.newConversation("rig", "qwen", "Ferie")
        chatDb.writableDatabase.execSQL("UPDATE conversation SET ref=? WHERE id=?", arrayOf<Any>(ref, id))
        val shown = said(id)!!
        assertTrue(local.applyFromRig(conv, rigA, page, 1).accepted)
        assertEquals("bound meanwhile", shown, said(id))
        assertEquals(dk.ternedal.modelrig.logic.ConversationSync.Removed(ref, rigA), chatDb.deleteConversation(id))
        assertNull("gone: nothing to ask", said(id))
        // Never on a rig as far as is known: not asked at once, but remembered if one has it.
        val other = "7a1e0000-0000-4000-8000-000000000001"
        val unbound = chatDb.newConversation("rig", "qwen", "Løs")
        chatDb.writableDatabase.execSQL("UPDATE conversation SET ref=? WHERE id=?", arrayOf<Any>(other, unbound))
        assertNull(chatDb.deleteConversation(unbound))
        assertTrue(local.removedHere(other))
        // Already deleted on the rig: nothing to ask it.
        val third = "7a1e0000-0000-4000-8000-000000000002"
        assertTrue(local.applyFromRig(conv.copy(id = third), rigA, listOf(RemoteMessage(1, "user", "Hej", "windows", "7a1e0000-0000-4000-8000-00000000000a", emptyList())), 1).created)
        assertTrue(local.markRigDeleted(third, rigA))
        assertNull(chatDb.deleteConversation(idOf(third)!!))
    }

    /** Both or neither: a conversation that could not be remembered as removed is still here. */
    @Test
    fun aRemovalThatCannotBeRememberedRemovesNothing() {
        val local = chatDb.syncLocal()
        local.applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "Hej", "windows", u, emptyList())), 1)
        val id = idOf(ref)!!
        chatDb.writableDatabase.execSQL("CREATE TRIGGER full BEFORE INSERT ON removed_conversation BEGIN SELECT RAISE(ABORT, 'full'); END")
        assertTrue(runCatching { chatDb.deleteConversation(id) }.isFailure)
        assertEquals(1, chatDb.loadMessages(id).size)
        assertFalse(local.removedHere(ref))
    }

    @Test
    fun aTurnsOwn410MarksOnlyThisRigsConversation() {
        chatDb.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "Hej", "windows", u, emptyList())), 1)
        val id = idOf(ref)!!
        assertFalse(chatDb.markRigDeleted(id, "rig-b"))
        assertTrue(chatDb.markRigDeleted(id, rigA))
        assertTrue(chatDb.isRigDeleted(id))
        assertFalse(chatDb.isRigDeleted(null))
    }

    // U1-S3c (P2.2 on #2629): after the mark nothing more is written to the conversation:
    // a turn already under way, a voice turn, a media restore.
    @Test
    fun aMarkedConversationTakesNoMoreLocalWrites() {
        val local = chatDb.syncLocal()
        local.applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "Hej", "windows", u, emptyList())), 1)
        val id = idOf(ref)!!
        assertTrue(local.markRigDeleted(ref, rigA))
        chatDb.addMessage(id, "assistant", "sent before the mark", clientId = a)
        chatDb.addMessage(id, "user", "ny")
        chatDb.addCompletedVoiceTurn(id, "talt", "svar")
        assertEquals(listOf(Triple(u, "Hej", 0)), rows(id))
        assertEquals(1, chatDb.loadMessages(id).size)
    }

    // U1-S3c (P2.3 on #2629, rev. 2): a marked conversation is bound to nothing more.
    @Test
    fun aMarkedConversationIsNotBoundToItsRig() {
        val local = chatDb.syncLocal()
        local.applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "Hej", "windows", u, emptyList())), 1)
        val id = idOf(ref)!!
        assertTrue(chatDb.bindRig(id, rigA))
        assertTrue(local.markRigDeleted(ref, rigA))
        assertFalse(chatDb.bindRig(id, rigA))
    }

    /** U1-S3c-3: a reopened conversation's messages carry their saved client ids. */
    @Test
    fun loadedMessagesCarryTheirClientIds() {
        val id = chatDb.newConversation("rig", "m", "t")
        chatDb.addMessage(id, "user", "Hej", clientId = u)
        chatDb.addMessage(id, "assistant", "Goddag", clientId = a)
        chatDb.addMessage(id, "user", "Uden id")
        val loaded = chatDb.loadMessagesWithMedia(id)
        assertEquals(listOf(u, a, null), loaded.map { it.clientId })
        assertEquals(listOf("Hej", "Goddag", "Uden id"), loaded.map { it.content })
    }

    /** U1-S3c-3 rev. 1 (N2 on #2650): from the saved rows to the retry's id, on the real ChatDb. */
    @Test
    fun aReopenedUnansweredMessageIsOfferedUnderItsSavedId() {
        val id = chatDb.newConversation("rig", "m", "t")
        chatDb.addMessage(id, "user", "Hej", clientId = u)
        chatDb.addMessage(id, "assistant", "Goddag 🌟", clientId = a)
        chatDb.addMessage(id, "user", "Slet model x", clientId = "cccccccc-0000-4000-8000-000000000003")
        val shown = dk.ternedal.modelrig.logic.ReopenRetry.restore(
            chatDb.loadMessagesWithMedia(id), busy = false, rigDeleted = chatDb.isRigDeleted(id), clean = { it.replace(" 🌟", "") },
        )
        assertEquals(listOf("user", "assistant", "user", "assistant"), shown.map { it.role })
        assertEquals(listOf(u, null, "cccccccc-0000-4000-8000-000000000003", null), shown.map { it.clientMessageId })
        assertEquals("Goddag", shown[1].text)
        assertEquals(true, shown.last().error)
        // The retry names the message before the bubble: that message's saved id.
        assertEquals("cccccccc-0000-4000-8000-000000000003", shown[shown.size - 2].clientMessageId)
        // Rev. 2 (P2.2): the same id on every reopen, so the rig records the message once.
        repeat(3) {
            val again = dk.ternedal.modelrig.logic.ReopenRetry.restore(chatDb.loadMessagesWithMedia(id), false, chatDb.isRigDeleted(id)) { it }
            assertEquals("cccccccc-0000-4000-8000-000000000003", again[again.size - 2].clientMessageId)
            assertEquals(true, again.last().error)
        }
        // A message with no saved id (before U1) is not offered: a fresh id per reopen could be recorded twice.
        val legacy = chatDb.newConversation("rig", "m", "gammel")
        chatDb.addMessage(legacy, "user", "Gammel besked")
        val old = dk.ternedal.modelrig.logic.ReopenRetry.restore(chatDb.loadMessagesWithMedia(legacy), false, chatDb.isRigDeleted(legacy)) { it }
        assertEquals(listOf("user"), old.map { it.role })
        assertEquals(null, old.single().clientMessageId)
        // Deleted on the rig: no offer.
        chatDb.bindRig(id, rigA)
        assertEquals(true, chatDb.markRigDeleted(id, rigA))
        val none = dk.ternedal.modelrig.logic.ReopenRetry.restore(chatDb.loadMessagesWithMedia(id), false, chatDb.isRigDeleted(id)) { it }
        assertEquals(false, none.last().error)
    }

    /**
     * U1-S3e rev. 8 (P2.4h): the stored rig_seq in ChatDb never moves past journal rows the
     * phone could not process, so the next read (the receipt's or the sync's) fetches them.
     */
    @Test
    fun theStoredPositionNeverPassesARowThePhoneCouldNotProcess() {
        val server = okhttp3.mockwebserver.MockWebServer()
        val ref = "eeeeeeee-0000-4000-8000-000000000001"
        val u1 = "eeeeeeee-0000-4000-8000-0000000000a1"
        val u2 = "eeeeeeee-0000-4000-8000-0000000000a2"
        val u3 = "eeeeeeee-0000-4000-8000-0000000000a3"
        fun row(seq: Int, cid: String, role: String) =
            """{"seq":$seq,"role":"$role","content":"m$seq","device_id":"pc","client_message_id":"$cid"}"""
        var body = ""
        server.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest) =
                okhttp3.mockwebserver.MockResponse().setBody(body)
        }
        server.start()
        try {
            val conv = chatDb.newConversation("rig", "m", "tale")
            chatDb.readableDatabase // the conversation is bound to rig A under ref
            chatDb.writableDatabase.execSQL("UPDATE conversation SET ref=?, rig_key=? WHERE id=?", arrayOf<Any>(ref, rigA, conv))
            val client = dk.ternedal.modelrig.net.ConversationClient(server.url("/").toString(), "t")
            val remote = RemoteConversation(ref, "tale", "rig", "m", 0)
            // The voice turn at 1 and 2 with ids the phone cannot read, then another message at 3.
            body = """{"messages":[${row(1, "nope", "user")},${row(2, "nope", "assistant")},${row(3, u3, "user")}],"next_after_seq":3,"has_more":false}"""
            val first = dk.ternedal.modelrig.logic.ConversationSync.pullOne(client, chatDb.syncLocal(), rigA, remote)
            assertFalse(first.complete)
            assertEquals("stored position unmoved", 0L, chatDb.syncLocal().rigSeq(ref, rigA))
            assertTrue(chatDb.hasClientMessage(conv, u3))
            // The rig's journal read again, now readable: the turn arrives and the read is complete.
            body = """{"messages":[${row(1, u1, "user")},${row(2, u2, "assistant")},${row(3, u3, "user")}],"next_after_seq":3,"has_more":false}"""
            val second = dk.ternedal.modelrig.logic.ConversationSync.pullOne(client, chatDb.syncLocal(), rigA, remote)
            assertTrue(second.complete)
            assertEquals(3L, chatDb.syncLocal().rigSeq(ref, rigA))
            assertTrue(chatDb.hasClientMessage(conv, u1) && chatDb.hasClientMessage(conv, u2))
            assertEquals(3, rows(conv).size)
        } finally {
            server.shutdown()
        }
    }
}
