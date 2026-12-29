package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.logic.ToolConfirmationPolicy.Failure
import dk.ternedal.modelrig.net.ModelRigClientException
import dk.ternedal.modelrig.net.ModelRigException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import dk.ternedal.modelrig.net.MediaJobRef
import dk.ternedal.modelrig.net.ToolTurn
import java.io.File
import java.io.IOException

/** Android write-confirmation card: same authority rules as desktop #2524. */
class ToolConfirmationPolicyTest {

    private fun confirmFailure(status: Int) = ModelRigException("confirm failed ($status)", status = status)

    @Test
    fun classifiesByStatusNotMessage() {
        assertEquals(Failure.EXPIRED, ToolConfirmationPolicy.classify(confirmFailure(410)))
        assertEquals(Failure.NO_LONGER_ACTIVE, ToolConfirmationPolicy.classify(confirmFailure(409)))
        assertEquals(Failure.NO_LONGER_ACTIVE, ToolConfirmationPolicy.classify(confirmFailure(400)))
        assertEquals(Failure.RETRYABLE, ToolConfirmationPolicy.classify(confirmFailure(502)))
        assertEquals(Failure.RETRYABLE, ToolConfirmationPolicy.classify(IOException("reset")))
        // "410" in a message without a status is not evidence of expiry.
        assertEquals(Failure.RETRYABLE, ToolConfirmationPolicy.classify(ModelRigException("confirm failed (410)")))
        assertEquals(Failure.RETRYABLE, ToolConfirmationPolicy.classify(RuntimeException("HTTP 410")))
        assertTrue(confirmFailure(410) is ModelRigClientException)
    }

    @Test
    fun retryableKeepsCardWithoutResolvingIt() {
        val o = ToolConfirmationPolicy.outcome(Failure.RETRYABLE)
        assertTrue(o.keepCard)
        assertNull(o.assistantText)
        assertTrue(o.cardError!!.contains("Prøv igen"))
    }

    @Test
    fun expiredSaysNotExecuted() {
        val o = ToolConfirmationPolicy.outcome(Failure.EXPIRED)
        assertFalse(o.keepCard)
        assertTrue(o.assistantText!!.contains("ikke udført"))
    }

    @Test
    fun noLongerActiveNeverClaimsAnOutcome() {
        val o = ToolConfirmationPolicy.outcome(Failure.NO_LONGER_ACTIVE)
        assertFalse(o.keepCard)
        val t = o.assistantText!!
        assertTrue(t.contains("kan ikke bekræftes"))
        listOf("ikke udført", "blev udført", "afvist", "stoppet").forEach {
            assertFalse("'$t' claims '$it'", t.lowercase().contains(it))
        }
    }

    /** Lost answer, then the retry gets 409: card kept, then resolved as unknown -- never "not executed". */
    @Test
    fun lostResponseThenConflictEndsUnknown() {
        val first = ToolConfirmationPolicy.outcome(ToolConfirmationPolicy.classify(IOException("timeout")))
        assertTrue(first.keepCard)
        // The decision was sent: the local countdown may no longer resolve the card.
        assertFalse(ToolConfirmationPolicy.localExpiryMayResolve(decisionSent = true, inFlight = false))
        val second = ToolConfirmationPolicy.outcome(ToolConfirmationPolicy.classify(confirmFailure(409)))
        assertFalse(second.keepCard)
        assertEquals(ToolConfirmationPolicy.NO_LONGER_ACTIVE_TEXT, second.assistantText)
    }

    @Test
    fun localExpiryOnlyWhenNothingWasSent() {
        assertTrue(ToolConfirmationPolicy.localExpiryMayResolve(decisionSent = false, inFlight = false))
        assertFalse(ToolConfirmationPolicy.localExpiryMayResolve(decisionSent = false, inFlight = true))
        assertFalse(ToolConfirmationPolicy.localExpiryMayResolve(decisionSent = true, inFlight = false))
        assertFalse(ToolConfirmationPolicy.localExpiryMayResolve(decisionSent = true, inFlight = true))
    }

