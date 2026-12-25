package dk.ternedal.modelrig.ui.chat

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.logic.ConversationSearch
import dk.ternedal.modelrig.net.ConversationClient.RemoteConversation
import dk.ternedal.modelrig.net.ConversationClient.RemoteMessage
import dk.ternedal.modelrig.net.MediaJobRef
import dk.ternedal.modelrig.net.RecentMediaJob
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** P2.1/P2.2 on #2705: what is seen before the next read ends, with reads that end when the test says so. */
@RunWith(RobolectricTestRunner::class)
class ConversationHistoryTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private lateinit var db: ChatDb
    private val ref = "aaaaaaaa-0000-4000-8000-000000000001"
    private val conv = RemoteConversation(ref, "Ferie", "rig", "qwen", 0)
    private val m1 = "cccccccc-0000-4000-8000-000000000001"
    private val m2 = "cccccccc-0000-4000-8000-000000000002"

    @Before fun open() { context.deleteDatabase("modelrig.db"); db = ChatDb(context) }
    @After fun close() { db.close(); context.deleteDatabase("modelrig.db") }

    private fun read(words: String, stop: () -> Boolean = { false }) =
        db.searchMessages(stop) { ConversationSearch.line(it, words, ::previewFromMarkdown) }

    private fun ConversationHistory.searchNow() = runBlocking { search { read(it) } }
    private fun ConversationHistory.titles() = visible().map { it.title }
    private fun fromRig(vararg m: RemoteMessage) = db.syncLocal().applyFromRig(conv, "rig-a", m.toList(), m.last().seq)
    private fun history() = ChatDb.historyChanges.value.let { ConversationHistory(db.listConversations(), ChatDb.historyChanges, it, settleMs = 0, retryMs = 0) }
    private fun ConversationHistory.refreshNow() = runBlocking { refresh { db.listConversations() } }

    @Test
    fun aSyncTakesTheOldHitAwayAtOnce() {
        fromRig(RemoteMessage(1, "assistant", "Tag færgen", "windows", m1))
        val h = history()
        h.type("færgen"); h.searchNow()
        assertEquals("Tag færgen", h.match(h.convos.single().id))
        fromRig(RemoteMessage(2, "assistant", "Tag toget", "windows", m1))
        val same = h.convos // an equal list: the metadata need not differ
        runBlocking {
            h.refresh {
                assertNull("the replaced words are not shown", h.match(same.single().id))
                assertEquals(emptyList<String>(), h.titles())
                assertEquals("not known yet", ConversationHistory.SEARCHING, h.emptyText)
                same
            }
        }
        assertEquals("nor now", ConversationHistory.SEARCHING to null, h.emptyText to h.match(same.single().id))
        h.searchNow()
        assertEquals("Ingen match på \"færgen\"", h.emptyText)
    }

    @Test
    fun aSyncThatBringsAHitDoesNotStandBehindNoMatch() {
        fromRig(RemoteMessage(1, "assistant", "Tag toget", "windows", m1))
        val h = history()
        h.type("færgen"); h.searchNow()
        assertEquals("Ingen match på \"færgen\"", h.emptyText)
        fromRig(RemoteMessage(2, "assistant", "eller færgen", "windows", m2))
        h.refreshNow()
        assertEquals(ConversationHistory.SEARCHING, h.emptyText)
        h.searchNow()
        assertEquals(listOf("Ferie"), h.titles())
    }

    @Test
    fun aReadThatEndsLateIsNotUsed() = runBlocking {
        val a = db.newConversation("rig", "m", "Et"); db.addMessage(a, "user", "æble")
        val b = db.newConversation("rig", "m", "To"); db.addMessage(b, "user", "banan")
        val h = history()
        val late = CompletableDeferred<Map<Long, String>>()
        h.type("æble")
        val first = launch(start = CoroutineStart.UNDISPATCHED) { h.search { late.await() } }
        h.type("banan")
        assertEquals("nothing for the new words yet", ConversationHistory.SEARCHING to emptyList<String>(), h.emptyText to h.titles())
        h.type("æble") // A, B, A: the first read was for another moment
        late.complete(mapOf(b to "forældet"))
        first.join()
        assertNull(h.match(b))
        assertEquals(ConversationHistory.SEARCHING, h.emptyText)
        h.search { read(it) }
        assertEquals(listOf("Et"), h.titles())
        h.type("banan"); h.type("æble")
        assertEquals("a finished result for A is not taken up again either", emptyList<String>(), h.titles())
    }

    @Test
    fun aConversationDeletedWhileItIsReadDoesNotComeBack() = runBlocking {
        val a = db.newConversation("rig", "m", "Et"); db.addMessage(a, "user", "æble")
        val b = db.newConversation("rig", "m", "To"); db.addMessage(b, "user", "æble")
        val h = history()
        val late = CompletableDeferred<Unit>()
        h.type("æble")
        val reading = launch(start = CoroutineStart.UNDISPATCHED) { h.search { w -> read(w).also { late.await() } } }
        db.deleteConversation(a)
        h.remove(a)
        late.complete(Unit); reading.join()
        assertEquals(emptyList<String>(), h.titles())
        h.search { read(it) }
        assertEquals(listOf("To"), h.titles())
    }

    /** Rev. 3 of #2705: a list read before a delete and a rename, that arrives after them. */
    @Test
    fun aListReadBeforeALocalChangeIsNeverShown() = runBlocking {
        val a = db.newConversation("rig", "m", "Et")
        val b = db.newConversation("rig", "m", "To")
        val h = history()
        val reads = Channel<CompletableDeferred<List<ChatDb.ConvMeta>>>(Channel.UNLIMITED)
        val asked = mutableListOf<CompletableDeferred<List<ChatDb.ConvMeta>>>()
        val refreshing = launch(start = CoroutineStart.UNDISPATCHED) {
            h.refresh { CompletableDeferred<List<ChatDb.ConvMeta>>().also { asked.add(it); reads.send(it) }.await() }
        }
        val old = db.listConversations()
        db.deleteConversation(a); h.remove(a)
        db.renameConversation(b, "Nyt navn"); h.rename(b, "Nyt navn")
        assertEquals(listOf("Nyt navn"), h.titles())
        reads.receive().complete(old)
        reads.receive() // read again instead of shown
        assertEquals("the late list is dropped", listOf("Nyt navn"), h.titles())
        assertEquals(false, h.current)
        asked.last().complete(db.listConversations())
        refreshing.join()
        assertEquals(listOf("Nyt navn") to true, h.titles() to h.current)
        assertEquals(2, asked.size)
    }

    /** A list that cannot be read is said to be so, and is read again without a new change. */
    @Test
    fun aListThatCannotBeReadIsNotCalledEmptyOrComplete() = runBlocking {
        db.addMessage(db.newConversation("rig", "m", "Et"), "user", "æble")
        val h = history()
        h.type("banan"); h.search { read(it) }
        assertEquals("Ingen match på \"banan\"", h.emptyText)
        var n = 0
        h.refresh {
            if (n++ == 0) error("disk")
            if (n == 2) {
                assertEquals(ConversationHistory.LIST_FAILED to ConversationHistory.LIST_UNKNOWN, h.notice to h.emptyText)
                h.search { read(it) }
                assertEquals("also when the messages were read", ConversationHistory.LIST_UNKNOWN, h.emptyText)
                h.type("et")
                assertEquals("known titles still match", listOf("Et"), h.titles())
                h.type("banan")
            }
            db.listConversations()
        }
        assertEquals(2, n)
        assertNull(h.notice)
        h.search { read(it) }
        assertEquals("Ingen match på \"banan\"", h.emptyText)
        val unread = ConversationHistory(null, ChatDb.historyChanges, ChatDb.historyChanges.value, settleMs = 0, retryMs = 0)
        assertEquals(ConversationHistory.LIST_UNKNOWN to false, unread.emptyText to unread.current)
        unread.refresh { emptyList() }
        assertEquals("Ingen samtaler endnu", unread.emptyText)
    }

    /** Rev. 4 of #2705: the list keeps failing, and a sync replaces the words that were found. */
    @Test
    fun aChangeIsTakenInWhileTheListCannotBeRead() = runBlocking {
        fromRig(RemoteMessage(1, "assistant", "Tag færgen", "windows", m1))
        val h = history()
        val id = h.convos.single().id
        val watching = launch(start = CoroutineStart.UNDISPATCHED) { h.watch() }
        val gate = Channel<Unit>(Channel.UNLIMITED)
        val refreshing = launch(start = CoroutineStart.UNDISPATCHED) { h.refresh { gate.receive(); error("disk") } }
        gate.send(Unit)
        while (h.notice != ConversationHistory.LIST_FAILED) yield()
        h.type("færgen"); h.search { read(it) }
        assertEquals("Tag færgen", h.match(id))
        val before = h.seen
        fromRig(RemoteMessage(2, "assistant", "Tag toget", "windows", m1))
        while (h.seen == before) yield()
        assertNull("gone, though the list is still not read", h.match(id))
        assertEquals(ConversationHistory.LIST_FAILED to emptyList<String>(), h.notice to h.titles())
        h.search { read(it) }
        assertNull(h.match(id))
        h.type("toget"); h.search { read(it) }
        assertEquals("the new words are found meanwhile", "Tag toget", h.match(id))
        refreshing.cancel(); watching.cancel()
    }

    /** A write that lands beside a reading, before the watch has told of it: neither result is used. */
    @Test
    fun aReadingThatAWriteOvertookIsNotUsed() = runBlocking {
        fromRig(RemoteMessage(1, "assistant", "Tag færgen", "windows", m1))
        val h = history()
        h.type("færgen")
        h.search { w -> read(w).also { fromRig(RemoteMessage(2, "assistant", "Tag toget", "windows", m1)) } }
        assertNull(h.match(h.convos.single().id))
        assertEquals(ConversationHistory.SEARCHING, h.emptyText)
        // The list too, with a write no one on the screen made, and with the next reading failing:
        // what was overtaken is not left standing as the known list.
        var n = 0
        h.type("")
        val gone = db.newConversation("rig", "m", "Væk")
        h.refresh {
            when (n++) {
                0 -> db.listConversations().also { db.deleteConversation(gone); db.newConversation("rig", "m", "Ny") }
                1 -> error("disk")
                else -> {
                    assertEquals(listOf("Ferie") to ConversationHistory.LIST_FAILED, h.titles() to h.notice)
                    db.listConversations()
                }
            }
        }
        assertEquals("read again", 3, n)
        assertEquals(setOf("Ferie", "Ny"), h.titles().toSet())
        assertEquals(ChatDb.historyChanges.value, h.seen)
    }

    /** Every write to the history is told, by any instance: what each one changes, a new count follows. */
    @Test
    fun everyWriteToTheHistoryIsTold() {
        fun told(what: String, write: () -> Unit) {
            val before = ChatDb.historyChanges.value
            write()
            assertTrue(what, ChatDb.historyChanges.value > before)
        }
        var id = 0L
        told("new") { id = db.newConversation("rig", "m", "Et") }
        told("message") { db.addMessage(id, "user", "Hej") }
        told("line") { db.saveLine(id, "Svar", emptyList()) }
        told("reply") { db.addReplyAndNote(id, "Svar", emptyList(), null, false, "Note") }
        val reply = "cccccccc-0000-4000-8000-0000000000aa"
        val by = dk.ternedal.modelrig.logic.CloudAnswer("gpt", fallback = false)
        db.addReplyAndNote(id, "Fra cloud", emptyList(), reply, false, null, by)
        told("the rig has the cloud's answer") { db.cloudReplyIsOnRig(id, reply, "Fra cloud", by) }
        told("voice") { db.addCompletedVoiceTurn(id, "Hej", "Svar") }
        told("rename") { db.renameConversation(id, "To") }
        told("page") { fromRig(RemoteMessage(1, "assistant", "Tag færgen", "windows", m1)) }
        told("marked by the sync") { assertTrue(db.syncLocal().markRigDeleted(ref, "rig-a")) }
        assertTrue(db.bindRig(id, "rig-a"))
        val job = MediaJobRef("j" + "0".repeat(31), MediaJobRef.Kind.IMAGE)
        told("restored media") { assertEquals(listOf(job), db.addMissingMediaJobs(id, listOf(RecentMediaJob(job, db.conversationRef(id))))) }
        told("marked by a turn") { assertTrue(db.markRigDeleted(id, "rig-a")) }
        told("removed, as the rig said") { assertTrue(id in db.removeDeletedOnRig()) }
        // After every pull, mostly with nothing to do: the open history is not searched again for it.
        val quiet = ChatDb.historyChanges.value
        assertEquals(emptyList<Long>(), db.removeDeletedOnRig())
        assertEquals("nothing was marked, so nothing was written", quiet, ChatDb.historyChanges.value)
        id = db.newConversation("rig", "m", "Fire")
        told("another instance") { ChatDb(context).use { it.renameConversation(id, "Tre") } }
        val empty = db.newConversation("rig", "m", "Tom")
        told("empty") { assertTrue(db.deleteConversationIfEmpty(empty)) }
        told("delete") { db.deleteConversation(id) }
    }

    @Test
    fun aFailedReadIsNeverNoMatch() {
        db.addMessage(db.newConversation("rig", "m", "Ferie"), "user", "æble")
        val h = history()
        h.type("æble")
        runBlocking { h.search { error("disk") } }
        assertEquals("Ingen titel matcher \"æble\"" to ConversationHistory.FAILED, h.emptyText to h.notice)
        h.type("ferie")
        assertNull("not for the new words", h.notice)
        assertEquals("titles match at once", listOf("Ferie"), h.titles())
        h.type("")
        assertNull(h.notice)
    }

    @Test
    fun theReadStopsBetweenRowsAndTakesWordsLiterally() {
        val a = db.newConversation("rig", "m", "Et"); db.addMessage(a, "user", "Sejler Ærøfærgen?"); db.addMessage(a, "assistant", "Ærøfærgen sejler kl. 8")
        val b = db.newConversation("rig", "m", "To"); db.addMessage(b, "assistant", "100 % dækning", provisional = true)
        assertEquals("the newest match", mapOf(a to "Ærøfærgen sejler kl. 8"), read("ærøfærgen"))
        assertEquals(setOf(b), read("100 %").keys)
        assertEquals("no wildcards", emptySet<Long>(), read("1_0").keys + read("sejler%kl").keys)
        assertEquals("this phone's own line is not said", emptySet<Long>(), read("afbrudt").keys)
        var rows = 0
        assertEquals("stopped after one row", setOf(b), db.searchMessages(stop = { rows++ == 1 }) { it }.keys)
    }
}
