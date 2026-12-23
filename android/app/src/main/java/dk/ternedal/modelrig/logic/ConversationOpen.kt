package dk.ternedal.modelrig.logic

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlin.coroutines.cancellation.CancellationException

/**
 * P2.3 on #2689: a saved conversation being opened. Its id is on screen before its messages are,
 * so until they are published no turn may start: its history, route and model would be read from
 * an empty screen, and the old rows would land under its bubbles. Each opening owns its own
 * number; one that was left publishes nothing and opens nothing for its successor.
 * Used on the UI thread.
 */
class ConversationOpen {
    /** While true, send, retry, the offline queue and voice are closed. */
    var loading by mutableStateOf(false)
        private set
    private var current = 0

    /** A saved conversation is being opened, in the same step as the list is cleared. */
    fun begin(): Int { loading = true; return ++current }

    /** No saved conversation on screen: nothing to wait for. */
    fun none() { current++; loading = false }

    /**
     * Waits for [ready] and [read], then lets [publish] fill the screen in one step. Returns
     * false when the user went on meanwhile. A failed read opens the gate again and is thrown;
     * a cancelled one leaves it to the opening that took over.
     */
    suspend fun <T> load(opening: Int, ready: suspend () -> Unit, read: suspend () -> T, publish: (T) -> Unit): Boolean {
        try {
            ready()
            val rows = read()
            if (opening != current) return false
            publish(rows)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            if (opening == current) loading = false
            throw e
        }
        loading = false
        return true
    }
}