    @Test
    fun openCardBlocksNewTurn() {
        assertFalse(ToolConfirmationPolicy.newTurnEnabled(hasPendingCard = true))
        assertTrue(ToolConfirmationPolicy.newTurnEnabled(hasPendingCard = false))
    }

    /** The card in AppUi.kt uses the policy, not ad-hoc message parsing. */
    @Test
    fun appUiWiresThePolicy() {
        val src = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val start = src.indexOf("val decide: (Boolean) -> Unit")
        assertTrue("decide lambda not found", start >= 0)
        val decide = src.substring(start, src.indexOf("// Symmetric on purpose.", start))
        assertTrue(decide.contains("ToolConfirmationPolicy.apply("))
        assertTrue("persist to the proposing conversation", decide.contains("ownerConv = ownerConv"))
        assertFalse("no message-text status parsing", decide.contains("contains(\"410\")"))
        assertFalse("no persisting to whatever conversation is open now", decide.contains("convId?.let"))
        assertTrue(src.contains("ToolConfirmationPolicy.localExpiryMayResolve("))
        assertTrue(Regex("""sendEnabled = [^\n]*\n?[^\n]*ToolConfirmationPolicy\.newTurnEnabled\(pendingTool != null\)""").containsMatchIn(src))
        assertTrue(src.contains("status = resp.code") || File("src/main/java/dk/ternedal/modelrig/net/ModelRigClient.kt").readText().contains("status = resp.code"))
    }

    // ---- result of a decision (#2525 review P2.1/P2.2) -------------------

    @Test
    fun resultMapsAnswersAndFailures() {
        assertEquals(ToolConfirmationPolicy.Result.Resolved("Gjort."),
            ToolConfirmationPolicy.result("Gjort.", "done", null, cardStillShown = true))
        assertEquals(ToolConfirmationPolicy.Result.NextCard(showCard = true),
            ToolConfirmationPolicy.result(null, "confirmation_required", null, cardStillShown = true))
        assertTrue(ToolConfirmationPolicy.result(null, null, IOException("x"), true) is ToolConfirmationPolicy.Result.Retry)
        assertEquals(ToolConfirmationPolicy.Result.Resolved(ToolConfirmationPolicy.EXPIRED_TEXT),
            ToolConfirmationPolicy.result(null, null, confirmFailure(410), true))
        assertEquals(ToolConfirmationPolicy.Result.Resolved(ToolConfirmationPolicy.NO_LONGER_ACTIVE_TEXT),
            ToolConfirmationPolicy.result(null, null, confirmFailure(409), true))
    }

    // ---- the coroutine race: navigation during persistence (#2525 P2.3) -----

    private val image = MediaJobRef("job-1", MediaJobRef.Kind.IMAGE)
    private fun nextCard(id: String) = ToolTurn("confirmation_required", "", "note_append", id, "Tilføj", 60,
        mediaJobs = listOf(image))

    /** Fake screen. [onPersist] runs inside the suspension, like a user tapping meanwhile. */
    private class FakeHost(var conv: Long?, var shownCard: ToolTurn?) : ToolConfirmationPolicy.Host {
        val shown = mutableListOf<Pair<Long?, String>>()
        val cardsSet = mutableListOf<Pair<Long?, ToolTurn?>>()
        val persisted = mutableListOf<Triple<Long, String, List<MediaJobRef>>>()
        var error: String? = null
        var onPersist: FakeHost.() -> Unit = {}
        override fun currentConv() = conv
        override fun currentCardId() = shownCard?.confirmationId
        override fun show(text: String, media: List<MediaJobRef>) { shown += conv to text }
        override fun setCard(card: ToolTurn?) { cardsSet += conv to card; shownCard = card }
        override fun setCardError(text: String) { error = text }
        var steps = 0
        val replies = mutableListOf<Pair<String, String>>()
        override suspend fun persist(conv: Long, lines: List<ToolConfirmationPolicy.Line>) {
            steps++
            kotlinx.coroutines.yield()
            onPersist()
            for (l in lines) if (l.replyId != null) replies += l.replyId!! to l.text else persisted += Triple(conv, l.text, l.media)
        }
    }

