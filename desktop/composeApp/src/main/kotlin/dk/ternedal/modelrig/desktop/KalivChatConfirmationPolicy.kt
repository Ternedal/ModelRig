package dk.ternedal.modelrig.desktop

/**
 * Presentation authority for the normal desktop Chat tool confirmation.
 *
 * A worker write confirmation remains authoritative until the worker
 * acknowledges a decision. While unresolved, no new chat turn may start on the
 * same surface and duplicate decision submissions stay disabled.
 */
internal data class KalivChatConfirmationPresentation(
    val showCard: Boolean,
    val decisionEnabled: Boolean,
    val newTurnEnabled: Boolean,
)

internal fun presentChatConfirmation(
    hasPendingConfirmation: Boolean,
    busy: Boolean,
): KalivChatConfirmationPresentation = KalivChatConfirmationPresentation(
    showCard = hasPendingConfirmation,
    decisionEnabled = hasPendingConfirmation && !busy,
    newTurnEnabled = !busy && !hasPendingConfirmation,
)

/**
 * What the chat card does with a failed decision (#2530). Same worker semantics as
 * the agent cockpit: only an unresolved failure keeps the card -- and then the media
 * it carries stays with it. 410/409/400 release the card with the rig's outcome, and
 * any media the card still carries is saved with that line, never dropped.
 */
internal data class KalivChatCardFailure(
    val keepCard: Boolean,
    /** The outcome line to show and save when released; null when kept. */
    val message: String?,
    /** Media to show and save with [message]; empty when kept (it stays on the card). */
    val jobs: List<dk.ternedal.modelrig.desktop.net.DesktopMediaJobRef>,
)

/** U1-S3f-2: the line for a card whose turn the rig already answered (as Android). */
internal const val CARD_ANSWERED_TEXT =
    "Turen er allerede besvaret på riggen. Beslutningen blev ikke sendt; svaret kommer med næste synkronisering."

internal fun chatCardFailure(
    err: Throwable,
    pendingJobs: List<dk.ternedal.modelrig.desktop.net.DesktopMediaJobRef>,
): KalivChatCardFailure {
    // U1-S3f-2 (as Android, #2649): a recorded turn's card. The rig's own refusals come before
    // the worker, so nothing was sent; only their reason codes are read.
    if (err is dk.ternedal.modelrig.desktop.net.ConversationGoneException) {
        return KalivChatCardFailure(keepCard = false, message = dk.ternedal.modelrig.desktop.net.ConversationGoneException.TEXT, jobs = pendingJobs)
    }
    if (err is dk.ternedal.modelrig.desktop.net.ConversationTurnRefusedException) {
        val R = dk.ternedal.modelrig.desktop.net.ConversationTurnRefusedException
        return when (err.reason) {
            R.ALREADY_RECORDED -> KalivChatCardFailure(keepCard = false, message = CARD_ANSWERED_TEXT, jobs = pendingJobs)
            // Busy or undecidable right now: ask again.
            R.IN_PROGRESS, R.CONFIRMING, R.CARD_UNAVAILABLE, R.STORE_UNAVAILABLE ->
                KalivChatCardFailure(keepCard = true, message = null, jobs = emptyList())
            // Not this turn's card any more: released as no longer active (an earlier decision
            // whose answer was lost may have run).
            else -> KalivChatCardFailure(
                keepCard = false,
                message = agentDecisionFailureOutcome(AgentDecisionFailure.NO_LONGER_ACTIVE).assistantText.orEmpty(),
                jobs = pendingJobs,
            )
        }
    }
    val outcome = agentDecisionFailureOutcome(classifyAgentDecisionFailure(err))
    return if (outcome.keepPending) {
        KalivChatCardFailure(keepCard = true, message = null, jobs = emptyList())
    } else {
        KalivChatCardFailure(keepCard = false, message = outcome.assistantText.orEmpty(), jobs = pendingJobs)
    }
}
