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
        assertEquals(StepStatus.CANCELLED, o.remainingStatus)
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

    /** Whole plan after a lost response followed by 409: nothing claims executed, cancelled or stopped. */
    @Test
    fun wholePlanAfterLostResponseThenConflictStaysUnknown() {
        val plan = listOf(
            PlanStep("read_note", RiskLevel.values().first(), StepStatus.DONE, "Læste noten"),
            PlanStep("note_append", RiskLevel.values().first(), StepStatus.ACTIVE, "Tilføj linje"),
            PlanStep("note_read", RiskLevel.values().first(), StepStatus.PENDING),
            PlanStep("summarize", RiskLevel.values().first(), StepStatus.PENDING),
        )
        // 1) Lost response: retryable, plan untouched.
        val lost = agentDecisionFailureOutcome(classifyAgentDecisionFailure(java.io.IOException("reset")))
        assertEquals(plan, applyAgentDecisionFailure(plan, lost))
        // 2) Retry answers 409: released, every open step UNKNOWN, the finished one untouched.
        val after = applyAgentDecisionFailure(plan, agentDecisionFailureOutcome(classifyAgentDecisionFailure(confirmFailure(409))))
        assertEquals(StepStatus.DONE, after[0].status)
        assertEquals("Læste noten", after[0].resultSummary)
        assertEquals(listOf(StepStatus.UNKNOWN, StepStatus.UNKNOWN, StepStatus.UNKNOWN), after.drop(1).map { it.status })
        after.drop(1).forEach { s ->
            listOf("Ikke udført", "stoppet", "Afvist", "Udført", "udført").forEach {
                assertFalse(s.resultSummary.contains(it), "${s.tool}: '${s.resultSummary}' claims '$it'")
            }
            assertTrue(s.resultSummary.contains("ukendt"))
        }
    }

    @Test
    fun expiredPlanMarksOpenStepsNotExecuted() {
        val plan = listOf(
            PlanStep("a", RiskLevel.values().first(), StepStatus.ACTIVE),
            PlanStep("b", RiskLevel.values().first(), StepStatus.PENDING),
        )
        val after = applyAgentDecisionFailure(plan, agentDecisionFailureOutcome(AgentDecisionFailure.EXPIRED))
        assertEquals(listOf(StepStatus.CANCELLED, StepStatus.CANCELLED), after.map { it.status })
        assertFalse(after.any { it.resultSummary.contains("stoppet") })
    }
}
