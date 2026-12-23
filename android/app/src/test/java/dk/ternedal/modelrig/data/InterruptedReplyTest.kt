package dk.ternedal.modelrig.data

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.logic.InterruptedReply
import dk.ternedal.modelrig.logic.ReopenRetry
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** P2.2 of the review of #2668, on Android: the line under an interrupted reply is shown, never history. */
@RunWith(RobolectricTestRunner::class)
class InterruptedReplyTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private lateinit var db: ChatDb

    @Before fun open() { context.deleteDatabase("modelrig.db"); db = ChatDb(context) }
    @After fun close() { db.close(); context.deleteDatabase("modelrig.db") }

    private fun shown(id: Long) = ReopenRetry.restore(db.loadMessagesWithMedia(id), busy = false, rigDeleted = false) { it }

    @Test
    fun aReopenedReplyIsSplitByHowItWasSavedNeverByWhatItSays() {
        val id = db.newConversation("rig", "qwen", "t")
        val legit = "Linjen ser sådan ud:\n\n_[afbrudt]_"
        db.addMessage(id, "user", legit)
        db.addMessage(id, "assistant", "Halvt svar", provisional = true)
        db.addMessage(id, "assistant", legit, provisional = true)
        db.addMessage(id, "assistant", "Gammelt svar\n\n_[afbrudt]_")
        db.addMessage(id, "assistant", legit)
        // As an earlier version saved it.
        db.writableDatabase.execSQL("UPDATE message SET provisional=1 WHERE content LIKE 'Gammelt svar%'")
        assertEquals(listOf(legit, "Halvt svar", legit, "Gammelt svar", legit), shown(id).map { it.text })
        val note = InterruptedReply.NOTE
        assertEquals(listOf(null, note, note, note, null), shown(id).map { it.note })
        // Shared, exported and compared at import as before: the text with its line.
        assertEquals(
            listOf(legit, "Halvt svar\n\n_[afbrudt]_", "$legit\n\n_[afbrudt]_", "Gammelt svar\n\n_[afbrudt]_", legit),
            db.loadMessages(id).map { it.second },
        )
    }

    /** The screen: both endings keep the line beside the text, and the bubble shows the two together. */
    @Test
    fun theChatScreenNeverPutsTheLineInTheText() {
        val lines = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readLines().map { it.trim() }
        assertTrue("no line writes it into a text", lines.none { "[afbrudt]" in it && "_[" in it })
        assertEquals(2, lines.count { it == "val finalText = if (err == null || cancelled) stripEmojis(raw) else \"\"" })
        assertEquals(2, lines.count { it == "else -> cur.copy(streaming = false, text = finalText, note = dk.ternedal.modelrig.logic.InterruptedReply.NOTE)" })
        val drawn = lines.indexOf("itemsIndexed(messages) { i, saved ->")
        assertEquals("val m = if (saved.note == null) saved else saved.copy(text = dk.ternedal.modelrig.logic.InterruptedReply.shown(saved.text, saved.note))",
            lines.drop(drawn + 1).first { !it.startsWith("//") })
        assertTrue(lines.any { it.endsWith("error = r.error, note = r.note),") })
    }
}
