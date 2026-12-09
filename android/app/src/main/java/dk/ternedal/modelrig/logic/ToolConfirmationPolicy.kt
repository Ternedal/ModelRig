package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.MediaJobRef
import dk.ternedal.modelrig.net.ModelRigClientException
import dk.ternedal.modelrig.net.ToolTurn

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

    /** What the card does with the rig's answer to a decision. */
    sealed interface Result {
        /** Nothing is known about the rig: keep the card for a retry. */
        data class Retry(val cardError: String) : Result
        /**
         * The rig continued and parked the next write. Media it queued in between
         * is ALWAYS saved to the proposing conversation; the next card is shown
         * only if the first card is still on screen.
         */
        data class NextCard(val showCard: Boolean) : Result
        /** The turn ended: [text] is the rig's answer or the outcome line. */
        data class Resolved(val text: String) : Result
    }

    fun result(answer: String?, status: String?, error: Throwable?, cardStillShown: Boolean): Result {
        if (error != null) {
            val o = outcome(classify(error))
            return if (o.keepCard) Result.Retry(o.cardError.orEmpty()) else Result.Resolved(o.assistantText.orEmpty())
        }
        if (status == "confirmation_required") return Result.NextCard(showCard = cardStillShown)
        return Result.Resolved(answer.orEmpty())
    }

    /** The chat screen as the decision sees it. Reads are always the CURRENT state. */
    interface Host {
        fun currentConv(): Long?
        fun currentCardId(): String?
        fun show(text: String, media: List<MediaJobRef>)
        fun setCard(card: ToolTurn?)
        fun setCardError(text: String)
        /** Suspends: the user can navigate or switch Tools off meanwhile. */
        suspend fun persist(conv: Long, text: String, media: List<MediaJobRef>)
    }

    /**
     * Applies the rig's answer for card [cid] proposed in [ownerConv].
     *
     * Every screen change re-reads the current conversation and card right
     * before it happens, and all of them happen BEFORE the first suspension
     * (persistence). Nothing after a suspension changes the screen, so a
     * navigation during persistence can never move a card or message into
     * another conversation.
     */
    suspend fun apply(
        cid: String,
        ownerConv: Long?,
        next: ToolTurn?,
        error: Throwable?,
        carried: List<MediaJobRef>,
        host: Host,
        // #2166 A: what this device itself did about the answer (a timer set or not), already
        // decided before this call. Shown under the rig's answer and saved with the proposing
        // conversation, by the same rules: on screen only if that conversation is.
        notices: List<String> = emptyList(),
    ) {
        fun ownerOnScreen() = host.currentConv() == ownerConv
        fun cardOnScreen() = ownerOnScreen() && host.currentCardId() == cid
        val res = result(next?.answer, next?.status, error, cardStillShown = cardOnScreen())
        val save: Pair<String, List<MediaJobRef>>? = when (res) {
            is Result.Retry -> {
                if (cardOnScreen()) host.setCardError(res.cardError)
                null
            }
            is Result.NextCard -> {
                // Media queued between the two cards already runs on the rig: always
                // saved to the proposing conversation; the next card only if the
                // first is still on screen, re-checked right here.
                if (carried.isNotEmpty() && ownerOnScreen()) host.show("", carried)
                if (cardOnScreen()) host.setCard(next?.copy(mediaJobs = emptyList()))
                if (carried.isNotEmpty()) "" to carried else null
            }
            is Result.Resolved -> {
                if (cardOnScreen()) host.setCard(null)
                if (res.text.isNotBlank() || carried.isNotEmpty()) {
                    if (ownerOnScreen()) host.show(res.text, carried)
                    res.text to carried
                } else null
            }
        }
        val notice = notices.filter { it.isNotBlank() }.joinToString("\n").takeIf { it.isNotEmpty() }
        if (notice != null && ownerOnScreen()) host.show(notice, emptyList())
        // The only suspensions. No screen change follows them.
        if (save != null && ownerConv != null) host.persist(ownerConv, save.first, save.second)
        if (notice != null && ownerConv != null) host.persist(ownerConv, notice, emptyList())
    }

    /**
     * A new turn may start only when no card is open. A second turn would
     * replace the card on screen while the rig still holds the first one.
     */
    fun newTurnEnabled(hasPendingCard: Boolean): Boolean = !hasPendingCard
}
