package dk.ternedal.modelrig.data

import android.content.Context
import dk.ternedal.modelrig.logic.ToolConfirmationPolicy
import dk.ternedal.modelrig.net.MediaJobRef
import dk.ternedal.modelrig.net.MediaRefusal
import dk.ternedal.modelrig.net.RigRefusal
import dk.ternedal.modelrig.net.RigRefusalText
import dk.ternedal.modelrig.net.ToolTurn
import dk.ternedal.modelrig.ui.chat.MediaRefusalNotice
import dk.ternedal.modelrig.ui.chat.TurnNotices
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/**
 * #2586 review (P2): a refused follow-up is still in the conversation after it is closed
 * and opened again.
 *
 * The rig refused a later model call of a turn that had already queued work. The job is saved
 * with the turn; the refusal was only a notice beside the bubble and was gone on reload, so a
 * reopened conversation showed the work and not the security decision that followed it.
 *
 * The chat screen saves the bubble's text. The refusal is now part of that text
 * ([TurnNotices.answerText]); after a confirm it is one of the policy's notices, which the
 * policy saves as a line of its own. Both go through the real database here: written, the
 * database closed and opened again, and read the way a reopened conversation is.
 * Real SQLite under Robolectric, as [MediaJobsPersistenceTest].
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class RefusedFollowUpPersistenceTest {
    private lateinit var context: Context
    private lateinit var chatDb: ChatDb
    private val job = MediaJobRef("0123456789abcdef0123456789abcdef", MediaJobRef.Kind.IMAGE)
    private val answer = "Billedet er på vej — det vises her, når det er færdigt."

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

    private fun reopen() {
        chatDb.close()
        chatDb = ChatDb(context)
    }

    private fun count(text: String, part: String) = Regex(Regex.escape(part)).findAll(text).count()

    @Test
    fun anOrdinaryTurnKeepsItsRefusalAcrossAReload() {
        val turn = ToolTurn("answered", answer, "image_generate", null, null, 0,
            mediaJobs = listOf(job), refusal = RigRefusal.EGRESS_LOCK)
        val conv = chatDb.newConversation("rig", "local", "billede")
        chatDb.addMessage(conv, "user", "lav et billede af en sø og fortæl om den")
        // What the chat screen does: the words go to the bubble, the bubble's text is saved.
        chatDb.addMessage(conv, "assistant", TurnNotices.answerText(turn), turn.mediaJobs)

        reopen()
        val row = chatDb.loadMessagesWithMedia(conv).last()
        assertEquals("assistant", row.role)
        assertEquals(answer + "\n\n" + RigRefusalText.EGRESS_LOCK_FOLLOW_UP, row.content)
        assertEquals("once, not duplicated", 1, count(row.content, RigRefusalText.EGRESS_LOCK_FOLLOW_UP))
        assertEquals("the answer is not duplicated either", 1, count(row.content, answer))
        assertEquals("the job is still the conversation's", listOf(job), row.mediaJobs)
        assertEquals("the text-only view carries it too", "assistant" to row.content, chatDb.loadMessages(conv).last())
    }

    @Test
    fun anOrdinaryTurnWithoutARefusalIsSavedExactlyAsBefore() {
        val turn = ToolTurn("answered", answer, "image_generate", null, null, 0, mediaJobs = listOf(job))
        val conv = chatDb.newConversation("rig", "local", "billede")
        chatDb.addMessage(conv, "assistant", TurnNotices.answerText(turn), turn.mediaJobs)
        reopen()
        assertEquals(answer, chatDb.loadMessagesWithMedia(conv).last().content)
    }

    @Test
    fun theAnswerToAConfirmKeepsItsRefusalAcrossAReload() = kotlinx.coroutines.runBlocking {
        val conv = chatDb.newConversation("rig", "local", "timer")
        chatDb.addMessage(conv, "user", "sæt en timer på fem minutter og fortæl en vittighed")
        val next = ToolTurn("executed", "Timeren er sendt til enheden.", "set_timer", null, null, 0,
            refusal = RigRefusal.EGRESS_LOCK)
        val shown = mutableListOf<String>()
        ToolConfirmationPolicy.apply(
            cid = "c1", ownerConv = conv, next = next, error = null, carried = emptyList(),
            // What the chat screen passes: its own lines plus the refused follow-up.
            notices = listOfNotNull(TurnNotices.followUp(next)),
            host = object : ToolConfirmationPolicy.Host {
                override fun currentConv() = conv
                override fun currentCardId() = "c1"
                override fun show(text: String, media: List<MediaJobRef>) { shown.add(text) }
                override fun setCard(card: ToolTurn?) {}
                override fun setCardError(text: String) {}
                override suspend fun persist(conv: Long, lines: List<ToolConfirmationPolicy.Line>) {
                    lines.forEach { chatDb.saveLine(conv, it.text, it.media, it.replyId) }
                }
            },
        )
        assertEquals(listOf("Timeren er sendt til enheden.", RigRefusalText.EGRESS_LOCK_FOLLOW_UP), shown)

        reopen()
        val saved = chatDb.loadMessages(conv).filter { it.first == "assistant" }.map { it.second }
        assertEquals("what was shown is what a reopened conversation holds", shown, saved)
        assertFalse(saved.joinToString("\n").contains("Intet blev sendt"))
    }

    // ---- #2419 (review 6381593377 on #2612): a media refusal after an approval ----------------

    private val noteReceipt = "Noten er gemt. Billedet kunne ikke laves."
    private val refusedOnly = ToolTurn(
        "executed", noteReceipt, "note_append", null, null, 0,
        mediaRefusals = listOf(MediaRefusal(MediaJobRef.Kind.IMAGE, "backend_unavailable")),
    )

    private suspend fun confirm(conv: Long, onScreen: Long, next: ToolTurn, carried: List<MediaJobRef>): List<String> {
        val shown = mutableListOf<String>()
        ToolConfirmationPolicy.apply(
            cid = "c1", ownerConv = conv, next = next, error = null, carried = carried,
            // What the chat screen passes (no timer here).
            notices = TurnNotices.afterConfirmation(next),
            host = object : ToolConfirmationPolicy.Host {
                override fun currentConv() = onScreen
                override fun currentCardId() = if (onScreen == conv) "c1" else null
                override fun show(text: String, media: List<MediaJobRef>) { shown.add(text) }
                override fun setCard(card: ToolTurn?) {}
                override fun setCardError(text: String) {}
                override suspend fun persist(conv: Long, lines: List<ToolConfirmationPolicy.Line>) {
                    lines.forEach { chatDb.saveLine(conv, it.text, it.media, it.replyId) }
                }
            },
        )
        return shown
    }

    @Test
    fun aMediaRefusalAfterAnApprovalIsShownWithItsCodeAndSaved() = kotlinx.coroutines.runBlocking {
        val conv = chatDb.newConversation("rig", "local", "note")
        val shown = confirm(conv, onScreen = conv, next = refusedOnly, carried = emptyList())
        val notice = MediaRefusalNotice.text(refusedOnly.mediaRefusals, 0)!!
        assertTrue(notice, notice.endsWith("(backend_unavailable)"))
        assertEquals(listOf(noteReceipt, notice), shown)
        reopen()
        assertEquals(listOf(noteReceipt, notice), chatDb.loadMessages(conv).filter { it.first == "assistant" }.map { it.second })
    }

    @Test
    fun aMediaRefusalAfterAnApprovalFollowsItsConversationWhenTheUserNavigatedAway() = kotlinx.coroutines.runBlocking {
        val conv = chatDb.newConversation("rig", "local", "note")
        val other = chatDb.newConversation("rig", "local", "andet")
        val shown = confirm(conv, onScreen = other, next = refusedOnly, carried = emptyList())
        assertTrue("nothing is shown in another conversation", shown.isEmpty())
        reopen()
        val notice = MediaRefusalNotice.text(refusedOnly.mediaRefusals, 0)!!
        assertEquals(listOf(noteReceipt, notice), chatDb.loadMessages(conv).filter { it.first == "assistant" }.map { it.second })
        assertTrue(chatDb.loadMessages(other).none { it.first == "assistant" })
    }

    @Test
    fun noRefusalOrAJobInTheSameAnswerMeansNoMediaLine() = kotlinx.coroutines.runBlocking {
        val plain = ToolTurn("executed", "Noten er gemt.", "note_append", null, null, 0)
        assertTrue(TurnNotices.afterConfirmation(plain).isEmpty())
        // A job queued in this answer: its bubble is the answer, as on the ordinary send.
        val withJob = refusedOnly.copy(mediaJobs = listOf(job))
        assertTrue(TurnNotices.afterConfirmation(withJob).isEmpty())
        val conv = chatDb.newConversation("rig", "local", "note")
        assertEquals(listOf(noteReceipt), confirm(conv, onScreen = conv, next = withJob, carried = listOf(job)))
    }

    @Test
    fun aPictureMadeBeforeTheApprovalDoesNotHideALaterRefusal() = kotlinx.coroutines.runBlocking {
        // Review 6386145670: the card's own references are emptied once saved, and an earlier
        // picture must not hide a refused clip after the approval.
        val clipRefused = refusedOnly.copy(
            answer = "Noten er gemt. Klippet kunne ikke laves.",
            mediaRefusals = listOf(MediaRefusal(MediaJobRef.Kind.VIDEO, "backend_unavailable")),
        )
        val conv = chatDb.newConversation("rig", "local", "note")
        // The picture queued before the card rides in `carried`; the answer has no job of its own.
        val shown = confirm(conv, onScreen = conv, next = clipRefused, carried = listOf(job))
        val notice = MediaRefusalNotice.text(clipRefused.mediaRefusals, 0)!!
        assertTrue(notice, notice.contains("videoen") && notice.endsWith("(backend_unavailable)"))
        assertEquals(listOf("Noten er gemt. Klippet kunne ikke laves.", notice), shown)
    }

    @Test
    fun theMediaLineComesBeforeARefusedFollowUp() {
        val both = refusedOnly.copy(refusal = RigRefusal.EGRESS_LOCK)
        val lines = TurnNotices.afterConfirmation(both)
        assertEquals(2, lines.size)
        assertTrue(lines[0], lines[0].endsWith("(backend_unavailable)"))
        assertEquals(RigRefusalText.EGRESS_LOCK_FOLLOW_UP, lines[1])
        assertTrue(TurnNotices.afterConfirmation(null).isEmpty())
    }
}
