package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationGoneException
import dk.ternedal.modelrig.net.ConversationTurnRefusedException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Codex review 6428979906 on #2643: a voice turn that learns of a deletion marks it, as text turns do. */
class ConfirmedDeletionTest {
    private val ref = "aaaaaaaa-0000-4000-8000-000000000001"

    @Test
    fun onlyTheRigsOwnConfirmedDeletionIsMarked() {
        val confirmed = mutableListOf<String>()
        val marked = mutableListOf<String>()
        fun run(err: Throwable?, ref: String? = this.ref, key: String? = "rig-a", confirm: Boolean = true) =
            ConfirmedDeletion.mark(err, ref, key, { confirmed += it; confirm }, { marked += it; true })
        assertTrue(run(ConversationGoneException(fromRig = true)))
        assertEquals(listOf(ref), confirmed)
        assertEquals(listOf("rig-a"), marked)
        // Not confirmed by the authority's own read: not marked.
        assertFalse(run(ConversationGoneException(fromRig = true), confirm = false))
        assertEquals(1, marked.size)
        // A local refusal, another error, no error, no reference or no rig key: nothing asked.
        val asked = confirmed.size
        assertFalse(run(ConversationGoneException(fromRig = false)))
        assertFalse(run(ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)))
        assertFalse(run(IllegalStateException("x")))
        assertFalse(run(null))
        assertFalse(run(ConversationGoneException(fromRig = true), ref = null))
        assertFalse(run(ConversationGoneException(fromRig = true), key = null))
        assertEquals("no confirmation asked", asked, confirmed.size)
    }

    /** The voice turn's catch: the helper with the authority's read and the local mark. */
    @Test
    fun theVoiceTurnMarksAConfirmedDeletion() {
        val ui = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val start = ui.indexOf("if (!playbackStop.get()) voiceError = safeErrorText(e, \"stemme-fejl\")")
        assertTrue(start > 0)
        val block = ui.substring(start, ui.indexOf("} finally {", start))
        assertTrue(block.contains("dk.ternedal.modelrig.logic.ConfirmedDeletion.mark("))
        assertTrue(block.contains("confirm = { ref -> dk.ternedal.modelrig.net.ConversationClient(voiceBaseAtStart, voiceTokenAtStart).confirmGone(ref) },"))
        assertTrue(block.contains("mark = { key -> db.markRigDeleted(goneConv, key) },"))
        assertTrue(block.contains("if (marked && convId == goneConv) rigDeleted = true"))
        assertTrue(block.contains("withContext(kotlinx.coroutines.NonCancellable + Dispatchers.IO)"))
    }
}
