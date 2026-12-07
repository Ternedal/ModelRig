package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.logic.ToolConfirmationPolicy.Failure
import dk.ternedal.modelrig.net.ModelRigClientException
import dk.ternedal.modelrig.net.ModelRigException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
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
        assertTrue(decide.contains("ToolConfirmationPolicy.result("))
        assertTrue("persist to the proposing conversation", decide.contains("ownerConv?.let"))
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

    /**
     * Conversation switch after the first approval; the rig starts a media job
     * and proposes the next write. The next card is not shown on the other
     * conversation -- and the AppUi wiring must still save the media.
     */
    @Test
    fun conversationSwitchThenContinuationKeepsMedia() {
        val r = ToolConfirmationPolicy.result(null, "confirmation_required", null, cardStillShown = false)
        assertEquals(ToolConfirmationPolicy.Result.NextCard(showCard = false), r)
        val src = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val branch = src.substring(src.indexOf("is dk.ternedal.modelrig.logic.ToolConfirmationPolicy.Result.NextCard ->"))
            .let { it.substring(0, it.indexOf("is dk.ternedal.modelrig.logic.ToolConfirmationPolicy.Result.Resolved ->")) }
        val save = branch.indexOf("db.addMessage(id, \"assistant\", \"\", carried)")
        val gate = branch.indexOf("if (res.showCard)")
        assertTrue("media saved in the NextCard branch", save >= 0)
        assertTrue("media saved to the proposing conversation", branch.contains("ownerConv?.let"))
        assertTrue("media save must not depend on showing the next card", gate > save)
    }

    /** The decision lock is held until the transition (incl. persistence) is done, per card. */
    @Test
    fun decisionLockHeldThroughTransition() {
        val src = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        assertFalse("boolean lock replaced by a per-card lock", src.contains("toolBusy"))
        val start = src.indexOf("val decide: (Boolean) -> Unit")
        val decide = src.substring(start, src.indexOf("// Symmetric on purpose.", start))
        assertTrue(decide.contains("if (toolInFlightFor != null || cid == null) return@decide"))
        val fin = decide.indexOf("} finally {")
        assertTrue("released in finally", fin >= 0)
        assertTrue("released only for its own card", decide.substring(fin).contains("if (toolInFlightFor == cid) toolInFlightFor = null"))
        assertEquals("released exactly once", 1, Regex("""toolInFlightFor = null""").findAll(decide).count())
        assertTrue("every persistence happens before the release", decide.lastIndexOf("db.addMessage") < fin)
        assertTrue("stale answers never touch a newer card", decide.contains("pendingTool?.confirmationId == cid"))
    }
}