    // ---- U1-S3f: a recorded turn's card (#2628 section 14) ----

    @Test
    fun theRigsRefusalsOfARecordedCardAreClassifiedByReason() {
        fun c(reason: String) = ToolConfirmationPolicy.classify(dk.ternedal.modelrig.net.ConversationTurnRefusedException(reason))
        val R = dk.ternedal.modelrig.net.ConversationTurnRefusedException
        assertEquals(ToolConfirmationPolicy.Failure.ANSWERED, c(R.ALREADY_RECORDED))
        for (retry in listOf(R.IN_PROGRESS, R.CONFIRMING, R.CARD_UNAVAILABLE, R.STORE_UNAVAILABLE)) {
            assertEquals(retry, ToolConfirmationPolicy.Failure.RETRYABLE, c(retry))
        }
        for (gone in listOf(R.CARD_NOT_BOUND, R.CARD_BOUND_TO_TURN, R.UNRECORDABLE)) {
            assertEquals(gone, ToolConfirmationPolicy.Failure.NO_LONGER_ACTIVE, c(gone))
        }
        assertEquals(ToolConfirmationPolicy.Failure.GONE,
            ToolConfirmationPolicy.classify(dk.ternedal.modelrig.net.ConversationGoneException()))
        // What the card does: busy keeps it for a retry; answered and gone resolve it.
        assertTrue(ToolConfirmationPolicy.outcome(ToolConfirmationPolicy.Failure.RETRYABLE).keepCard)
        val answered = ToolConfirmationPolicy.outcome(ToolConfirmationPolicy.Failure.ANSWERED)
        assertEquals(false, answered.keepCard)
        assertEquals(ToolConfirmationPolicy.ANSWERED_TEXT, answered.assistantText)
        assertEquals(dk.ternedal.modelrig.net.ConversationGoneException.TEXT,
            ToolConfirmationPolicy.outcome(ToolConfirmationPolicy.Failure.GONE).assistantText)
    }

    @Test
    fun onlyARecordedTurnsAnswerIsSavedUnderTheReplyId() = kotlinx.coroutines.runBlocking {
        val replyId = "aaaaaaaa-0000-8000-8000-000000000001"
        val done = ToolTurn("executed", "Slettet.", "model_delete", null, null, 0)
        // The answer of a recorded turn: under the reply id.
        val a = FakeHost(conv = 1L, shownCard = first)
        ToolConfirmationPolicy.apply("c1", 1L, done, null, emptyList(), a, replyId = replyId)
        assertEquals(listOf(replyId to "Slettet."), a.replies)
        assertTrue(a.persisted.isEmpty())
        // Unrecorded: as before.
        val b = FakeHost(conv = 1L, shownCard = first)
        ToolConfirmationPolicy.apply("c1", 1L, done, null, emptyList(), b)
        assertTrue(b.replies.isEmpty())
        assertEquals(listOf("Slettet."), b.persisted.map { it.second })
        // An outcome line (no answer from the rig) and a notice stay this device's own notes.
        val c = FakeHost(conv = 1L, shownCard = first)
        ToolConfirmationPolicy.apply("c1", 1L, null, confirmFailure(410), emptyList(), c,
            notices = listOf("Timer sat."), replyId = replyId)
        assertTrue(c.replies.isEmpty())
        assertEquals(listOf(ToolConfirmationPolicy.EXPIRED_TEXT, "Timer sat."), c.persisted.map { it.second })
        val d = FakeHost(conv = 1L, shownCard = first)
        ToolConfirmationPolicy.apply("c1", 1L, done, null, emptyList(), d, notices = listOf("Timer sat."), replyId = replyId)
        assertEquals(listOf(replyId to "Slettet."), d.replies)
        assertEquals(listOf("Timer sat."), d.persisted.map { it.second })
        assertEquals("the answer and its note are handed over as one", 1, d.steps)
        // Media carried to a next card: not the turn's answer, no reply id.
        val e = FakeHost(conv = 1L, shownCard = first)
        ToolConfirmationPolicy.apply("c1", 1L, nextCard("c2"), null, listOf(image), e, replyId = replyId)
        assertTrue(e.replies.isEmpty())
        assertEquals(1, e.persisted.size)
    }

