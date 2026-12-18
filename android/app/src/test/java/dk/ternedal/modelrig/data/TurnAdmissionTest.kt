package dk.ternedal.modelrig.data

import dk.ternedal.modelrig.logic.TurnAdmission
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

/**
 * U1-S3c (P1.1 on #2629, rev. 4): a turn is admitted only when its user message is stored in
 * its conversation (real SQLite), and a queued message leaves the queue exactly then.
 */
@RunWith(RobolectricTestRunner::class)
class TurnAdmissionTest {
    private lateinit var db: ChatDb
    private val rigA = "rig-a"

    @Before
    fun setUp() {
        val context = RuntimeEnvironment.getApplication()
        context.deleteDatabase("modelrig.db")
        db = ChatDb(context)
    }

    @After
    fun tearDown() {
        db.close()
    }

    private fun admit(conv: Long?, text: String = "Hej"): TurnAdmission.Result = TurnAdmission.admit(
        conversation = conv,
        isRigDeleted = { db.isRigDeleted(it) },
        newConversation = { db.newConversation("rig", "qwen", text) },
        store = { id -> db.addMessage(id, "user", text, clientId = ChatDb.newConversationRef()) },
    )

    private fun queueRun(result: TurnAdmission.Result): List<String> {
        val queue = mutableListOf("kø-besked")
        TurnAdmission.settleQueued("kø-besked", result) { queue.remove(it) }
        return queue
    }

    @Test
    fun anAdmittedTurnIsStoredOnceAndLeavesTheQueueOnce() {
        val conv = db.newConversation("rig", "qwen", "T")
        val r = admit(conv)
        assertTrue(r is TurnAdmission.Result.Admitted && r.conversation == conv)
        assertEquals(1, db.loadMessages(conv).size)
        val queue = mutableListOf("kø-besked")
        var removed = 0
        TurnAdmission.settleQueued("kø-besked", r) { removed++; queue.remove(it) }
        assertEquals(1, removed)
        assertTrue(queue.isEmpty())
        // A new conversation: made, stored, admitted.
        val fresh = admit(null)
        assertTrue(fresh is TurnAdmission.Result.Admitted)
        assertEquals(1, db.loadMessages((fresh as TurnAdmission.Result.Admitted).conversation).size)
    }

    @Test
    fun aFailedInsertIsNotAdmittedAndKeepsTheQueuedMessage() {
        val conv = db.newConversation("rig", "qwen", "T")
        db.writableDatabase.execSQL(
            "CREATE TRIGGER refuse_insert BEFORE INSERT ON message BEGIN SELECT RAISE(ABORT, 'refused'); END",
        )
        assertFalse("a failed insert is not stored", db.addMessage(conv, "user", "Hej"))
        val r = admit(conv)
        assertEquals(TurnAdmission.Result.NotStored, r)
        assertEquals(listOf("kø-besked"), queueRun(r))
        assertTrue(db.loadMessages(conv).isEmpty())
    }

    @Test
    fun aConversationMarkedInTheDatabaseIsNotAdmittedWhateverTheScreenShows() {
        val conv = db.newConversation("rig", "qwen", "T")
        assertTrue(db.bindRig(conv, rigA))
        assertTrue(db.markRigDeleted(conv, rigA))
        // The screen's flag may still say writable: the database decides.
        val r = admit(conv)
        assertEquals(TurnAdmission.Result.DeletedOnRig, r)
        assertEquals(listOf("kø-besked"), queueRun(r))
        assertTrue(db.loadMessages(conv).isEmpty())
    }

    @Test
    fun busyAnOpenCardOrAReadOnlyScreenDoNotStartATurn() {
        assertTrue(TurnAdmission.mayStart(busy = false, cardOpen = false, readOnlyOnScreen = false))
        assertFalse(TurnAdmission.mayStart(busy = true, cardOpen = false, readOnlyOnScreen = false))
        assertFalse(TurnAdmission.mayStart(busy = false, cardOpen = true, readOnlyOnScreen = false))
        assertFalse(TurnAdmission.mayStart(busy = false, cardOpen = false, readOnlyOnScreen = true))
    }

    @Test
    fun aMarkedConversationIsNotEvenWrittenTo() {
        val conv = db.newConversation("rig", "qwen", "T")
        assertTrue(db.bindRig(conv, rigA))
        assertTrue(db.markRigDeleted(conv, rigA))
        var stores = 0
        val r = TurnAdmission.admit(conv, { db.isRigDeleted(it) }, { error("no new conversation") }) { stores++; true }
        assertEquals(TurnAdmission.Result.DeletedOnRig, r)
        assertEquals(0, stores)
    }

    /**
     * The chat screen runs its turns through this seam: the send path removes a queued message
     * only through settleQueued, after admit, and a queued message that cannot start does not
     * touch the draft. (A source check, kept next to the behaviour tests above.)
     */
    @Test
    fun theChatScreenAdmitsThroughThisSeam() {
        val ui = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val admit = ui.indexOf("TurnAdmission.admit(")
        val settle = ui.indexOf("TurnAdmission.settleQueued(fromQueue, admission) { queued = queueStore.remove(it) }")
        val dispatchStart = ui.indexOf("val cid = admission.conversation")
        assertTrue(admit in 0 until settle && settle < dispatchStart)
        val removals = Regex("""queueStore\.remove\(""").findAll(ui).count()
        assertEquals("send (settleQueued), edit and discard only", 3, removals)
        val gate = ui.indexOf("TurnAdmission.mayStart(busy, pendingTool != null, rigDeleted)")
        val draft = ui.indexOf("input = item.text", gate)
        assertTrue(gate >= 0 && draft > gate && draft - gate < 200)
    }
}
