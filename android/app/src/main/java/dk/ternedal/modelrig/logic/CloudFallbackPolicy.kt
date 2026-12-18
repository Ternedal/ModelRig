package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationGoneException
import dk.ternedal.modelrig.net.ConversationTurnRefusedException
import dk.ternedal.modelrig.net.RigRefusedException
import okhttp3.Call

/**
 * Local-first chat with the opt-in automatic cloud fallback (`auto_cloud_fallback`, default off).
 *
 * A request the user STOPPED is never sent to the cloud. Before this policy, Stop
 * (`activeCall?.cancel()`) made the rig call throw `IOException("Canceled")`, and the
 * pre-output catch treated that like "rig down" and answered via Ollama Cloud.
 *
 * What reaches the cloud is unchanged: [dk.ternedal.modelrig.net.CloudClient] still sends
 * only the current user message (D5, `CloudCurrentMessageOnlyTest`). This policy only
 * decides WHETHER the fallback runs.
 *
 * A request the rig REFUSED is never sent to the cloud either (#2576), nor a recorded turn
 * the rig would not run (U1-S2: [dk.ternedal.modelrig.net.ConversationTurnRefusedException]). The fallback
 * answers a rig that is down. A refusal ([RigRefusedException]) is the rig deciding
 * that the conversation stays on the machine, and it looked like any other failure.
 */
object CloudFallbackPolicy {

    /**
     * The fallback may run only when all of these hold:
     * - the rig emitted nothing (a mid-stream failure is surfaced, never answered twice);
     * - the user did not stop the request;
     * - the rig did not refuse the request;
     * - a cloud key exists;
     * - the user opted in.
     */
    fun shouldFallback(
        emitted: Int,
        rigCallCancelled: Boolean,
        rigRefused: Boolean,
        hasCloudKey: Boolean,
        optedIn: Boolean,
    ): Boolean = emitted == 0 && !rigCallCancelled && !rigRefused && hasCloudKey && optedIn

    /**
     * Runs [rig] and, if it fails before emitting anything, [cloud], under [shouldFallback].
     * Returns true when the cloud answered.
     *
     * [register] is the screen's Stop hook (it records the call that Stop cancels). Each
     * route gets a wrapped hook:
     * - The rig's hook remembers the rig call. A failure is then judged cancelled when
     *   that call was cancelled.
     * - The cloud's hook re-checks the rig call right after registering the cloud call.
     *   Stop pressed after the rig failed but before the cloud call existed lands on the
     *   rig call. The check then cancels the cloud call before `execute()` sends anything.
     *
     * [optedIn] is read when the rig has failed, not when the request starts. The user can
     * turn the fallback off while waiting for the rig, and that choice must hold for the
     * pending request.
     *
     * Any failure that may not fall back is rethrown unchanged.
     */
    fun runLocalFirst(
        hasCloudKey: Boolean,
        optedIn: () -> Boolean,
        register: (Call) -> Unit,
        rig: (register: (Call) -> Unit, onEmit: () -> Unit) -> Unit,
        cloud: (register: (Call) -> Unit) -> Unit,
    ): Boolean {
        var emitted = 0
        var rigCall: Call? = null
        try {
            rig({ call -> rigCall = call; register(call) }, { emitted++ })
            return false
        } catch (e: Exception) {
            // kotlinx.coroutines.CancellationException is this JVM type: a cancelled
            // coroutine is a stop too.
            val cancelled = e is java.util.concurrent.CancellationException || rigCall?.isCanceled() == true
            // A recorded turn the rig would not run (U1-S2) is the rig deciding too:
            // already answered, already running, or its conversation unavailable or
            // deleted. The cloud would answer it a second time, or outside the history.
            val refused = e is RigRefusedException || e is ConversationTurnRefusedException ||
                e is ConversationGoneException
            if (!shouldFallback(emitted, cancelled, refused, hasCloudKey, optedIn())) throw e
        }
        cloud { call ->
            register(call)
            if (rigCall?.isCanceled() == true) call.cancel()
        }
        return true
    }
}
