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

    enum class Failure { RETRYABLE, EXPIRED, NO_LONGER_ACTIVE, ANSWERED, GONE }

    fun classify(err: Throwable): Failure {
        // U1-S3f: a recorded turn's card (#2628 section 14). The rig's own refusals come before
        // the worker, so nothing was sent; only their reason codes are read.
        if (err is dk.ternedal.modelrig.net.ConversationGoneException) return Failure.GONE
        if (err is dk.ternedal.modelrig.net.ConversationTurnRefusedException) {
            return when (err.reason) {
                // The turn has its answer on the rig already (a retry answered it meanwhile).
                dk.ternedal.modelrig.net.ConversationTurnRefusedException.ALREADY_RECORDED -> Failure.ANSWERED
                // Busy or undecidable right now: the binding is not used up, so ask again.
                dk.ternedal.modelrig.net.ConversationTurnRefusedException.IN_PROGRESS,
                dk.ternedal.modelrig.net.ConversationTurnRefusedException.CONFIRMING,
                dk.ternedal.modelrig.net.ConversationTurnRefusedException.CARD_UNAVAILABLE,
                dk.ternedal.modelrig.net.ConversationTurnRefusedException.STORE_UNAVAILABLE,
                -> Failure.RETRYABLE
                // The card is not this turn's any more (expired, used, or never bound): gone,
                // and an earlier decision whose answer was lost may have run.
                else -> Failure.NO_LONGER_ACTIVE
            }
        }
        return when ((err as? ModelRigClientException)?.status) {
            410 -> Failure.EXPIRED
            409, 400 -> Failure.NO_LONGER_ACTIVE
            else -> Failure.RETRYABLE
        }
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
    const val ANSWERED_TEXT =
        "Turen er allerede besvaret på riggen. Beslutningen blev ikke sendt; svaret kommer med næste synkronisering."

    fun outcome(failure: Failure): FailureOutcome = when (failure) {
        Failure.RETRYABLE -> FailureOutcome(keepCard = true, assistantText = null, cardError = RETRY_TEXT)
        Failure.EXPIRED -> FailureOutcome(keepCard = false, assistantText = EXPIRED_TEXT, cardError = null)
        Failure.NO_LONGER_ACTIVE -> FailureOutcome(keepCard = false, assistantText = NO_LONGER_ACTIVE_TEXT, cardError = null)
        Failure.ANSWERED -> FailureOutcome(keepCard = false, assistantText = ANSWERED_TEXT, cardError = null)
        Failure.GONE -> FailureOutcome(
            keepCard = false, assistantText = dk.ternedal.modelrig.net.ConversationGoneException.TEXT, cardError = null,
        )
    }

    /**
     * Whether the client-side countdown may resolve the card as "not executed".
     * Only when no decision for this card was ever sent: once one was, its
     * outcome is the rig's to report (a retry gets 410 or 409), and a request
     * still in flight may be executing right now.
     */
    fun localExpiryMayResolve(decisionSent: Boolean, inFlight: Boolean): Boolean = !decisionSent && !inFlight

    /**
     * The line about time on the card [cardId]. [decidedFor] and [workingOn] are the cards a
     * decision was attempted and is in progress for.
     *
     * They are set before the local checks and the network, so the line never says that anything
     * was sent. "Nothing happens, and the action is refused" is only true until an attempt; after
     * one only the rig knows. A card without an id has no decision, so null never matches null.
     */
    fun clockText(remaining: Int, cardId: String?, decidedFor: String?, workingOn: String?): String = when {
        cardId != null && workingOn == cardId -> "Behandler din beslutning …"
        cardId != null && decidedFor == cardId -> "Udfaldet er ikke bekræftet — tryk igen for at få riggens svar."
        remaining <= 0 -> LOCAL_EXPIRY_TEXT
        else -> "Udløber om $remaining s — sker der intet, bliver handlingen afvist."
    }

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
        /**
         * Saves everything the card leaves, in order, as one step: all of it is on its way before
         * the first suspension, so nothing can come in between (P2.2a on #2689). Suspends: the
         * user can navigate or switch Tools off meanwhile.
         */
        suspend fun persist(conv: Long, lines: List<Line>)
    }

    /**
     * One saved line. [replyId] (U1-S3f): a recorded turn's answer is saved under the reply's
     * client id, the id the rig records it under, so the rig's copy and this one are one message.
     */
    data class Line(val text: String, val media: List<MediaJobRef>, val replyId: String? = null)

    /**
     * Applies the rig's answer for card [cid] proposed in [ownerConv].
     *
     * Every screen change re-reads the current conversation and card right
     * before it happens, and all of them happen BEFORE the first suspension
     * (persistence). After a suspension the host may only mark the very message
     * it could not store (LocalSave.mark), so a navigation during persistence can
     * never move a card or message into another conversation.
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
        // U1-S3f: the reply's client id of a recorded turn (null: unrecorded). Only the turn's
        // answer is saved under it; outcome lines and notices stay this device's own notes.
        replyId: String? = null,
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
        val answered = error == null && res is Result.Resolved
        val lines = listOfNotNull(
            save?.let { (text, media) -> Line(text, media, if (answered) replyId else null) },
            notice?.let { Line(it, emptyList()) },
        )
        // The only suspension. No card or message is put on screen after it.
        if (ownerConv != null && lines.isNotEmpty()) host.persist(ownerConv, lines)
    }

    /**
     * A new turn may start only when no card is open. A second turn would
     * replace the card on screen while the rig still holds the first one.
     */
    fun newTurnEnabled(hasPendingCard: Boolean): Boolean = !hasPendingCard
}
