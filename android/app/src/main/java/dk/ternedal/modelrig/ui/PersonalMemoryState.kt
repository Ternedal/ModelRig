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
    /** The rig said that this one was not made. */
    var refused = false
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
    private class Turn { var change: MemoryChange? = null; var call = Call() }

    /** Either a call is begun or it is given up, never both: whoever is first here decides. */
    private class Call {
        private val decided = AtomicBoolean()
        fun claim() = decided.compareAndSet(false, true)
    }
    private class GivenUp : Exception()
    /** The result is the one source of its text, both now and when told as an earlier result. */
    class Outcome(val change: MemoryChange, val message: String, val problem: MemoryProblem?) {
        val text get() = (if (change.forgets) PersonalMemoryText.EARLIER_FORGET else PersonalMemoryText.EARLIER_CORRECT) + message
        val asNotice get() = problem == null || problem == MemoryProblem.GONE ||
            problem == MemoryProblem.CHANGED || problem == MemoryProblem.UNKNOWN
    }

    /** A snapshot of one line actually to be composed; only an outcome line can acknowledge an outcome. */
    data class Message(val text: String, val danger: Boolean, val outcome: Outcome? = null)

    private val scope = CoroutineScope(SupervisorJob() + main)
    private var api: PersonalMemoryApi? = null
    private var screens = 0
    private var arrived = false
    var visit = 0
        private set
    private var turn by mutableStateOf<Turn?>(null)

    /** The change this pairing has at the rig, though its call was given its time. */
    private var stuck: MemoryChange? = null
    /** Only questions known when the first page was asked for can be answered by that list. */
    private var knownAtStart = emptySet<MemoryChange>()
    /** Includes questions started during the read; even a whole old snapshot cannot settle those. */
    private var since = emptySet<MemoryChange>()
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
    /** The screen was opened while a change from an earlier visit is at the rig, and it waits for that. */
    var waiting by mutableStateOf(false)
        private set
    /** Read or admission errors are separate from the result of a change. */
    private var otherError by mutableStateOf<String?>(null)
    private var readAgain by mutableStateOf(false)
    /** The current change result, rendered directly until it is moved to [outcomes] or acknowledged. */
    var said by mutableStateOf<Outcome?>(null)
        private set
    /** What came of changes after the screen had stopped waiting for them, or was gone. */
    var outcomes by mutableStateOf(emptyList<Outcome>())
        private set
    private fun currentText(outcome: Outcome) =
        if (readAgain) "${outcome.message} ${PersonalMemoryText.READ_AGAIN}" else outcome.message

    val notice get() = said?.takeIf { it.asNotice }?.let(::currentText)
    val error get() = otherError ?: said?.takeUnless { it.asNotice }?.let(::currentText)

    /** The very same immutable rows drive rendering and acknowledgement. */
    fun messages(): List<Message> = buildList {
        otherError?.let { add(Message(it, danger = true)) }
        said?.let { add(Message(currentText(it), danger = !it.asNotice, outcome = it)) }
        outcomes.forEach { add(Message(it.text, danger = false, outcome = it)) }
    }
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
        arrived = false
        api = way
        waiting = turn?.change != null
    }

    /** The first reading of a visit. A change that is at the rig is waited for, and reads when it is over. */
    suspend fun arrive() {
        if (screens <= 0 || arrived) return
        arrived = true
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
        otherError = null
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
        readAgain = false
    }

    /** Nothing is shown, asked or left to say. */
    val idle get() = screens == 0 && turn == null && stuck == null && outcomes.isEmpty()

    /** What has not begun never does. A change that has begun keeps its turn; a reading's answer is not used. */
    private fun giveUp() {
        val now = turn ?: return
        val notBegun = now.call.claim()
        if (now.change != null && !notBegun) return
        now.change?.let { change ->
            rig.atIt = null
            // No call was made. Do not leave this reservation as doubt on another screen.
            settle(change, MemoryAnswer.No(MemoryProblem.UNAVAILABLE))
        }
        turn = null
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
        when (val page = read(it, next)) {
            is MemoryAnswer.Ok -> {
                items = (items + page.value.items).distinctBy { row -> row.id }
                next = page.value.nextCursor
                otherError = null
                // A whole list can answer questions it knew at the start, not changes that arose
                // while it was read. Earlier pages may still be old, so [doubts] stay until first().
                if (loaded && next.isEmpty()) settleFromWholeList()
            }
            is MemoryAnswer.No -> failedReading(page.problem)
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
                if (items.isEmpty()) { // the last one shown is not known to be the last one there is
                    first(it)
                }
            }
            is MemoryAnswer.No -> changeFailed(it, done.problem)
        }
    }

    private suspend fun first(me: Turn) {
        loaded = false
        next = "" // the next page belongs to the list that is being replaced, also if that fails
        knownAtStart = rig.questions().toSet()
        since = knownAtStart
        when (val page = read(me, "")) {
            is MemoryAnswer.Ok -> {
                items = page.value.items
                next = page.value.nextCursor
                loaded = true
                val whole = next.isEmpty()
                doubts = since.filterTo(HashSet()) {
                    !it.refused && (!whole || it !in knownAtStart || canStillBeMade(it))
                }
                if (whole) settleFromWholeList()
                stale = false
                otherError = null
                // What is being corrected may no longer be what the rig has.
                if (editing != null && editing !in items) stopEditing()
            }
            is MemoryAnswer.No -> {
                stale = items.isNotEmpty()
                failedReading(page.problem)
            }
        }
    }

    /** Asked of a whole list: the rig changes only the very version that was seen. */
    private fun canStillBeMade(change: MemoryChange) =
        items.any { it.id == change.id && it.version == change.version }

    private fun settleFromWholeList() {
        rig.open = rig.open.filter { it !in knownAtStart || canStillBeMade(it) }
    }

    private suspend fun changeFailed(me: Turn, problem: MemoryProblem) {
        if (endsAccess(problem)) letGo()
        when (problem) {
            // The result is already shown by said; look again without replacing that result.
            MemoryProblem.GONE, MemoryProblem.CHANGED, MemoryProblem.UNKNOWN -> {
                val result = said
                stopEditing()
                stale = items.isNotEmpty() // already now, while it is being read again
                first(me)
                // A late answer may have replaced this result while the list was on its way.
                if (said === result) readAgain = loaded
            }
            else -> Unit // nothing was changed, and what was written is still there to try again
        }
    }

    private fun failedReading(problem: MemoryProblem) {
        otherError = PersonalMemoryText.of(problem, changing = false)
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
        knownAtStart = emptySet()
        since = emptySet()
        forgetting = null
        stopEditing()
    }

    /** Whatever holds the call up, the screen is told in time; an answer after that is not used. */
    private suspend fun read(me: Turn, cursor: String): MemoryAnswer<MemoryPage> {
        val way = api ?: throw GivenUp()
        val call = Call().also { me.call = it }
        val asked = scope.async(io) { if (call.claim()) way.page(cursor) else null }
        val answer = withTimeoutOrNull(patience) { asked.await() }
        call.claim()
        if (turn !== me) throw GivenUp()
        return answer ?: MemoryAnswer.No(MemoryProblem.UNREACHABLE)
    }

    /** The answer, if it is still for the visit that asked; else it is told as an outcome, and the list is read. */
    private suspend fun <T> change(me: Turn, item: RememberedItem, forgets: Boolean, ask: (PersonalMemoryApi) -> MemoryAnswer<T>): MemoryAnswer<T> {
        val way = api ?: throw GivenUp()
        sayLater()
        otherError = null
        if (rig.atIt != null) {
            otherError = PersonalMemoryText.STILL_AT_IT
            forgetting = null
            throw GivenUp() // nothing was sent
        }
        val asked = visit
        val change = MemoryChange(item.id, item.version, forgets)
        val call = Call().also { me.call = it }
        me.change = change
        rig.atIt = change
        // What another pairing with this rig shows, or is reading, may be from before it.
        others().forEach { it.since += change; it.doubts += change }
        val asking = scope.async(io) {
            if (!call.claim()) null
            else try { ask(way) } catch (e: Exception) { MemoryAnswer.No(MemoryProblem.UNKNOWN) }
        }
        var answer = withTimeoutOrNull(patience) { asking.await() }
        if (turn !== me) throw GivenUp() // left before it began
        if (answer == null) {
            if (call.claim()) answer = MemoryAnswer.No(MemoryProblem.UNAVAILABLE) // never begun
            else {
                stuck = change
                scope.launch { asking.await()?.let { late(change, it) } }
                answer = MemoryAnswer.No(MemoryProblem.UNKNOWN)
            }
        }
        me.change = null
        waiting = false
        if (stuck == null) rig.atIt = null
        settle(change, answer)
        if (answer is MemoryAnswer.Ok) doubts = doubts.filterTo(HashSet()) { it.id != change.id }
        if (visit == asked) {
            said = outcome(change, answer)
            return answer
        }
        tell(change, answer)
        if (endsAccess((answer as? MemoryAnswer.No)?.problem)) letGo()
        else if (screens > 0) first(me)
        throw GivenUp()
    }

    private fun others() = rig.pairings.values.filter { it !== this }

    private fun settle(change: MemoryChange, answer: MemoryAnswer<Any?>) {
        val problem = (answer as? MemoryAnswer.No)?.problem
        rig.open = when (problem) {
            MemoryProblem.UNKNOWN -> if (change in rig.open) rig.open else rig.open + change
            // The rig changes only the version that was seen, so an earlier change of it comes too late now.
            null, MemoryProblem.DONE_ACCESS_ENDED, MemoryProblem.GONE -> rig.open.filter { it.id != change.id }
            // A conflict for this version does not say whether another version can still be changed.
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
            giveUp() // a list that is on its way was asked for before this
            letGo()
            otherError = null
        }
    }

    private fun tell(change: MemoryChange, answer: MemoryAnswer<Any?>) {
        if (said?.change === change) {
            said = null
            readAgain = false
        }
        outcomes = outcomes.filter { it.change !== change } + outcome(change, answer)
    }

    private fun outcome(change: MemoryChange, answer: MemoryAnswer<Any?>): Outcome {
        val what = when {
            answer is MemoryAnswer.No -> PersonalMemoryText.of(answer.problem, changing = true)
            change.forgets -> PersonalMemoryText.FORGOTTEN
            else -> PersonalMemoryText.CORRECTED
        }
        return Outcome(change, what, (answer as? MemoryAnswer.No)?.problem)
    }

    private suspend fun alone(what: suspend (Turn) -> Unit) {
        if (busy) return
        if (api == null) {
            otherError = PersonalMemoryText.NO_RIG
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
 * The one [PersonalMemoryState] of each pairing, for as long as it is shown, has something at its rig or
 * something to say. After that only what may still happen at the rig is kept.
 */
internal class PersonalMemoryDesk(private val fresh: (PersonalMemoryRig) -> PersonalMemoryState = { PersonalMemoryState(rig = it) }) {
    private val rigs = HashMap<String, PersonalMemoryRig>()

    /** Acquire/enter in the same main-thread call, never hand out an evictable idle state. */
    fun acquire(baseUrl: String, token: String, api: PersonalMemoryApi?): PersonalMemoryState {
        val by = MessageDigest.getInstance("SHA-256").digest(token.toByteArray()).joinToString("") { "%02x".format(it) }
        val rig = rigs.getOrPut(baseUrl.trimEnd('/')) { PersonalMemoryRig() }
        val state = rig.pairings.getOrPut(by) { fresh(rig) }
        state.enter(api)
        rigs.values.forEach { each -> each.pairings.values.removeAll { it !== state && it.idle } }
        rigs.values.removeAll { it.pairings.isEmpty() && it.questions().isEmpty() }
        return state
    }

    companion object { val app = PersonalMemoryDesk() }
}
