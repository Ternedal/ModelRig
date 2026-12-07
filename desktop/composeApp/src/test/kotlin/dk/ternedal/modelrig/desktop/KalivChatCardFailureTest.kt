package dk.ternedal.modelrig.desktop

import java.io.File
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * The normal chat's confirmation card (App.kt) follows the same worker semantics as
 * the agent cockpit (#2524): 410/409/400 release the card with the rig's outcome; only
 * an unresolved failure keeps it. Before, every failure kept the modal card, and a
 * consumed confirmation (409) could never be retried away -- the chat was locked.
 */
class KalivChatCardFailureTest {
    private val src = File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText()
    private val failure = src.substring(src.indexOf("fun decide(approve: Boolean)"))
        .let { it.substring(it.indexOf("}.onFailure { e ->"), it.indexOf("busy = false")) }

    @Test
    fun failureIsClassifiedByTheSharedPolicy() {
        assertTrue(failure.contains("agentDecisionFailureOutcome(classifyAgentDecisionFailure(e))"))
        assertTrue(failure.contains("if (outcome.keepPending)"))
    }

    @Test
    fun onlyTheRetryBranchKeepsTheCard() {
        val keep = failure.substring(failure.indexOf("if (outcome.keepPending)"), failure.indexOf("} else {"))
        assertTrue(keep.contains("pendingCardError = apiErrorHint(e.message)"))
        assertFalse(keep.contains("pendingCard = null"))
        val release = failure.substring(failure.indexOf("} else {"))
        listOf("pendingCard = null", "pendingCardTurnConfig = null", "pendingCardError = null").forEach {
            assertTrue(release.contains(it), it)
        }
        assertTrue(release.contains("outcome.assistantText"), "the rig's outcome, not an ad-hoc claim")
        assertFalse(release.contains("Udført") || release.contains("Afvist"), "no executed/rejected claim on failure")
        assertTrue(release.contains("db.addMessage(cid, \"assistant\", text)"))
    }

    @Test
    fun statusesMapAsOnTheCockpit() {
        val conflict = agentDecisionFailureOutcome(classifyAgentDecisionFailure(
            dk.ternedal.modelrig.desktop.net.ToolsException("confirm failed (409)", status = 409)))
        assertFalse(conflict.keepPending)
        assertTrue(conflict.assistantText!!.contains("kan ikke bekræftes"))
        val expired = agentDecisionFailureOutcome(classifyAgentDecisionFailure(
            dk.ternedal.modelrig.desktop.net.ToolsException("confirm failed (410)", status = 410)))
        assertFalse(expired.keepPending)
        val lost = agentDecisionFailureOutcome(classifyAgentDecisionFailure(java.io.IOException("reset")))
        assertTrue(lost.keepPending)
    }
}
