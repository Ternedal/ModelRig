package dk.ternedal.modelrig.logic

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlin.coroutines.cancellation.CancellationException

/**
 * P2.3 on #2689: a saved conversation being opened. Its id is on screen before its messages are,
 * so until they are published no turn may start: its history, route and model would be read from
 * an empty screen, and the old rows would land under its bubbles. A read that failed is not an
 * empty conversation either (P2.3a): the chat stays closed and the screen offers a new attempt.
 * Each opening owns its own number; one that was left publishes nothing and changes nothing for
 * its successor. Used on the UI thread.
 */
class ConversationOpen {
    enum class State { READY, LOADING, FAILED }

    var state by mutableStateOf(State.READY)
        private set
    private var current = 0

    /** While true, send, retry, the offline queue and voice are closed. */
    val closed: Boolean get() = state != State.READY

    val failed: Boolean get() = state == State.FAILED

    /**
     * The whole step, run by the screen's effect each time [requested] or the attempt changes.
     * Only a conversation that is [shown] and READY is left as it is: the send path has just made
     * it, and its list must not be replaced under the reply (#789). While it is loading, the same
     * id is read again: a second attempt cancels the first one's effect, and skipping the read
     * then would leave the chat closed with nothing under way (P2.3b). Otherwise [clear] empties
     * the screen, and [read] and [publish] fill it. Returns whether they did.
     */
    suspend fun <T : Any> open(
        requested: Long?,
        shown: Long?,
        clear: () -> Unit,
        ready: suspend () -> Unit,
        read: suspend (Long) -> T?,
        publish: (T) -> Unit,
    ): Boolean {
        if (requested != null && requested == shown && state == State.READY) return false
        clear()
        if (requested == null) { none(); return false }
        return load(begin(), ready, { read(requested) }, publish)
    }

    /**
     * U5-V4b: a conversation was chosen on the chat's own screen, where Send, the queue and the
     * microphone still are. The caller closed the chat with [begin] in the very step of the press,
     * not in the effect that opens it. [still] then decides, and [go] navigates; if the choice no
     * longer holds, or the user has gone elsewhere meanwhile, nothing is opened, and nothing else
     * is chosen in its place.
     */
    suspend fun choose(chosen: Int, still: suspend () -> Boolean, go: () -> Unit) {
        val holds = try {
            still()
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            false
        }
        if (chosen != current) return
        if (holds) go() else none()
    }

    /** A saved conversation is being opened, in the same step as the list is cleared. */
    internal fun begin(): Int { state = State.LOADING; return ++current }

    /** No saved conversation on screen: nothing to wait for. */
    fun none() { current++; state = State.READY }

    /**
     * Waits for [ready] and [read], then lets [publish] fill the screen in one step. [read] gives
     * null for a conversation that is not here, which is a failure, not an empty one. Returns
     * whether it did: false when the user went on meanwhile, or when it failed ([State.FAILED]).
     * A failure is never thrown on (the caller is the screen's own effect); a cancellation is,
     * and leaves the state to the opening that took over.
     */
    internal suspend fun <T : Any> load(opening: Int, ready: suspend () -> Unit, read: suspend () -> T?, publish: (T) -> Unit): Boolean {
        try {
            ready()
            val rows = read()
            if (opening != current) return false
            if (rows == null) { state = State.FAILED; return false }
            publish(rows)
            state = State.READY
            return true
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            if (opening == current) state = State.FAILED
            return false
        }
    }

    companion object {
        const val LOADING_TEXT = "Samtalen er ved at blive hentet. Prøv igen om et øjeblik."
        const val FAILED_TEXT = "Samtalen kunne ikke hentes på telefonen."
    }

    /** Why voice cannot start now. */
    val closedText: String get() = if (failed) FAILED_TEXT else LOADING_TEXT
}
