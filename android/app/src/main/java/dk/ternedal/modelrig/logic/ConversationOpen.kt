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

    /** A saved conversation is being opened, in the same step as the list is cleared. */
    fun begin(): Int { state = State.LOADING; return ++current }

    /** No saved conversation on screen: nothing to wait for. */
    fun none() { current++; state = State.READY }

    /**
     * Waits for [ready] and [read], then lets [publish] fill the screen in one step. Returns
     * whether it did: false when the user went on meanwhile, or when it failed ([State.FAILED]).
     * A failure is never thrown on (the caller is the screen's own effect); a cancellation is,
     * and leaves the state to the opening that took over.
     */
    suspend fun <T> load(opening: Int, ready: suspend () -> Unit, read: suspend () -> T, publish: (T) -> Unit): Boolean {
        try {
            ready()
            val rows = read()
            if (opening != current) return false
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