    private val first = ToolTurn("confirmation_required", "", "note_append", "c1", "Første", 60)

    /** Approve in A; rig returns media + next card; user switches to B during persistence. */
    @Test
    fun navigationDuringPersistenceNeverMovesTheCardToAnotherConversation() = kotlinx.coroutines.runBlocking {
        val host = FakeHost(conv = 1L, shownCard = first)
        host.onPersist = { conv = 2L; shownCard = null } // the conversation switch clears the card
        ToolConfirmationPolicy.apply("c1", 1L, nextCard("c2"), null, listOf(image), host)
        assertEquals(2L, host.conv)
        assertNull("no card on B after the switch", host.shownCard)
        host.cardsSet.forEach { (conv, card) ->
            if (card != null) assertEquals("a card is only ever set while its own conversation is open", 1L, conv)
        }
        assertEquals(listOf(Triple(1L, "", listOf(image))), host.persisted)
    }

    /** Switch BEFORE the answer arrives: next card never shown, media still saved to A. */
    @Test
    fun conversationSwitchThenContinuationKeepsMedia() = kotlinx.coroutines.runBlocking {
        val host = FakeHost(conv = 2L, shownCard = null)
        ToolConfirmationPolicy.apply("c1", 1L, nextCard("c2"), null, listOf(image), host)
        assertTrue(host.cardsSet.isEmpty())
        assertTrue(host.shown.isEmpty())
        assertEquals(listOf(Triple(1L, "", listOf(image))), host.persisted)
    }

    /** Tools switched off (card cleared, same conversation) during persistence of a resolved answer. */
    @Test
    fun toolsOffDuringPersistenceLeavesNoCard() = kotlinx.coroutines.runBlocking {
        val host = FakeHost(conv = 1L, shownCard = first)
        host.onPersist = { shownCard = null }
        val done = ToolTurn("done", "Linjen er tilføjet.", "note_append", null, null, 0)
        ToolConfirmationPolicy.apply("c1", 1L, done, null, emptyList(), host)
        assertNull(host.shownCard)
        assertEquals(listOf(1L to "Linjen er tilføjet."), host.shown)
        assertEquals(1, host.persisted.size)
    }

    /**
     * Tools switched off (card cleared, same conversation) during persistence of
     * a continuation: the media queued in between is saved to the proposing
     * conversation and the next card does not come back after the switch.
     */
    @Test
    fun toolsOffDuringPersistenceOfContinuationKeepsMediaAndNoCard() = kotlinx.coroutines.runBlocking {
        val host = FakeHost(conv = 1L, shownCard = first)
        host.onPersist = { shownCard = null }
        ToolConfirmationPolicy.apply("c1", 1L, nextCard("c2"), null, listOf(image), host)
        assertNull("Tools off wins: no card after persistence", host.shownCard)
        assertEquals(listOf(Triple(1L, "", listOf(image))), host.persisted)
        assertEquals(listOf(1L to ""), host.shown)
        host.cardsSet.forEach { (conv, card) -> if (card != null) assertEquals(1L, conv) }
    }

    /** Tools off BEFORE the continuation arrives: media still saved and shown, no card. */
    @Test
    fun toolsOffBeforeContinuationKeepsMedia() = kotlinx.coroutines.runBlocking {
        val host = FakeHost(conv = 1L, shownCard = null)
        ToolConfirmationPolicy.apply("c1", 1L, nextCard("c2"), null, listOf(image), host)
        assertTrue(host.cardsSet.isEmpty())
        assertEquals(listOf(1L to ""), host.shown)
        assertEquals(listOf(Triple(1L, "", listOf(image))), host.persisted)
    }

