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

    /**
     * P2.1 on #2680: a reply cut off after only spaces or an emoji. On screen, saved, reopened,
     * shared and in the next turn's history it is the same thing: a turn that failed.
     */
    @Test
    fun aCutOffReplyThatSaysNothingIsAFailedTurnEverywhere() {
        val clean = { t: String -> t.replace("\uD83D\uDE42", "").trim() }
        val u = "dddddddd-0000-4000-8000-000000000001"
        for (raw in listOf("", " ", "\n\n", "\uD83D\uDE42", " \uD83D\uDE42 ")) {
            val end = InterruptedReply.ending(raw, failure = true, clean = clean)
            assertEquals("<$raw>", InterruptedReply.Ending("", interrupted = false, failed = true), end)
            // As send and retry save: only a finished or interrupted reply that is worth it.
            val id = db.newConversation("rig", "qwen", "t")
            db.addMessage(id, "user", "Hej", clientId = u)
            val saved = end.interrupted && dk.ternedal.modelrig.ui.chat.MediaTurnJobs.worthSaving(end.text, emptyList())
            db.addReplyAndNote(id, if (saved) end.text else null, emptyList(), null, true, null)
            assertEquals("shared and exported", listOf("user" to "Hej"), db.loadMessages(id))
            val reopened = shown(id)
            assertEquals("reopened: the question, and the offer to retry", listOf(false, true), reopened.map { it.error })
            assertEquals("the next turn's history", listOf("Hej"), reopened.filter { !it.error }.map { it.text })
        }
        assertEquals(InterruptedReply.Ending("Halvt", interrupted = true, failed = false), InterruptedReply.ending("Halvt \uD83D\uDE42", true, clean))
        // A finished turn is never a failure here, whatever it says.
        assertEquals(InterruptedReply.Ending("", interrupted = false, failed = false), InterruptedReply.ending("\uD83D\uDE42", false, clean))
    }

    /** A stop is the user's own act; everything else keeps its own sentence. */
    @Test
    fun aStopBeforeTheFirstWordIsNoLostConnection() {
        val other = { e: Throwable -> "fejl: ${e.message}" }
        val stop = dk.ternedal.modelrig.logic.RecordedRigTurn.Stop()
        val cancelled = java.io.IOException("Canceled")
        assertEquals("nothing was stopped", "fejl: Canceled", InterruptedReply.failedText(stop.stopped, cancelled, other))
        stop.stop()
        val thrown = runCatching { stop.check() }.exceptionOrNull()!!
        for (e in listOf(cancelled, thrown, java.net.SocketException("Socket closed"), java.net.SocketTimeoutException("x"))) {
            assertEquals("$e", InterruptedReply.STOPPED, InterruptedReply.failedText(stop.stopped, e, other))
        }
        val gone = dk.ternedal.modelrig.net.ConversationGoneException()
        assertEquals("the rig did answer", "fejl: ${gone.message}", InterruptedReply.failedText(stop.stopped, gone, other))
    }

    /** The screen: both endings keep the line beside the text, and the bubble shows the two together. */
    @Test
    fun theChatScreenNeverPutsTheLineInTheText() {
        val lines = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readLines().map { it.trim() }
        assertTrue("no line writes it into a text", lines.none { "[afbrudt]" in it && "_[" in it })
        for (line in listOf(
            "val ending = dk.ternedal.modelrig.logic.InterruptedReply.ending(raw, failure = err != null, clean = ::stripEmojis)",
            "val cancelled = ending.interrupted", "val finalText = ending.text",
            "ending.failed -> cur.copy(streaming = false, error = true, text = dk.ternedal.modelrig.logic.InterruptedReply.failedText(turnStop.stopped, err!!) { friendlyError(it) })",
        )) assertEquals("send and retry: $line", 2, lines.count { it == line })
        assertEquals(2, lines.count { it == "else -> cur.copy(streaming = false, text = finalText, note = dk.ternedal.modelrig.logic.InterruptedReply.NOTE)" })
        val drawn = lines.indexOf("itemsIndexed(messages) { i, saved ->")
        assertEquals("val m = if (saved.note == null) saved else saved.copy(text = dk.ternedal.modelrig.logic.InterruptedReply.shown(saved.text, saved.note))",
            lines.drop(drawn + 1).first { !it.startsWith("//") })
        assertTrue(lines.any { it.endsWith("error = r.error, note = r.note),") })
    }
}
