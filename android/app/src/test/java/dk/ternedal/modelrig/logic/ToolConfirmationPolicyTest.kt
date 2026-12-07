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
        assertTrue(decide.contains("ToolConfirmationPolicy.classify("))
        assertTrue(decide.contains("keepCard"))
        assertTrue("persist to the proposing conversation", decide.contains("ownerConv?.let"))
        assertFalse("no message-text status parsing", decide.contains("contains(\"410\")"))
        assertFalse("no persisting to whatever conversation is open now", decide.contains("convId?.let"))
        assertTrue(src.contains("ToolConfirmationPolicy.localExpiryMayResolve("))
        assertTrue(Regex("""sendEnabled = [^\n]*\n?[^\n]*ToolConfirmationPolicy\.newTurnEnabled\(pendingTool != null\)""").containsMatchIn(src))
        assertTrue(src.contains("status = resp.code") || File("src/main/java/dk/ternedal/modelrig/net/ModelRigClient.kt").readText().contains("status = resp.code"))
    }
}