    /** A stale answer for an old card never touches the newer card on screen. */
    @Test
    fun staleAnswerNeverTouchesNewerCard() = kotlinx.coroutines.runBlocking {
        val newer = ToolTurn("confirmation_required", "", "note_append", "c9", "Ny", 60)
        val host = FakeHost(conv = 1L, shownCard = newer)
        ToolConfirmationPolicy.apply("c1", 1L, null, confirmFailure(409), emptyList(), host)
        assertEquals("c9", host.shownCard?.confirmationId)
        ToolConfirmationPolicy.apply("c1", 1L, null, IOException("lost"), emptyList(), host)
        assertNull(host.error)
        assertTrue(host.cardsSet.isEmpty())
    }

    /** Lost answer then 409 on the same card: card kept with retry line, then resolved as unknown. */
    @Test
    fun lostThenConflictOnScreen() = kotlinx.coroutines.runBlocking {
        val host = FakeHost(conv = 1L, shownCard = first)
        ToolConfirmationPolicy.apply("c1", 1L, null, IOException("lost"), emptyList(), host)
        assertEquals("c1", host.shownCard?.confirmationId)
        assertEquals(ToolConfirmationPolicy.RETRY_TEXT, host.error)
        ToolConfirmationPolicy.apply("c1", 1L, null, confirmFailure(409), emptyList(), host)
        assertNull(host.shownCard)
        assertEquals(listOf(1L to ToolConfirmationPolicy.NO_LONGER_ACTIVE_TEXT), host.shown)
    }

    /** #2166 A: the device's own notice (a timer) is shown under the answer and saved, after it. */
    @Test
    fun deviceNoticeShownAndSavedUnderTheAnswer() = kotlinx.coroutines.runBlocking {
        val host = FakeHost(conv = 1L, shownCard = first)
        val done = ToolTurn("executed", "Jeg har bedt telefonen.", "set_timer", null, null, 0)
        ToolConfirmationPolicy.apply("c1", 1L, done, null, emptyList(), host, notices = listOf("⏱ Timer sat"))
        assertEquals(listOf(1L to "Jeg har bedt telefonen.", 1L to "⏱ Timer sat"), host.shown)
        assertEquals(listOf("Jeg har bedt telefonen.", "⏱ Timer sat"), host.persisted.map { it.second })
    }

    /** Switched away while the timer was being set: saved with its own conversation, never shown in another. */
    @Test
    fun deviceNoticeFollowsItsConversation() = kotlinx.coroutines.runBlocking {
        val host = FakeHost(conv = 2L, shownCard = null)
        val done = ToolTurn("executed", "ok", "set_timer", null, null, 0)
        ToolConfirmationPolicy.apply("c1", 1L, done, null, emptyList(), host, notices = listOf("⏱ Timer sat"))
        assertTrue(host.shown.isEmpty())
        assertEquals(listOf(1L to "ok", 1L to "⏱ Timer sat"), host.persisted.map { it.first to it.second })
    }

    /** AppUi: per-card lock held through apply(), tap re-checks the card, no ad-hoc state changes. */
    @Test
    fun decisionLockHeldThroughTransition() {
        val src = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        assertFalse("boolean lock replaced by a per-card lock", src.contains("toolBusy"))
        val start = src.indexOf("val decide: (Boolean) -> Unit")
        val decide = src.substring(start, src.indexOf("// Symmetric on purpose.", start))
        assertTrue(decide.contains("if (toolInFlightFor != null || cid == null) return@decide"))
        assertTrue("tap only acts on the card on screen", decide.contains("if (pendingTool?.confirmationId != cid) return@decide"))
        val fin = decide.indexOf("} finally {")
        assertTrue(fin >= 0)
        assertTrue(decide.indexOf("ToolConfirmationPolicy.apply(") in 0 until fin)
        assertTrue(decide.substring(fin).contains("if (toolInFlightFor == cid) toolInFlightFor = null"))
        assertEquals(1, Regex("""toolInFlightFor = null""").findAll(decide).count())
        // All screen state goes through the Host; the lambda assigns nothing else after the request.
        val after = decide.substring(decide.indexOf("val next = r.getOrNull()"), fin)
        listOf("messages.add(", "pendingTool = ", "toolCardError = ").forEach { stmt ->
            val n = Regex(Regex.escape(stmt)).findAll(after).count()
            assertEquals("'$stmt' only inside the Host object", 1, n)
        }
    }
}
