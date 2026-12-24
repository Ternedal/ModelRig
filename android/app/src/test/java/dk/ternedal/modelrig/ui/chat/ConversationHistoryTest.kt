package dk.ternedal.modelrig.ui.chat

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.logic.ConversationSearch
import dk.ternedal.modelrig.net.ConversationClient.RemoteConversation
import dk.ternedal.modelrig.net.ConversationClient.RemoteMessage
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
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
    private fun history() = ConversationHistory(db.listConversations(), settleMs = 0)

    @Test
    fun aSyncTakesTheOldHitAwayAtOnce() {
        fromRig(RemoteMessage(1, "assistant", "Tag færgen", "windows", m1))
        val h = history()
        h.type("færgen"); h.searchNow()
        assertEquals("Tag færgen", h.match(h.convos.single().id))
        fromRig(RemoteMessage(2, "assistant", "Tag toget", "windows", m1))
        h.show(h.convos) // an equal list: the metadata need not differ
        assertNull("the replaced words are not shown", h.match(h.convos.single().id))
        assertEquals(emptyList<String>(), h.titles())
        assertEquals("not known yet", ConversationHistory.SEARCHING, h.emptyText)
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
        h.messagesChanged()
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
        h.show(h.convos.filterNot { it.id == a })
        late.complete(Unit); reading.join()
        assertEquals(emptyList<String>(), h.titles())
        h.search { read(it) }
        assertEquals(listOf("To"), h.titles())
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
