package dk.ternedal.modelrig.logic

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.withContext
import kotlin.coroutines.CoroutineContext

/**
 * Android's counterpart to the desktop's `saveReply`/`requireSaved` (#2663 P2.2, #2679): a reply
 * this phone could not store is still the turn's answer. It stays on screen with a line that says
 * so; the failure neither passes in silence nor ends the turn (O5 still writes a cloud answer to
 * the rig, and the chat is free for the next message).
 */
object LocalSave {
    const val READ_ONLY = "samtalen er slettet eller skrivebeskyttet på telefonen"
    const val NOT_WRITTEN = "beskeden kunne ikke skrives i databasen"

    /**
     * What the write itself found, decided inside it (P2.1 on #2689): a deletion that lands
     * after a failed write cannot make that failure look like a read-only conversation.
     */
    enum class Outcome { STORED, READ_ONLY, FAILED }

    /** Runs [save]; null when it stored what it should, otherwise why not. Never throws a storage error. */
    fun attempt(save: () -> Outcome): String? = when (try { save() } catch (_: Exception) { Outcome.FAILED }) {
        Outcome.STORED -> null
        Outcome.READ_ONLY -> READ_ONLY
        Outcome.FAILED -> NOT_WRITTEN
    }

    /** The bubble's line for a failed save, after any line it already has ("[afbrudt]"). */
    fun note(current: String?, why: String): String =
        listOfNotNull(current, "_[ikke gemt på telefonen: $why]_").joinToString("\n\n")

    /**
     * Puts the line on [message] if that very message is still in [messages]. A switch away and
     * back replaces the list with the saved rows, and then nothing is marked.
     */
    fun <T : Any> mark(messages: MutableList<T>, message: T?, withLine: (T) -> T) {
        if (message == null) return
        val at = messages.indexOfFirst { it === message }
        if (at >= 0) messages[at] = withLine(message)
    }

    /**
     * How a send and a retry end (N1 on #2689): [save] the reply (null: nothing to save), show
     * what became of it ([shown]: null, or why it was not stored), then [record] (O5) whatever
     * the save did, and [release] the chat in every case.
     */
    suspend fun finishTurn(
        save: (() -> Outcome)?,
        shown: (String?) -> Unit,
        record: () -> Unit,
        release: () -> Unit,
        io: CoroutineContext = Dispatchers.IO,
    ) {
        try {
            shown(if (save == null) null else withContext(io) { attempt(save) })
            record()
        } finally {
            release()
        }
    }

    /**
     * The lines a card leaves (its expiry, its answer, its notes), saved in order (P2.2 on
     * #2689). A save that was added runs even if the screen is left before it starts. The next
     * turn and a reopen wait for it ([Queue.settled]), so the line is never stored after the
     * next question, and a reopened conversation is not read before it.
     */
    val cards = Queue(CoroutineScope(SupervisorJob() + Dispatchers.IO))

    class Queue(private val scope: CoroutineScope) {
        private var last: Deferred<String?>? = null

        /** Added at once, in the caller's step; the result is [attempt]'s. */
        @Synchronized
        fun add(save: () -> Outcome): Deferred<String?> {
            val before = last
            return scope.async { before?.join(); attempt(save) }.also { last = it }
        }

        /** Several lines as one: all are in the queue before anyone can look at it (P2.2a on #2689). */
        @Synchronized
        fun addAll(saves: List<() -> Outcome>): List<Deferred<String?>> = saves.map(::add)

        @Synchronized
        private fun pending(): Deferred<String?>? = last?.takeIf { !it.isCompleted }

        /** Returns when everything added so far, and anything added meanwhile, is done. */
        suspend fun settled() {
            while (true) (pending() ?: return).join()
        }
    }
}
