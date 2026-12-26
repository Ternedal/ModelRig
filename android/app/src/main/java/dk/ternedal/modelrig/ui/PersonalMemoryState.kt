package dk.ternedal.modelrig.ui

import androidx.compose.runtime.RememberObserver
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
import kotlinx.coroutines.Deferred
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
    /** The rig said that this one was not made. */
    var refused = false
    /** A list begun after it no longer had that version, so whatever its call says, it cannot be made any more. */
    var over = false
}

/**
 * One rig's changes, whichever pairing asked for them: the rig has one set of memories. Main thread only.
 * It holds nobody's reading back, but there is never more than one change at a rig.
 */
internal class PersonalMemoryRig {
    /** The change whose call has not come back, also when the screen has stopped waiting for it. */
    var atIt: MemoryChange? = null
    /** Changes that nobody knows the end of. The rig may still make them. */
    var open = emptyList<MemoryChange>()
    /** By a SHA-256 of the token. */
    val pairings = HashMap<String, PersonalMemoryState>()

    fun questions() = (open + listOfNotNull(atIt)).distinct()
}

/**
 * What Hukommelse shows, and what it has asked the [rig] for. There is one for a pairing, and it outlives
 * the screen, because a change does: whoever opens the screen sees the same one. It is used on the main
 * thread only. When the last screen is left, everything the memories say is let go at once, and so is
 * the way to the rig; what stays is ids, versions and what came of the changes. Nothing is saved.
 */
