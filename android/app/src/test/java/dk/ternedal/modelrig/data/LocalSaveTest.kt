package dk.ternedal.modelrig.data

import android.content.Context
import dk.ternedal.modelrig.logic.InterruptedReply
import dk.ternedal.modelrig.logic.LocalSave
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/** A reply the phone could not store says so and never ends the turn (parity with #2663 P2.2 and #2679). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class LocalSaveTest {
    private lateinit var context: Context
    private lateinit var db: ChatDb

    @Before
    fun setUp() {
        context = RuntimeEnvironment.getApplication()
        context.deleteDatabase("modelrig.db")
        db = ChatDb(context)
    }

    @After
    fun tearDown() {
        db.close()
        context.deleteDatabase("modelrig.db")
    }

    private fun save(id: Long) = LocalSave.attempt({ db.takesMessages(id) }) {
        db.addReplyAndNote(id, "Svar", emptyList(), null, false, null)
    }

    @Test
    fun aStoredReplyHasNoLineAndARefusedOneSaysWhy() {
        val open = db.newConversation("rig", "m", "Åben")
        assertNull(save(open))
        assertEquals(listOf("Svar"), db.loadMessagesWithMedia(open).map { it.content })

        val deleted = db.newConversation("rig", "m", "Slettet på riggen")
        assertTrue(db.bindRig(deleted, "rig-a"))
        assertTrue(db.markRigDeleted(deleted, "rig-a"))
        assertEquals(LocalSave.READ_ONLY, save(deleted))
        assertEquals("gone here", LocalSave.READ_ONLY, save(987654L))
    }

    /** The database refuses the row (insert answers -1), or throws: the write failed, not the conversation. */
    @Test
    fun aFailedWriteIsNotCalledADeletedConversation() {
        val open = db.newConversation("rig", "m", "Åben")
        db.writableDatabase.execSQL("CREATE TRIGGER full BEFORE INSERT ON message BEGIN SELECT RAISE(ABORT, 'full'); END")
        assertEquals(LocalSave.NOT_WRITTEN, save(open))
        db.writableDatabase.execSQL("DROP TABLE message")
        assertEquals(LocalSave.NOT_WRITTEN, save(open))
        assertEquals(LocalSave.NOT_WRITTEN, LocalSave.attempt({ true }) { throw android.database.sqlite.SQLiteFullException() })
        assertEquals("unreadable", LocalSave.NOT_WRITTEN, LocalSave.attempt({ throw android.database.sqlite.SQLiteDiskIOException() }) { false })
    }

    @Test
    fun theLineFollowsTheInterruptedOne() {
        assertEquals("_[ikke gemt på telefonen: x]_", LocalSave.note(null, "x"))
        assertEquals("_[afbrudt]_\n\n_[ikke gemt på telefonen: x]_", LocalSave.note(InterruptedReply.NOTE, "x"))
    }

    /** Only the very message is marked: after a switch away and back, an equal row is another one. */
    @Test
    fun onlyTheMessageItselfIsMarked() {
        data class M(val text: String, val note: String? = null)
        val mine = M("Svar")
        val list = mutableListOf(M("Svar"), mine)
        LocalSave.mark(list, mine) { it.copy(note = "n") }
        assertEquals(listOf(M("Svar"), M("Svar", "n")), list)
        val reopened = mutableListOf(M("Svar"))
        LocalSave.mark(reopened, mine) { it.copy(note = "n") }
        LocalSave.mark(reopened, null) { it.copy(note = "n") }
        assertEquals(listOf(M("Svar")), reopened)
    }

    /** The screen: every save of an assistant line goes through [LocalSave.attempt], and its answer is shown. */
    @Test
    fun theChatScreenChecksEverySave() {
        val lines = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readLines().map { it.trim() }.filter { !it.startsWith("//") }
        val saves = lines.indices.filter { "db.addReplyAndNote(" in lines[it] || Regex("""db\.addMessage\(\w+, "assistant"""").containsMatchIn(lines[it]) }
        assertEquals(5, saves.size)
        for (at in saves) assertTrue(
            "unchecked: ${lines[at]}",
            "LocalSave.attempt(" in lines[at] || "LocalSave.attempt(" in lines[at - 1] || lines[at].startsWith("store(conv, text) {"),
        )
        assertEquals(1, lines.count { it == "if (notSaved != null && shown()) messages.getOrNull(idx)?.let { messages[idx] = it.copy(note = dk.ternedal.modelrig.logic.LocalSave.note(it.note, notSaved)) }" })
        assertEquals(1, lines.count { it == "if (notSaved != null && shown()) messages.getOrNull(i)?.let { messages[i] = it.copy(note = dk.ternedal.modelrig.logic.LocalSave.note(it.note, notSaved)) }" })
        val store = lines.indexOfFirst { it.startsWith("private suspend fun store(") }
        assertTrue(lines[store + 2].endsWith("LocalSave.attempt({ db.takesMessages(conv) }, save) } ?: return"))
        assertTrue(lines[store + 3].startsWith("dk.ternedal.modelrig.logic.LocalSave.mark(messages, line)"))
        // The expiry line is saved in the screen's scope: the card's own effect ends with the card.
        val expiry = lines.indexOfFirst { "db.addMessage(id, \"assistant\", expired" in it }
        assertTrue(lines.subList(expiry - 4, expiry).any { it == "scope.launch {" })
        assertTrue("?.let { why ->" in lines[expiry + 1])
    }
}
