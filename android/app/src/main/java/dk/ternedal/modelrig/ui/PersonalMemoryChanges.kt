package dk.ternedal.modelrig.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import dk.ternedal.modelrig.net.MemoryAnswer
import dk.ternedal.modelrig.net.MemoryProblem
import dk.ternedal.modelrig.net.RememberedItem
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.withTimeoutOrNull
import java.util.concurrent.ConcurrentHashMap

/**
 * The changes asked of one rig, for as long as the app runs: the screen that asked can be left while
 * the rig is at it. A change that has not begun when its screen is left is never sent. One that has
 * begun is seen to its end here, and what came of it is told to the next opening. Reading holds
 * nobody back. In memory only, and never what a memory says.
 */
internal class PersonalMemoryChanges(private val patience: Long = PATIENCE_MS) {
    private class Change(val key: Pair<String, String>, val by: String) {
        lateinit var job: Deferred<MemoryAnswer<Any?>?>
        var begun = false
        var left = false
        var late = false
    }

    private val scope = CoroutineScope(SupervisorJob())
    private var running: Change? = null

    /** What came of a change, from the moment it is known until a screen has it: its own, or the next one. */
    private var untold: Pair<Change, MemoryAnswer<Any?>>? = null

    /** The memories, as they were seen, that a change may still come to: nobody knows whether it was made. */
    private var unknown = emptySet<Pair<String, String>>()

    /** What the rig shows may be from before a change it was asked for. */
    var unsettled by mutableStateOf(false)
        private set

    /** Waits until no change is at the rig; false if it took too long, and then [unsettled] says so. */
    suspend fun free(onWait: () -> Unit = {}): Boolean {
        val until = System.nanoTime() + patience * 1_000_000
        while (true) {
            val change = synchronized(this) { running } ?: return true
            onWait()
            withTimeoutOrNull((until - System.nanoTime()) / 1_000_000) { change.job.join() } ?: return synchronized(this) {
                (running == null).also { if (!it) { running!!.late = true; tell() } }
            }
        }
    }

    /**
     * Has the rig make a change, and gives its answer to the screen that asked, if that is still there.
     * [by] is the pairing it was asked with: only the same one is told what came of it.
     */
    @Suppress("UNCHECKED_CAST")
    suspend fun <T> make(item: RememberedItem, by: String, io: CoroutineDispatcher, onWait: () -> Unit, ask: () -> MemoryAnswer<T>): MemoryAnswer<T> {
        val change = Change(item.id to item.version, by)
        do {
            if (!free(onWait)) return MemoryAnswer.No(MemoryProblem.UNAVAILABLE) // not sent
        } while (!synchronized(this) {
                (running == null).also {
                    if (it) {
                        change.job = scope.async(io, CoroutineStart.LAZY) { carryOut(change, ask) }
                        running = change
                    }
                }
            })
        var told = false
        try {
            val answer = change.job.await() as MemoryAnswer<T>
            told = true
            synchronized(this) { if (untold?.first === change) untold = null }
            return answer
        } finally {
            if (!told) leave(change)
        }
    }

    private fun carryOut(change: Change, ask: () -> MemoryAnswer<Any?>): MemoryAnswer<Any?>? {
        if (!synchronized(this) { (!change.left).also { change.begun = it } }) return null
        val answer = try { ask() } catch (e: Exception) { MemoryAnswer.No(MemoryProblem.UNKNOWN) }
        over(change, answer)
        return answer
    }

    /** The screen is gone: what has not begun never does. */
    private fun leave(change: Change) = synchronized(this) {
        change.left = true
        if (!change.begun) {
            if (running === change) running = null
            change.job.cancel()
        }
    }

    private fun over(change: Change, answer: MemoryAnswer<Any?>) = synchronized(this) {
        val problem = (answer as? MemoryAnswer.No)?.problem
        when (problem) {
            MemoryProblem.UNKNOWN -> unknown = unknown + change.key
            // The rig changes only the very version that was seen, so an earlier change of it comes too late now.
            null, MemoryProblem.DONE_ACCESS_ENDED, MemoryProblem.GONE, MemoryProblem.CHANGED ->
                unknown = unknown.filterTo(HashSet()) { it.first != change.key.first }.also {
                    if (change.late) it += change.key // the list was read before this: until it is read again
                }
            else -> Unit // this one was not made, which says nothing about an earlier one
        }
        untold = change to answer
        running = null
        tell()
    }

    /** The rig's whole list: a memory that is no longer there as it was has been changed, and cannot be again. */
    fun seen(whole: List<RememberedItem>) = synchronized(this) {
        unknown = unknown.intersect(whole.mapTo(HashSet()) { it.id to it.version })
        tell()
    }

    /** What came of the change a screen was left with, once. */
    fun untold(by: String): MemoryAnswer<Any?>? = synchronized(this) {
        untold?.takeIf { it.first.by == by }?.second.also { untold = null }
    }

    private fun tell() { unsettled = unknown.isNotEmpty() || running?.late == true }

    companion object {
        /** Longer than the client gives the rig ([dk.ternedal.modelrig.net.PersonalMemoryClient]). */
        const val PATIENCE_MS = 65_000L

        private val rigs = ConcurrentHashMap<String, PersonalMemoryChanges>()
        fun at(baseUrl: String) = rigs.getOrPut(baseUrl.trimEnd('/')) { PersonalMemoryChanges() }
    }
}
