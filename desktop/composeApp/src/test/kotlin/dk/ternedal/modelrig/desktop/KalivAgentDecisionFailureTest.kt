package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.ToolsException
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** #2524 review P2.1: a failed decision must never lock the cockpit, nor claim success. */
class KalivAgentDecisionFailureTest {
    private fun confirmFailure(status: Int) = ToolsException("tools confirm failed ($status)", status)

    @Test
    fun expiredConfirmationReleasesTheCardAsNotExecuted() {
        val f = classifyAgentDecisionFailure(confirmFailure(410))
        assertEquals(AgentDecisionFailure.EXPIRED, f)
        val o = agentDecisionFailureOutcome(f)
        assertFalse(o.keepPending)
        assertEquals(StepStatus.CANCELLED, o.stepStatus)
        assertTrue(o.assistantText!!.contains("ikke udført"))
        assertFalse(o.showError)
    }

    @Test
    fun alreadyUsedOrUnknownConfirmationReleasesTheCardWithUnknownOutcome() {
        listOf(409, 400).forEach { status ->
            val f = classifyAgentDecisionFailure(confirmFailure(status))
            assertEquals(AgentDecisionFailure.NO_LONGER_ACTIVE, f)
            val o = agentDecisionFailureOutcome(f)
            assertFalse(o.keepPending)
            val text = o.assistantText!! + " " + o.stepSummary
            assertTrue(text.contains("ukendt") || text.contains("kan ikke bekræftes"))
            // An already-used id is not evidence the requested action succeeded.
            listOf("Udført", "udført.", "gennemført", "lykkedes").forEach { assertFalse(text.contains(it), it) }
        }
    }

    @Test
    fun lostResponseKeepsTheCardThenResolvesOnRetry() {
        // Transport failure after the worker processed the decision: outcome unknown, card kept.
        val first = agentDecisionFailureOutcome(classifyAgentDecisionFailure(java.io.IOException("timeout")))
        assertTrue(first.keepPending)
        assertTrue(first.showError)
        assertNull(first.assistantText)
        // The retry hits the consumed id -> 409 -> released, still without a success claim.
        val retry = agentDecisionFailureOutcome(classifyAgentDecisionFailure(confirmFailure(409)))
        assertFalse(retry.keepPending)
        assertFalse(retry.assistantText!!.contains("Udført"))
    }

    @Test
    fun otherStatusesAndForeignExceptionsStayRetryable() {
        listOf(401, 403, 500, 502, 503, 504).forEach {
            assertEquals(AgentDecisionFailure.RETRYABLE, classifyAgentDecisionFailure(confirmFailure(it)), "$it")
        }
        assertEquals(AgentDecisionFailure.RETRYABLE, classifyAgentDecisionFailure(ToolsException("tools confirm failed (500)")))
        assertEquals(AgentDecisionFailure.RETRYABLE, classifyAgentDecisionFailure(IllegalStateException("x")))
    }

    @Test
    fun resolvedCardLeavesTheCockpitUsable() {
        listOf(AgentDecisionFailure.EXPIRED, AgentDecisionFailure.NO_LONGER_ACTIVE).forEach { f ->
            val o = agentDecisionFailureOutcome(f)
            // No pending and no error -> new turns allowed and "Ryd visning" available.
            assertTrue(presentAgentConfirmation(hasPendingConfirmation = o.keepPending, busy = false).newTurnEnabled)
            assertTrue(presentAgentClear(taskStarted = true, busy = false, hasPendingConfirmation = o.keepPending, hasError = o.showError).visible)
        }
    }
}
