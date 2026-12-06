package dk.ternedal.modelrig.desktop

/**
 * Presentation authority for the Agent cockpit while a worker write
 * confirmation is pending or being decided.
 *
 * A pending confirmation remains authoritative until the worker acknowledges a
 * decision. While it exists, starting another Agent turn is not allowed.
 */
internal data class KalivAgentConfirmationPresentation(
    val showCard: Boolean,
    val decisionEnabled: Boolean,
    val newTurnEnabled: Boolean,
)

internal fun presentAgentConfirmation(
    hasPendingConfirmation: Boolean,
    busy: Boolean,
): KalivAgentConfirmationPresentation = KalivAgentConfirmationPresentation(
    showCard = hasPendingConfirmation,
    decisionEnabled = hasPendingConfirmation && !busy,
    newTurnEnabled = !busy && !hasPendingConfirmation,
)

/**
 * How a failed `/tools/confirm` call leaves the card (#931 follow-up).
 *
 * The worker pops the confirmation before it checks expiry, policy or the
 * kill switch, so after HTTP 410 (expired) or 409/400 (unknown, already used,
 * policy changed, tool disabled) the card is no longer pending on the rig and
 * keeping it would lock the cockpit. Anything else -- transport failure, an
 * unknown status -- has an unknown outcome and keeps the card: a retry is safe,
 * because a confirmation the worker already consumed answers 409 and resolves
 * the card here without claiming the action ran.
 */
internal enum class AgentDecisionFailure { RETRYABLE, EXPIRED, NO_LONGER_ACTIVE }

internal fun classifyAgentDecisionFailure(err: Throwable): AgentDecisionFailure =
    when ((err as? dk.ternedal.modelrig.desktop.net.ToolsException)?.status) {
        410 -> AgentDecisionFailure.EXPIRED
        409, 400 -> AgentDecisionFailure.NO_LONGER_ACTIVE
        else -> AgentDecisionFailure.RETRYABLE
    }

/** What the cockpit does with a failed decision. */
internal data class AgentDecisionFailureOutcome(
    val keepPending: Boolean,
    /** Status/summary for the active plan step, or null to leave it as is. */
    val stepStatus: StepStatus?,
    val stepSummary: String?,
    /** Status/summary for the steps after it that had not started, or null to leave them. */
    val remainingStatus: StepStatus?,
    val remainingSummary: String?,
    /** Assistant line for the chat column when the card is resolved, else null. */
    val assistantText: String?,
    /** Whether the bounded request error should be shown (retry path). */
    val showError: Boolean,
)

internal fun agentDecisionFailureOutcome(failure: AgentDecisionFailure): AgentDecisionFailureOutcome = when (failure) {
    AgentDecisionFailure.RETRYABLE -> AgentDecisionFailureOutcome(
        keepPending = true, stepStatus = null, stepSummary = null,
        remainingStatus = null, remainingSummary = null, assistantText = null, showError = true,
    )
    // Expiry is checked before execution on the worker, so nothing ran and the
    // turn ended there: "not executed" is evidence-backed for every open step.
    AgentDecisionFailure.EXPIRED -> AgentDecisionFailureOutcome(
        keepPending = false,
        stepStatus = StepStatus.CANCELLED,
        stepSummary = "Udløbet — intet udført",
        remainingStatus = StepStatus.CANCELLED,
        remainingSummary = "Ikke udført — bekræftelsen udløb",
        assistantText = "Bekræftelsen udløb på riggen, før beslutningen nåede frem. Handlingen blev ikke udført.",
        showError = false,
    )
    // Already used, unknown, changed or switched off: the card is gone on the rig,
    // but an earlier attempt may have run and continued. No step -- active or
    // later -- may claim executed, cancelled or stopped.
    AgentDecisionFailure.NO_LONGER_ACTIVE -> AgentDecisionFailureOutcome(
        keepPending = false,
        stepStatus = StepStatus.UNKNOWN,
        stepSummary = "Udfald ukendt — se handlingsloggen",
        remainingStatus = StepStatus.UNKNOWN,
        remainingSummary = "Udfald ukendt — afhænger af trinnet før",
        assistantText = "Bekræftelsen er ikke længere aktiv på riggen. Udfaldet kan ikke bekræftes herfra — se handlingsloggen.",
        showError = false,
    )
}

/**
 * The plan after a failed decision: the active step and the not-yet-started
 * steps after it take the outcome's statuses; finished steps are untouched.
 */
internal fun applyAgentDecisionFailure(plan: List<PlanStep>, outcome: AgentDecisionFailureOutcome): List<PlanStep> {
    val active = plan.indexOfFirst { it.status == StepStatus.ACTIVE }
    return plan.mapIndexed { i, step ->
        when {
            i == active && outcome.stepStatus != null ->
                step.copy(status = outcome.stepStatus, resultSummary = outcome.stepSummary.orEmpty())
            step.status == StepStatus.PENDING && outcome.remainingStatus != null ->
                step.copy(status = outcome.remainingStatus, resultSummary = outcome.remainingSummary.orEmpty())
            else -> step
        }
    }
}
