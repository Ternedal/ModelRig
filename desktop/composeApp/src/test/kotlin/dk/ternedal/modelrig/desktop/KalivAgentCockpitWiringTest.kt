package dk.ternedal.modelrig.desktop

import java.io.File
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * Pins that the live Agent cockpit (`KalivAgentCockpit` in KalivScreens.kt) is
 * driven by the confirmation and clear policies (#927, #931, #933): the policy
 * functions are unit-tested on their own, this guards that they stay wired.
 */
class KalivAgentCockpitWiringTest {
    private val cockpit: String = run {
        val src = File("src/main/kotlin/dk/ternedal/modelrig/desktop/KalivScreens.kt").readText()
        val start = src.indexOf("fun KalivAgentCockpit(")
        assertTrue(start >= 0, "KalivAgentCockpit not found")
        val end = src.indexOf("\nfun ", start + 1).let { if (it < 0) src.length else it }
        src.substring(start, end)
    }

    private fun body(name: String): String {
        val i = cockpit.indexOf("fun $name(")
        assertTrue(i >= 0, "$name not found")
        val j = cockpit.indexOf("\n    fun ", i + 1).let { if (it < 0) cockpit.length else it }
        return cockpit.substring(i, j)
    }

    @Test
    fun decisionKeepsPendingUntilWorkerAcknowledges() {
        val decide = body("decide")
        val beforeRequest = decide.substringBefore("scope.launch")
        assertFalse(Regex("""pending\s*=\s*null""").containsMatchIn(beforeRequest), "decide() must not clear pending before the worker answers")
        val retryBranch = decide.substringAfter("if (outcome.keepPending)").substringBefore("} else {")
        assertFalse(Regex("""pending\s*=\s*null""").containsMatchIn(retryBranch), "a retryable failure must keep the card")
        assertTrue(decide.contains("decisionEnabled"), "decide() must refuse a duplicate decision while one is in flight")
        val success = decide.substringAfter("onSuccess").substringBefore("onFailure")
        assertTrue(success.contains("markRejected()"), "rejection bookkeeping only after acknowledgement")
        assertFalse(decide.substringBefore("scope.launch").contains("markRejected()"), "no rejection bookkeeping before the request")
        val failure = decide.substringAfter("onFailure")
        assertTrue(failure.contains("agentDecisionFailureOutcome(classifyAgentDecisionFailure("), "failures must be classified, not kept unconditionally")
        assertTrue(failure.contains("outcome.keepPending"))
        assertTrue(failure.contains("applyAgentDecisionFailure("), "plan state must come from the tested reducer")
        assertFalse(failure.contains("kørslen blev stoppet"), "no ad-hoc stop claim in the failure path")
    }

    @Test
    fun newTurnsAreBlockedWhileAConfirmationIsUnresolved() {
        assertTrue(body("startTask").contains("presentAgentConfirmation(pending != null, busy).newTurnEnabled"))
        assertTrue(cockpit.contains("enabled = presentAgentConfirmation(pending != null, busy).newTurnEnabled"))
        assertTrue(cockpit.contains("decisionEnabled = presentAgentConfirmation(pending != null, busy).decisionEnabled"))
    }

    @Test
    fun clearIsALocalResetNeverACancellationClaim() {
        assertFalse(cockpit.contains("Afbryd"), "no cancellation wording without a worker contract")
        assertFalse(cockpit.contains("abortTask"))
        assertTrue(cockpit.contains("presentAgentClear("))
        val clear = body("clearView")
        assertFalse(Regex("""busy\s*=\s*false""").containsMatchIn(clear), "clearing the view must not end an in-flight request")
        assertFalse(Regex("""pending\s*=\s*null""").containsMatchIn(clear))
    }
}
