package dk.ternedal.modelrig.logic

import okhttp3.Call

/**
 * The status of one turn's empty answer, from its own requests (U5-V3). Send and retry share it.
 *
 * Requests are registered on an IO thread, while Stop and the bubble belong to the UI thread. An
 * update is therefore only planned here ([post]) and decided where it runs: a turn that is
 * stopped, or no longer the one on screen, changes nothing, however the two threads interleave.
 *
 * "Sent" is this device's side: the call is about to be executed. A turn refused before that
 * (admission, binding, read-only, no key) never leaves [TurnStatus.PREPARING]. A refusal the
 * server answers with comes after the request was sent, so the status has then said so.
 *
 * @param isCurrent whether this turn still runs and its bubble is on screen
 * @param post runs a block on the UI thread
 * @param update changes the status of the turn's bubble, if it still waits for its answer
 */
class AnswerSending(
    private val plan: TurnPlan,
    private val stop: RecordedRigTurn.Stop,
    private val isCurrent: () -> Boolean,
    private val post: (() -> Unit) -> Unit,
    private val update: ((String) -> String) -> Unit,
) {
    /** [register] for a request for the answer; the status follows once the call is registered. */
    fun sent(register: (Call) -> Unit): (Call) -> Unit = { call ->
        register(call)
        post { if (mayShow() && !call.isCanceled()) update { TurnStatus.onSent(it, plan) } }
    }

    /** The phase the rig names. An unknown one keeps the status. */
    fun phase(name: String) {
        val label = TurnStatus.forPhase(name) ?: return
        post { if (mayShow()) update { label } }
    }

    private fun mayShow() = !stop.stopped && isCurrent()
}
