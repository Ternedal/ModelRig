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

internal fun chatCardFailure(
    err: Throwable,
    pendingJobs: List<dk.ternedal.modelrig.desktop.net.DesktopMediaJobRef>,
): KalivChatCardFailure {
    val outcome = agentDecisionFailureOutcome(classifyAgentDecisionFailure(err))
    return if (outcome.keepPending) {
        KalivChatCardFailure(keepCard = true, message = null, jobs = emptyList())
    } else {
        KalivChatCardFailure(keepCard = false, message = outcome.assistantText.orEmpty(), jobs = pendingJobs)
    }
}
