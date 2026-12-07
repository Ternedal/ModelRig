package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ModelRigClientException

/**
 * What the chat does with a write-confirmation card (Android port of the
 * desktop #2524 rules; desktop #927/#931/#933).
 *
 * Worker semantics (`/api/v1/tools/confirm`): the pending id is consumed
 * BEFORE the policy, kill-switch and expiry checks. 410 = expired, nothing
 * ran. 409 (400 off the chat path) = unknown, already used, policy changed or
 * tool disabled: the card is gone on the rig, but an earlier attempt whose
 * answer was lost may have run. Anything else (transport, 5xx, a lost
 * response) says nothing about the rig, so the card stays for a retry.
 */
object ToolConfirmationPolicy {

    enum class Failure { RETRYABLE, EXPIRED, NO_LONGER_ACTIVE }

    fun classify(err: Throwable): Failure = when ((err as? ModelRigClientException)?.status) {
        410 -> Failure.EXPIRED
        409, 400 -> Failure.NO_LONGER_ACTIVE
        else -> Failure.RETRYABLE
    }

    data class FailureOutcome(
        /** Keep the card on screen so the decision can be sent again. */
        val keepCard: Boolean,
        /** Assistant line saved to the conversation when the card is resolved, else null. */
        val assistantText: String?,
        /** Line shown on the card itself (retry path), else null. */
        val cardError: String?,
    )

    const val EXPIRED_TEXT = "Bekræftelsen udløb på riggen, før beslutningen nåede frem. Handlingen blev ikke udført."
    const val NO_LONGER_ACTIVE_TEXT =
        "Bekræftelsen er ikke længere aktiv på riggen. Udfaldet kan ikke bekræftes herfra — se handlingsloggen."
    const val RETRY_TEXT = "Beslutningen nåede ikke frem, eller svaret gik tabt. Prøv igen."
    const val LOCAL_EXPIRY_TEXT = "Bekræftelsen udløb. Handlingen blev ikke udført."

    fun outcome(failure: Failure): FailureOutcome = when (failure) {
        Failure.RETRYABLE -> FailureOutcome(keepCard = true, assistantText = null, cardError = RETRY_TEXT)
        Failure.EXPIRED -> FailureOutcome(keepCard = false, assistantText = EXPIRED_TEXT, cardError = null)
        Failure.NO_LONGER_ACTIVE -> FailureOutcome(keepCard = false, assistantText = NO_LONGER_ACTIVE_TEXT, cardError = null)
    }

    /**
     * Whether the client-side countdown may resolve the card as "not executed".
     * Only when no decision for this card was ever sent: once one was, its
     * outcome is the rig's to report (a retry gets 410 or 409), and a request
     * still in flight may be executing right now.
     */
    fun localExpiryMayResolve(decisionSent: Boolean, inFlight: Boolean): Boolean = !decisionSent && !inFlight

    /**
     * A new turn may start only when no card is open. A second turn would
     * replace the card on screen while the rig still holds the first one.
     */
    fun newTurnEnabled(hasPendingCard: Boolean): Boolean = !hasPendingCard
}
