package dk.ternedal.modelrig.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import dk.ternedal.modelrig.logic.PersonalMemoryText
import dk.ternedal.modelrig.net.MemoryAnswer
import dk.ternedal.modelrig.net.MemoryPage
import dk.ternedal.modelrig.net.MemoryProblem
import dk.ternedal.modelrig.net.PersonalMemoryApi
import dk.ternedal.modelrig.net.RememberedItem
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.security.MessageDigest
import java.util.concurrent.atomic.AtomicBoolean

/** A change the rig is asked for: which memory, as it was seen, but never what it says. */
internal class MemoryChange(val id: String, val version: String, val forgets: Boolean) {
    private val decided = AtomicBoolean()

    /** Either the call is begun or it is given up, never both: whoever is first here decides. */
    fun claim() = decided.compareAndSet(false, true)

    /** The rig said that this one was not made. */
    var refused = false
}

/**
 * What Hukommelse shows, and what it has asked the rig for. There is one for a pairing, and it outlives
 * the screen, because a change does: whoever opens the screen sees the same one. It is used on the main
 * thread only. When the last screen is left, everything the memories say is let go at once, and so is
 * the way to the rig; what stays is ids, versions and what came of the changes. Nothing is saved.
 */
internal class PersonalMemoryState(
    private val io: CoroutineDispatcher = Dispatchers.IO,
    main: CoroutineDispatcher = Dispatchers.Main.immediate,
    private val patience: Long = PATIENCE_MS,
    open: List<MemoryChange> = emptyList(),
) {
    /** One thing at a time. The one that is no longer [turn] has nothing more to say here. */
    private class Turn { var change: MemoryChange? = null }
    private class GivenUp : Exception()
    class Outcome(val change: MemoryChange, val text: String)

    private val scope = CoroutineScope(SupervisorJob() + main)
    private var api: PersonalMemoryApi? = null
    private var screens = 0
    private var visit = 0
    private var turn by mutableStateOf<Turn?>(null)

    /** Changes that nobody knows the end of. The rig may still make them. */
    private var open = open
    /** The one of them whose call has not come back, though it was given its time. */
    private var stuck: MemoryChange? = null
    /** Changes that may have been made after some of what is shown was read. */
    private var doubts by mutableStateOf(emptySet<MemoryChange>())
    private var drawn = emptyList<Outcome>()

    var items by mutableStateOf<List<RememberedItem>>(emptyList())
        private set
    var next by mutableStateOf("")
        private set
    /** The rig's own word on the whole list: only then may an empty one be called empty. */
    var loaded by mutableStateOf(false)
        private set
    /** What is shown was read before something that may have changed it, or could not be read again. */
    var stale by mutableStateOf(false)
        private set
    /** What is shown can be from before a change that nobody knew the end of. */
    val unsettled get() = doubts.isNotEmpty() && (items.isNotEmpty() || loaded)
    val busy get() = turn != null
    /** The screen was opened while a change from an earlier visit is at the rig, and it waits for that. */
    var waiting by mutableStateOf(false)
        private set
    var notice by mutableStateOf<String?>(null)
        private set
    var error by mutableStateOf<String?>(null)
        private set
    /** What came of changes after the screen had stopped waiting for them. */
    var outcomes by mutableStateOf(emptyList<Outcome>())
        private set
    var editing by mutableStateOf<RememberedItem?>(null)
        private set
    var draft by mutableStateOf("")
        private set
    var forgetting by mutableStateOf<RememberedItem?>(null)
        private set

    /** What is done here goes on when the screen is left. */
    fun go(what: suspend PersonalMemoryState.() -> Unit): Job = scope.launch { what() }

    fun enter(rig: PersonalMemoryApi?) {
        if (++screens > 1) return // they show the same
        api = rig
        waiting = turn?.change != null
    }

    /** The first reading of a visit. A change that is at the rig is waited for, and reads when it is over. */
    suspend fun arrive() {
        if (screens == 1) alone { first(it) }
    }

    /** From here on nothing that has not begun is sent, and nothing that was read is kept or shown. */
    fun leave() {
        if (--screens > 0) return
        visit++
        turn?.let { if (it.change?.claim() != false) turn = null }
        letGo()
        api = null
        waiting = false
        error = null
        notice = null
        outcomes = outcomes - drawn.toSet()
        drawn = emptyList()
    }

    /** [these] have been on the screen, so the next visit need not say them. */
    fun saw(these: List<Outcome>) { drawn = these }

    /** For the next pairing with the same rig: what may still happen there. */
    fun questions(): List<MemoryChange> = open + listOfNotNull(turn?.change).filter { it !in open }

    // Asked in every way in, not only shown on the buttons: a tap can have been on its way since
    // before the list was cleared, and must not bring a memory back.
    fun edit(item: RememberedItem) {
        if (busy || item !in items || !item.canCorrect) return
        editing = item
        draft = item.value
    }

    fun write(text: String) {
        if (!busy && editing != null) draft = text
    }

    fun askToForget(item: RememberedItem) {
        if (!busy && item in items && item.canForget) forgetting = item
    }

    fun keep() {
        if (!busy) forgetting = null
    }

    fun cancelEditing() {
        if (!busy) stopEditing()
    }

    private fun stopEditing() {
        editing = null
        draft = ""
    }

    suspend fun reload() = alone {
        notice = null
        outcomes = outcomes - drawn.toSet()
        first(it)
    }

    suspend fun more() = alone {
        if (next.isEmpty()) return@alone
        when (val page = read(it, next)) {
            is MemoryAnswer.Ok -> {
                items = (items + page.value.items).distinctBy { row -> row.id }
                next = page.value.nextCursor
                error = null
                // It says what can no longer happen, but not that the pages before it were read after
                // it happened: [doubts] stay until the list is read from its beginning.
                if (loaded && next.isEmpty()) open = open.filter(::canStillBeMade)
            }
            is MemoryAnswer.No -> failed(page.problem, changing = false)
        }
    }

    suspend fun save() = alone {
        val item = editing ?: return@alone
        val text = draft.trim()
        if (!PersonalMemoryText.canSave(item.value, text)) return@alone
        when (val done = change(it, item, forgets = false) { rig -> rig.correct(item, text) }) {
            is MemoryAnswer.Ok -> {
                items = listOf(done.value) + items.filter { row -> row.id != item.id && row.id != done.value.id }
                stopEditing()
                succeeded(PersonalMemoryText.CORRECTED)
            }
            is MemoryAnswer.No -> changeFailed(it, done.problem)
        }
    }

    suspend fun forget() = alone {
        val item = forgetting ?: return@alone
        val done = change(it, item, forgets = true) { rig -> rig.forget(item) }
        forgetting = null
        when (done) {
            is MemoryAnswer.Ok -> {
                items = items.filter { row -> row.id != item.id }
                if (editing?.id == item.id) stopEditing()
                succeeded(PersonalMemoryText.FORGOTTEN)
                if (items.isEmpty()) { // the last one shown is not known to be the last one there is
                    first(it)
                    notice = PersonalMemoryText.FORGOTTEN
                }
            }
            is MemoryAnswer.No -> changeFailed(it, done.problem)
        }
    }

    private suspend fun first(me: Turn) {
        loaded = false
        next = "" // the next page belongs to the list that is being replaced, also if that fails
        val before = open
        when (val page = read(me, "")) {
            is MemoryAnswer.Ok -> {
                items = page.value.items
                next = page.value.nextCursor
                loaded = true
                val whole = next.isEmpty()
                doubts = (before + open).filterTo(HashSet()) { !it.refused && (!whole || canStillBeMade(it)) }
                if (whole) open = open.filter(::canStillBeMade)
                stale = false
                error = null
                // What is being corrected may no longer be what the rig has.
                if (editing != null && editing !in items) stopEditing()
            }
            is MemoryAnswer.No -> {
                stale = items.isNotEmpty()
                failed(page.problem, changing = false)
            }
        }
    }

    /** Asked of a whole list: the rig changes only the very version that was seen. */
    private fun canStillBeMade(change: MemoryChange) =
        change === stuck || items.any { it.id == change.id && it.version == change.version }

    private suspend fun changeFailed(me: Turn, problem: MemoryProblem) {
        failed(problem, changing = true)
        when (problem) {
            // What is shown may be out of date: look again, and keep saying why.
            MemoryProblem.GONE, MemoryProblem.CHANGED, MemoryProblem.UNKNOWN -> {
                val why = error
                stopEditing()
                error = null
                stale = items.isNotEmpty() // already now, while it is being read again
                first(me)
                notice = if (loaded) "$why ${PersonalMemoryText.READ_AGAIN}" else why
            }
            else -> Unit // nothing was changed, and what was written is still there to try again
        }
    }

    private fun failed(problem: MemoryProblem, changing: Boolean) {
        notice = null
        error = PersonalMemoryText.of(problem, changing)
        if (endsAccess(problem)) letGo()
    }

    /** No longer this phone's to see. */
    private fun endsAccess(problem: MemoryProblem?) = when (problem) {
        MemoryProblem.OFF, MemoryProblem.NO_GRANT, MemoryProblem.UNPAIRED, MemoryProblem.DONE_ACCESS_ENDED -> true
        else -> false
    }

    private fun letGo() {
        items = emptyList()
        next = ""
        loaded = false
        stale = false
        doubts = emptySet()
        forgetting = null
        stopEditing()
    }

    private fun succeeded(text: String) {
        error = null
        notice = text
    }

    /** Whatever holds the call up, the screen is told in time; an answer after that is not used. */
    private suspend fun read(me: Turn, cursor: String): MemoryAnswer<MemoryPage> {
        val rig = api ?: throw GivenUp()
        val asked = scope.async(io) { rig.page(cursor) }
        val answer = withTimeoutOrNull(patience) { asked.await() }
        if (answer == null) asked.cancel()
        if (turn !== me) throw GivenUp()
        return answer ?: MemoryAnswer.No(MemoryProblem.UNREACHABLE)
    }

    /** The answer, if it is still for the visit that asked; else it is told as an outcome, and the list is read. */
    private suspend fun <T> change(me: Turn, item: RememberedItem, forgets: Boolean, ask: (PersonalMemoryApi) -> MemoryAnswer<T>): MemoryAnswer<T> {
        if (stuck != null) {
            notice = null
            error = PersonalMemoryText.STILL_AT_IT
            forgetting = null
            throw GivenUp() // nothing was sent
        }
        val rig = api ?: throw GivenUp()
        val asked = visit
        val change = MemoryChange(item.id, item.version, forgets)
        me.change = change
        val call = scope.async(io) {
            if (!change.claim()) null
            else try { ask(rig) } catch (e: Exception) { MemoryAnswer.No(MemoryProblem.UNKNOWN) }
        }
        var answer = withTimeoutOrNull(patience) { call.await() }
        if (turn !== me) throw GivenUp() // left before it began
        if (answer == null) {
            if (change.claim()) answer = MemoryAnswer.No(MemoryProblem.UNAVAILABLE) // never begun
            else {
                stuck = change
                scope.launch { call.await()?.let { late(change, it) } }
                answer = MemoryAnswer.No(MemoryProblem.UNKNOWN)
            }
        }
        me.change = null
        waiting = false
        settle(change, answer)
        if (answer is MemoryAnswer.Ok) doubts = doubts.filterTo(HashSet()) { it.id != change.id }
        if (visit == asked) return answer
        tell(change, answer)
        if (screens > 0) first(me)
        throw GivenUp()
    }

    private fun settle(change: MemoryChange, answer: MemoryAnswer<Any?>) {
        val problem = (answer as? MemoryAnswer.No)?.problem
        open = when (problem) {
            MemoryProblem.UNKNOWN -> if (change in open) open else open + change
            // The rig changes only the version that was seen, so an earlier change of it comes too late now.
            null, MemoryProblem.DONE_ACCESS_ENDED, MemoryProblem.GONE, MemoryProblem.CHANGED -> open.filter { it.id != change.id }
            else -> { // this one was not made, which says nothing about an earlier one
                change.refused = true
                doubts = doubts - change
                open - change
            }
        }
    }

    /** The call came back after all. What is shown may have been read before it was over, and says so. */
    private fun late(change: MemoryChange, answer: MemoryAnswer<Any?>) {
        stuck = null
        settle(change, answer)
        val problem = (answer as? MemoryAnswer.No)?.problem
        if (screens > 0 && problem != null && endsAccess(problem)) {
            turn = null // a list that is on its way was asked for before this
            outcomes = outcomes.filter { it.change !== change }
            failed(problem, changing = true)
        } else tell(change, answer)
    }

    private fun tell(change: MemoryChange, answer: MemoryAnswer<Any?>) {
        val what = when {
            answer is MemoryAnswer.No -> PersonalMemoryText.of(answer.problem, changing = true)
            change.forgets -> PersonalMemoryText.FORGOTTEN
            else -> PersonalMemoryText.CORRECTED
        }
        val text = (if (change.forgets) PersonalMemoryText.EARLIER_FORGET else PersonalMemoryText.EARLIER_CORRECT) + what
        outcomes = outcomes.filter { it.change !== change } + Outcome(change, text)
    }

    private suspend fun alone(what: suspend (Turn) -> Unit) {
        if (busy) return
        if (api == null) {
            error = PersonalMemoryText.NO_RIG
            return
        }
        val me = Turn()
        turn = me
        try {
            what(me)
        } catch (e: GivenUp) {
            // said already, or nobody is there to be told
        } finally {
            if (turn === me) turn = null
        }
    }

    companion object {
        /** A little longer than the client gives the rig ([dk.ternedal.modelrig.net.PersonalMemoryClient]). */
        const val PATIENCE_MS = 65_000L
    }
}

/** The one [PersonalMemoryState] of the pairing the app has now. Of earlier ones only open questions are kept. */
internal class PersonalMemoryDesk(private val fresh: (List<MemoryChange>) -> PersonalMemoryState = { PersonalMemoryState(open = it) }) {
    private var base = ""
    private var pairing = ""
    private var state: PersonalMemoryState? = null
    private val questions = HashMap<String, List<MemoryChange>>()

    fun of(baseUrl: String, token: String): PersonalMemoryState {
        val rig = baseUrl.trimEnd('/')
        val by = MessageDigest.getInstance("SHA-256").digest(token.toByteArray()).joinToString("") { "%02x".format(it) }
        state?.let { if (rig == base && by == pairing) return it else questions[base] = it.questions() }
        base = rig
        pairing = by
        return fresh(questions.remove(rig).orEmpty()).also { state = it }
    }

    companion object { val app = PersonalMemoryDesk() }
}
