package dk.ternedal.modelrig.data

import dk.ternedal.modelrig.net.ConversationClient
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

/** U1-S3e: a finished voice turn is saved under the ids the rig records it with (real SQLite). */
@RunWith(RobolectricTestRunner::class)
class VoiceTurnIdsTest {
    private lateinit var db: ChatDb
    private val u = "11111111-2222-4333-8444-555555555555"

    @Before
    fun setUp() {
        val context = RuntimeEnvironment.getApplication()
        context.deleteDatabase("modelrig.db")
        db = ChatDb(context)
    }

    @After
    fun tearDown() = db.close()

    private fun ids(conv: Long): List<Pair<String?, String>> =
        db.readableDatabase.rawQuery("SELECT client_id, content FROM message WHERE conv_id=? ORDER BY id", arrayOf(conv.toString())).use { c ->
            buildList { while (c.moveToNext()) add((if (c.isNull(0)) null else c.getString(0)) to c.getString(1)) }
        }

    @Test
    fun theTranscriptAndReplyCarryTheTurnsIds() {
        val conv = db.newConversation("rig", "m", "tale")
        db.addCompletedVoiceTurn(conv, "Hej", "Goddag!", userMessageId = u)
        assertEquals(listOf<Pair<String?, String>>(u to "Hej", ConversationClient.replyMessageId(u) to "Goddag!"), ids(conv))
    }

    @Test
    fun aMessageTheSyncAlreadyBroughtIsKept() {
        val conv = db.newConversation("rig", "m", "tale")
        db.addMessage(conv, "user", "Hej", clientId = u)
        db.addCompletedVoiceTurn(conv, "Hej", "Goddag!", userMessageId = u)
        assertEquals(listOf<Pair<String?, String>>(u to "Hej", ConversationClient.replyMessageId(u) to "Goddag!"), ids(conv))
    }

    @Test
    fun anUnrecordedTurnIsSavedAsBefore() {
        val conv = db.newConversation("rig", "m", "tale")
        db.addCompletedVoiceTurn(conv, "Hej", "Goddag!")
        assertEquals(listOf<Pair<String?, String>>(null to "Hej", null to "Goddag!"), ids(conv).map { (id, c) -> id?.takeIf { it.isNotEmpty() } to c })
    }

    // Rev. 1 (review P2.2): the save says what it did.
    @Test
    fun theSaveSaysWhatItDid() {
        val conv = db.newConversation("rig", "m", "tale")
        assertEquals(ChatDb.VoiceSave.SAVED, db.addCompletedVoiceTurn(conv, "Hej", "Goddag!", userMessageId = u))
        assertEquals(ChatDb.VoiceSave.ALREADY_THERE, db.addCompletedVoiceTurn(conv, "Hej", "Goddag!", userMessageId = u))
        assertEquals(ChatDb.VoiceSave.NOT_SAVED, db.addCompletedVoiceTurn(conv, " ", "", userMessageId = "22222222-2222-4333-8444-555555555555"))
        assertEquals(ChatDb.VoiceSave.NOT_SAVED, db.addCompletedVoiceTurn(999_999L, "Hej", "Goddag!"))
        val marked = db.newConversation("rig", "m", "tale")
        org.junit.Assert.assertTrue(db.bindRig(marked, "rig-a"))
        org.junit.Assert.assertTrue(db.markRigDeleted(marked, "rig-a"))
        assertEquals(ChatDb.VoiceSave.NOT_SAVED, db.addCompletedVoiceTurn(marked, "Hej", "Goddag!", userMessageId = u))
    }

    // Review mutation: a message the sync brought keeps the rig's words (not overwritten).
    @Test
    fun theRigsWordsWinOverTheLocalOnes() {
        val conv = db.newConversation("rig", "m", "tale")
        db.addMessage(conv, "user", "Hej fra riggen", clientId = u)
        assertEquals(ChatDb.VoiceSave.SAVED, db.addCompletedVoiceTurn(conv, "Hej", "Goddag!", userMessageId = u))
        assertEquals(listOf<Pair<String?, String>>(u to "Hej fra riggen", ConversationClient.replyMessageId(u) to "Goddag!"), ids(conv))
    }

    // Rev. 1 (review P2.1): only an empty conversation is removed, in one step.
    @Test
    fun onlyAnEmptyConversationIsRemoved() {
        val empty = db.newConversation("rig", "m", "tale")
        org.junit.Assert.assertTrue(db.deleteConversationIfEmpty(empty))
        org.junit.Assert.assertNull(db.conversationRef(empty))
        val used = db.newConversation("rig", "m", "tale")
        db.addMessage(used, "user", "Hej", clientId = u)
        org.junit.Assert.assertFalse(db.deleteConversationIfEmpty(used))
        assertEquals(1, ids(used).size)
    }

    // Rev. 4: the receipt's check, by conversation and client id.
    @Test
    fun theReceiptFindsTheTurnOnlyInItsConversation() {
        val conv = db.newConversation("rig", "m", "tale")
        val other = db.newConversation("rig", "m", "tale")
        org.junit.Assert.assertFalse(db.hasClientMessage(conv, u))
        db.addMessage(other, "user", "Hej", clientId = u)
        org.junit.Assert.assertFalse("another conversation's message", db.hasClientMessage(conv, u))
        db.addMessage(conv, "user", "Hej", clientId = u)
        org.junit.Assert.assertTrue(db.hasClientMessage(conv, u))
        org.junit.Assert.assertFalse(db.hasClientMessage(conv, "99999999-2222-4333-8444-555555555555"))
    }

    // Rev. 1 (review P2.1): a sync that holds its transaction while bringing the rig's voice
    // turn into the conversation finishes first; the removal then sees it and keeps it.
    @Test
    fun aSyncThatLandsDuringTheRemovalKeepsTheConversation() {
        val conv = db.newConversation("rig", "m", "tale")
        val ref = db.conversationRef(conv)!!
        org.junit.Assert.assertTrue(db.bindRig(conv, "rig-a"))
        val inside = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        db.syncWriteHook = { inside.countDown(); release.await(5, java.util.concurrent.TimeUnit.SECONDS) }
        val sync = Thread {
            db.syncLocal().applyFromRig(
                ConversationClient.RemoteConversation(ref, "tale", "rig", "m", 2), "rig-a",
                listOf(
                    ConversationClient.RemoteMessage(1, "user", "Hej", "phone", u),
                    ConversationClient.RemoteMessage(2, "assistant", "Goddag!", "phone", ConversationClient.replyMessageId(u)),
                ), 2,
            )
        }.apply { start() }
        org.junit.Assert.assertTrue(inside.await(5, java.util.concurrent.TimeUnit.SECONDS))
        val started = java.util.concurrent.CountDownLatch(1)
        val removal = java.util.concurrent.CompletableFuture.supplyAsync { started.countDown(); db.deleteConversationIfEmpty(conv) }
        org.junit.Assert.assertTrue(started.await(5, java.util.concurrent.TimeUnit.SECONDS))
        Thread.sleep(300)
        org.junit.Assert.assertFalse("the removal ran inside the sync's transaction", removal.isDone)
        db.syncWriteHook = null
        release.countDown()
        sync.join(5000)
        org.junit.Assert.assertFalse("a conversation the sync filled is kept", removal.get(5, java.util.concurrent.TimeUnit.SECONDS))
        assertEquals(2, ids(conv).size)
    }
}