internal class PersonalMemoryState(
    private val io: CoroutineDispatcher = Dispatchers.IO,
    main: CoroutineDispatcher = Dispatchers.Main.immediate,
    private val patience: Long = PATIENCE_MS,
    private val rig: PersonalMemoryRig = PersonalMemoryRig(),
) {
    /** One thing at a time. The one that is no longer [turn] has nothing more to say here. */
    private class Turn {
        var change: MemoryChange? = null
        var call = Call()
        /** It is reading the list from its beginning, and so needs nothing of what is shown. */
        var beginning = false
    }

    /** Either a call is begun or it is given up, never both: whoever is first here decides. */
    private class Call {
        private val decided = AtomicBoolean()
        fun claim() = decided.compareAndSet(false, true)
    }
    private class GivenUp : Exception()

    /** What came of a change: [now] in the visit it was asked in, [text] when it has to say which one it was. */
    class Outcome(val change: MemoryChange, val now: String, val text: String, val bad: Boolean)

    private val scope = CoroutineScope(SupervisorJob() + main)
    private var api: PersonalMemoryApi? = null
    private var screens = 0
    var visit = 0
        private set
    /** The visit whose first reading is begun, by whichever of its screens came first. */
    private var arrived = -1
    private var readings = 0
    /** The newest reading that gave a list from its beginning: the rig allowed that much. Asking proves nothing. */
    private var allowed = 0
    private var turn by mutableStateOf<Turn?>(null)

    /** The change this pairing has at the rig, though its call was given its time or its turn is over. */
    private var stuck: MemoryChange? = null
    /** [stuck] has lost its turn, but not yet run out of time. */
    private var followed = false
    /** The questions there were when the list was begun to be read: only those can it answer. */
    private var known = emptySet<MemoryChange>()
    /** Changes another pairing has asked for since then. The list may be from before their memory was. */
    private var during = emptySet<MemoryChange>()
    /** Changes that may have been made after some of what is shown was read. */
    private var doubts by mutableStateOf(emptySet<MemoryChange>())
    private var drawn = emptySet<Outcome>()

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
    /** A change is at the rig that the screen does not otherwise show: from an earlier visit, or from before the access ended. */
    var waiting by mutableStateOf(false)
        private set
    /** Why something else than a change did not go well. */
    var trouble by mutableStateOf<String?>(null)
        private set
    /** What came of the last change. An outcome is here or in [outcomes], never both, until it has been drawn. */
    var said by mutableStateOf<Outcome?>(null)
        private set
    /** The list has been read again because of [said]. */
    var lookedAgain by mutableStateOf(false)
        private set
    /** What came of changes after the screen had stopped waiting for them, or was gone. */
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

    fun enter(way: PersonalMemoryApi?) {
        if (++screens > 1) return // they show the same
        api = way
        waiting = turn?.change != null || followed
    }

    /** The first reading of a visit. A change that is at the rig is waited for, and reads when it is over. */
    suspend fun arrive() {
        if (screens == 0 || arrived == visit) return
        arrived = visit
        alone { first(it) }
    }

    /** From here on nothing that has not begun is sent, and nothing that was read is kept or shown. */
    fun leave() {
        if (--screens > 0) return
        visit++
        giveUp()
        sayLater()
        letGo()
        api = null
        waiting = false
        trouble = null
        drawn = emptySet()
    }

    /** Exactly [these] have been on the screen in that visit, so they need not be said again. */
    fun saw(these: List<Outcome>, during: Int) {
        if (during == visit) drawn = drawn + these
    }

    /** What has been drawn is over; what has not is said until it is. */
    private fun sayLater() {
        outcomes = (outcomes + listOfNotNull(said)).filter { it !in drawn }
        said = null
        lookedAgain = false
    }

    /** How many have been given this state, whether or not they have entered yet ([PersonalMemoryDesk]). */
    var holders = 0

    /** Nobody has it, and nothing is asked or left to say. */
    val idle get() = holders == 0 && screens == 0 && turn == null && stuck == null && outcomes.isEmpty()

    /** The screen is left. What has not begun never does. A change that has begun keeps its turn. */
    private fun giveUp() {
        val now = turn ?: return
        val begun = !now.call.claim()
        if (!begun || now.change == null) drop(now)
    }

    private fun drop(now: Turn) {
        now.change?.let {
            rig.atIt = null
            settle(it, MemoryAnswer.No(MemoryProblem.UNAVAILABLE)) // never sent
        }
        turn = null
    }

    /**
     * The rig has said that this phone may not see it any more. The one way that is met, whoever heard it:
     * what is shown goes, what has not begun never does, and no answer to what has begun is put on the
     * screen or read further from. A change that has begun is still owned until it is over ([late]).
     * [sparing] a new list that is on its way: it was asked for later, and has nothing of the old one.
     */
    private fun shut(sparing: Boolean) {
        turn?.let { now ->
            val begun = !now.call.claim()
            if (begun && now.change != null) {
                stuck = now.change
                followed = true
                waiting = true
                turn = null
            } else if (!(begun && sparing && now.beginning)) drop(now)
        }
        letGo()
    }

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
        sayLater()
        first(it)
    }

    suspend fun more() = alone {
        if (next.isEmpty()) return@alone
        sayLater()
        when (val page = read(it, next)) {
            is MemoryAnswer.Ok -> {
                items = (items + page.value.items).distinctBy { row -> row.id }
                next = page.value.nextCursor
                trouble = null
                // It says what can no longer happen, but not that the pages before it were read after
                // it happened: [doubts] stay until the list is read from its beginning.
                if (loaded && next.isEmpty()) answerKnown()
            }
            is MemoryAnswer.No -> notRead(page.problem)
        }
    }

    suspend fun save() = alone {
        val item = editing ?: return@alone
        val text = draft.trim()
        if (!PersonalMemoryText.canSave(item.value, text)) return@alone
        when (val done = change(it, item, forgets = false) { way -> way.correct(item, text) }) {
            is MemoryAnswer.Ok -> {
                items = listOf(done.value) + items.filter { row -> row.id != item.id && row.id != done.value.id }
                stopEditing()
            }
            is MemoryAnswer.No -> changeFailed(it, done.problem)
        }
    }

    suspend fun forget() = alone {
        val item = forgetting ?: return@alone
        val done = change(it, item, forgets = true) { way -> way.forget(item) }
        forgetting = null
        when (done) {
            is MemoryAnswer.Ok -> {
                items = items.filter { row -> row.id != item.id }
                if (editing?.id == item.id) stopEditing()
                if (items.isEmpty()) first(it) // the last one shown is not known to be the last one there is
            }
            is MemoryAnswer.No -> changeFailed(it, done.problem)
        }
    }

    private suspend fun first(me: Turn) {
        loaded = false
        next = "" // the next page belongs to the list that is being replaced, also if that fails
        known = rig.questions().toSet()
        during = emptySet()
        me.beginning = true
        val number = readings + 1
        when (val page = read(me, "")) {
            is MemoryAnswer.Ok -> {
                allowed = number
                items = page.value.items
                next = page.value.nextCursor
                loaded = true
                val whole = next.isEmpty()
                doubts = (known.filter { !whole || canStillBeMade(it) } + during).filterTo(HashSet()) { !it.refused }
                if (whole) answerKnown()
                stale = false
                trouble = null
                // What is being corrected may no longer be what the rig has.
                if (editing != null && editing !in items) stopEditing()
            }
            is MemoryAnswer.No -> {
                stale = items.isNotEmpty()
                notRead(page.problem)
            }
        }
    }

    /** The whole list is read. What was asked after it was begun is not for it to say. */
    private fun answerKnown() {
        known.forEach { if (!canStillBeMade(it)) it.over = true }
        rig.open = rig.open.filter { !it.over }
    }

    /** Asked of a whole list: the rig changes only the very version that was seen. */
    private fun canStillBeMade(change: MemoryChange) =
        items.any { it.id == change.id && it.version == change.version }

    private suspend fun changeFailed(me: Turn, problem: MemoryProblem) {
        if (endsAccess(problem)) letGo()
        if (!maybeOld(problem)) return // nothing was changed, and what was written is still there to try again
        // What is shown may be out of date: look again, while why is being said.
        stopEditing()
        stale = items.isNotEmpty() // already now, while it is being read again
        first(me)
        lookedAgain = loaded
    }

    private fun maybeOld(problem: MemoryProblem) =
        problem == MemoryProblem.GONE || problem == MemoryProblem.CHANGED || problem == MemoryProblem.UNKNOWN

    private fun notRead(problem: MemoryProblem) {
        trouble = PersonalMemoryText.of(problem, changing = false)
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

    /** Whatever holds the call up, the screen is told in time. After that only a refusal of access is heard. */
    private suspend fun read(me: Turn, cursor: String): MemoryAnswer<MemoryPage> {
        val way = api ?: throw GivenUp()
        val call = Call().also { me.call = it }
        val number = ++readings
        val asked = scope.async(io) { if (call.claim()) way.page(cursor) else null }
        val inTime = withTimeoutOrNull(patience) { asked.await() }
        val begun = !call.claim()
        if (turn !== me) throw GivenUp()
        if (inTime != null) return inTime
        if (begun) scope.launch {
            val problem = (asked.await() as? MemoryAnswer.No)?.problem
            if (problem != null && endsAccess(problem) && number > allowed && screens > 0) {
                shut(sparing = true)
                trouble = PersonalMemoryText.of(problem, changing = false)
            }
        }
        val back = if (asked.isCompleted) asked.await() else null // though its time ran out
        return back ?: MemoryAnswer.No(MemoryProblem.UNREACHABLE)
    }

    /** The answer, if it is still for the visit that asked; else it is told as an outcome, and the list is read. */
    private suspend fun <T> change(me: Turn, item: RememberedItem, forgets: Boolean, ask: (PersonalMemoryApi) -> MemoryAnswer<T>): MemoryAnswer<T> {
        val way = api ?: throw GivenUp()
        sayLater()
        if (rig.atIt != null) {
            trouble = PersonalMemoryText.STILL_AT_IT
            forgetting = null
            throw GivenUp() // nothing was sent
        }
        val asked = visit
        val change = MemoryChange(item.id, item.version, forgets)
        val call = Call().also { me.call = it }
        me.change = change
        rig.atIt = change
        // What another pairing with this rig shows, or is reading, may be from before it.
        others().forEach { it.during += change; it.doubts += change }
        val asking = scope.async(io) {
            if (!call.claim()) null
            else try { ask(way) } catch (e: Exception) { MemoryAnswer.No(MemoryProblem.UNKNOWN) }
        }
        var answer = withTimeoutOrNull(patience) { asking.await() }
        if (turn !== me) { // left before it began, or the access ended while it was at the rig
            if (stuck === change) {
                followed = false
                waiting = false
                if (answer == null) MemoryAnswer.No(MemoryProblem.UNKNOWN).let { // said in time here too
                    settle(change, it)
                    tell(change, it)
                }
                follow(change, asking)
            }
            throw GivenUp()
        }
        if (answer == null) {
            if (call.claim()) answer = MemoryAnswer.No(MemoryProblem.UNAVAILABLE) // never begun
            else {
                stuck = change
                answer = MemoryAnswer.No(MemoryProblem.UNKNOWN)
            }
        }
        me.change = null
        waiting = false
        if (stuck == null) rig.atIt = null
        trouble = null
        settle(change, answer)
        if (answer is MemoryAnswer.Ok) doubts = doubts.filterTo(HashSet()) { it.id != change.id }
        if (visit == asked) said = outcome(change, answer) else tell(change, answer)
        if (stuck != null) {
            // Not before that it is unknown is in its place, so that its real end is the last word.
            follow(change, asking)
            if (turn !== me) throw GivenUp() // it ended the access
        }
        if (visit == asked) return answer
        if (screens > 0) first(me)
        throw GivenUp()
    }

    /** To the end of its call, which may be back already: then that is met here and now, before anything is read. */
    private suspend fun follow(change: MemoryChange, asking: Deferred<MemoryAnswer<Any?>?>) {
        if (asking.isCompleted) asking.await()?.let { late(change, it) }
        else scope.launch { asking.await()?.let { late(change, it) } }
    }

    private fun others() = rig.pairings.values.filter { it !== this }

    private fun settle(change: MemoryChange, answer: MemoryAnswer<Any?>) {
        val problem = (answer as? MemoryAnswer.No)?.problem
        rig.open = when (problem) {
            MemoryProblem.UNKNOWN -> if (change.over || change in rig.open) rig.open else rig.open + change
            // The rig changes only the version that was seen. This one was the last there was of the memory...
            null, MemoryProblem.DONE_ACCESS_ENDED, MemoryProblem.GONE -> rig.open.filter { it.id != change.id }
            // ...and here only this one is known to be over: a question about a newer one is as open as before.
            MemoryProblem.CHANGED -> rig.open.filter { it.id != change.id || it.version != change.version }
            else -> { // this one was not made, which says nothing about an earlier one
                change.refused = true
                (others() + this).forEach { it.doubts -= change }
                rig.open - change
            }
        }
    }

    /** The call came back after all. What is shown may have been read before it was over, and says so. */
    private fun late(change: MemoryChange, answer: MemoryAnswer<Any?>) {
        stuck = null
        rig.atIt = null
        settle(change, answer)
        tell(change, answer)
        if (endsAccess((answer as? MemoryAnswer.No)?.problem)) {
            shut(sparing = false) // when the rig decided is not known, so a list that is on its way may be from before
            trouble = null
        }
    }

    private fun tell(change: MemoryChange, answer: MemoryAnswer<Any?>) {
        if (said?.change === change) said = null
        outcomes = outcomes.filter { it.change !== change } + outcome(change, answer)
    }

    private fun outcome(change: MemoryChange, answer: MemoryAnswer<Any?>): Outcome {
        val problem = (answer as? MemoryAnswer.No)?.problem
        val what = when {
            problem != null -> PersonalMemoryText.of(problem, changing = true)
            change.forgets -> PersonalMemoryText.FORGOTTEN
            else -> PersonalMemoryText.CORRECTED
        }
        val which = if (change.forgets) PersonalMemoryText.EARLIER_FORGET else PersonalMemoryText.EARLIER_CORRECT
        return Outcome(change, what, which + what, bad = problem != null && !maybeOld(problem))
    }

    private suspend fun alone(what: suspend (Turn) -> Unit) {
        if (busy || screens == 0) return
        if (api == null) {
            trouble = PersonalMemoryText.NO_RIG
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

/**
 * The one [PersonalMemoryState] of each pairing, for as long as somebody has it, it has something at its
 * rig or something to say. After that only what may still happen at the rig is kept. Main thread only.
 */
internal class PersonalMemoryDesk(private val fresh: (PersonalMemoryRig) -> PersonalMemoryState = { PersonalMemoryState(rig = it) }) {
    private val rigs = HashMap<String, PersonalMemoryRig>()

    /** To be given [back]. It is held from this moment, so there is never a second one while this one is in use. */
    fun take(baseUrl: String, token: String): PersonalMemoryState {
        val by = MessageDigest.getInstance("SHA-256").digest(token.toByteArray()).joinToString("") { "%02x".format(it) }
        val rig = rigs.getOrPut(baseUrl.trimEnd('/')) { PersonalMemoryRig() }
        return rig.pairings.getOrPut(by) { fresh(rig) }.also { it.holders++; tidy() }
    }

    fun back(state: PersonalMemoryState) {
        state.holders--
        tidy()
    }

    private fun tidy() {
        rigs.values.forEach { rig -> rig.pairings.values.removeAll { it.idle } }
        rigs.values.removeAll { it.pairings.isEmpty() && it.questions().isEmpty() }
    }

    /** Has the state for as long as the composition that made it remembers it, also if that never got to the screen. */
    inner class Loan(baseUrl: String, token: String) : RememberObserver {
        val state = take(baseUrl, token)
        override fun onRemembered() = Unit
        override fun onForgotten() = back(state)
        override fun onAbandoned() = back(state)
    }

    companion object { val app = PersonalMemoryDesk() }
}
