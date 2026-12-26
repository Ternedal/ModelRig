package dk.ternedal.modelrig.ui

import dk.ternedal.modelrig.logic.PersonalMemoryText
import dk.ternedal.modelrig.net.MemoryAnswer
import dk.ternedal.modelrig.net.MemoryPage
import dk.ternedal.modelrig.net.MemoryProblem
import dk.ternedal.modelrig.net.PersonalMemoryApi
import dk.ternedal.modelrig.net.RememberedItem
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import kotlin.coroutines.CoroutineContext

/** The screen is left, opened again or opened twice while the rig is at something. */
class PersonalMemoryStateTest {
    private val thread = Executors.newSingleThreadExecutor()
    private val mainThread = thread.submit<Thread> { Thread.currentThread() }.get()

    /** As Dispatchers.Main.immediate: what is asked for on the main thread is begun at once. */
    private val main = object : CoroutineDispatcher() {
        override fun isDispatchNeeded(context: CoroutineContext) = Thread.currentThread() !== mainThread
        override fun dispatch(context: CoroutineContext, block: Runnable) = thread.execute(block)
    }
    private val gates = mutableListOf<CountDownLatch>()
    private val WAIT = 20L
    private val both = listOf("save", "forget")

    @After
    fun end() { gates.forEach { it.countDown() }; thread.shutdown() }

    private fun item(n: Int, value: String = "minde $n") = RememberedItem(
        "m$n", "$n.0", "user", "verbatim_user_statement", value, "confirmed", "user_explicit", 1.0, 1.0, null, true, true,
    )

    /** One call that stops at the rig until it is let go. */
    private inner class Stop {
        val at = CountDownLatch(1).also { gates += it }
        val go = CountDownLatch(1).also { gates += it }
        fun here() { at.countDown(); go.await(WAIT, TimeUnit.SECONDS) }
        fun reached() = assertTrue(at.await(WAIT, TimeUnit.SECONDS))
    }

    /** Newest first, and the cursor names the last one of the page before, as on the rig. */
    private inner class Rig(count: Int = 2, val pageSize: Int = 50) : PersonalMemoryApi {
        var kept = (1..count).map { item(it) }
        val asked = mutableListOf<String>()
        @Volatile var stopChange: Stop? = null
        @Volatile var stopPage: Stop? = null
        @Volatile var problem: MemoryProblem? = null
        @Volatile var pageProblem: MemoryProblem? = null
        private var pending: (() -> Unit)? = null
        @Synchronized fun makeItNow() { pending!!(); pending = null }
        @Synchronized fun changes() = asked.filter { it != "page" }

        override fun page(cursor: String): MemoryAnswer<MemoryPage> {
            val answer: MemoryAnswer<MemoryPage> = synchronized(this) {
                asked += "page"
                pageProblem?.let { return@synchronized MemoryAnswer.No(it) }
                val after = if (cursor.isEmpty()) kept else kept.filter { it.id.filter(Char::isDigit).toInt() > cursor.toInt() && 'b' !in it.id }
                val page = after.take(pageSize)
                MemoryAnswer.Ok(MemoryPage(page, if (after.size > page.size) page.last().id.filter(Char::isDigit) else ""))
            }
            stopPage?.also { stopPage = null }?.here()
            return answer
        }
        override fun correct(item: RememberedItem, value: String): MemoryAnswer<RememberedItem> {
            val now = item.copy(id = item.id + "b", version = "9.0", value = value)
            return change(item, "correct ${item.id}", now) { if (item in kept) kept = listOf(now) + (kept - item) }
        }
        override fun forget(item: RememberedItem) = change(item, "forget ${item.id}", Unit) { kept = kept - item }

        private fun <T> change(item: RememberedItem, what: String, answer: T, how: () -> Unit): MemoryAnswer<T> {
            synchronized(this) {
                asked += what
                if (item !in kept) return MemoryAnswer.No(MemoryProblem.CHANGED) // another version, or none
            }
            stopChange?.also { stopChange = null }?.here()
            return synchronized(this) {
                val no = problem
                if (no == null) how() else if (no == MemoryProblem.UNKNOWN) pending = how
                if (no == null) MemoryAnswer.Ok(answer) else MemoryAnswer.No(no)
            }
        }
    }

    /** The same thread, but whatever is asked for waits its turn, as when the main thread is already at something. */
    private val queued = object : CoroutineDispatcher() {
        override fun dispatch(context: CoroutineContext, block: Runnable) = thread.execute(block)
    }

    private fun state(patience: Long = 60_000, io: CoroutineDispatcher = Dispatchers.IO, rig: PersonalMemoryRig = PersonalMemoryRig(), on: CoroutineDispatcher = main) =
        PersonalMemoryState(io, on, patience, rig)

    private fun <T> on(what: () -> T): T = runBlocking(main) { what() }
    private fun PersonalMemoryState.until(what: PersonalMemoryState.() -> Boolean) {
        val end = System.nanoTime() + WAIT * 1_000_000_000
        while (!on { what() }) { check(System.nanoTime() < end) { "it did not happen" }; Thread.sleep(1) }
    }
    private fun PersonalMemoryState.done() = until { !busy }
    private fun PersonalMemoryState.opened(rig: PersonalMemoryApi) = on { enter(rig); go { arrive() } }
    private fun PersonalMemoryState.start(change: String, n: Int = 0) = on {
        if (change == "save") { edit(items[n]); write("Kornblomst"); go { save() } } else { askToForget(items[n]); go { forget() } }
    }
    private fun PersonalMemoryState.values() = on { items.map { it.value } }
    /** Which one there is, without keeping it. */
    private fun PersonalMemoryDesk.look(base: String, token: String) = on { take(base, token).also { back(it) } }
    private fun PersonalMemoryDesk.leave(state: PersonalMemoryState) = on { state.leave(); back(state) }
    private fun PersonalMemoryState.drawn() = saw(outcomes + listOfNotNull(said), visit)
    private fun PersonalMemoryState.said() = on { outcomes.map { it.text } }
    private fun PersonalMemoryState.again() { on { go { reload() } }; done() }
    private fun PersonalMemoryState.allPages() { while (on { next.isNotEmpty() }) { on { go { more() } }; done() } }
    private fun earlier(change: String, problem: MemoryProblem? = null) =
        (if (change == "save") PersonalMemoryText.EARLIER_CORRECT else PersonalMemoryText.EARLIER_FORGET) +
            if (problem != null) PersonalMemoryText.of(problem, true) else if (change == "save") PersonalMemoryText.CORRECTED else PersonalMemoryText.FORGOTTEN

    /** Opened and read, with [change] at the rig. */
    private fun PersonalMemoryState.at(rig: Rig, change: String): Stop {
        opened(rig); done()
        val stop = Stop()
        rig.stopChange = stop
        start(change)
        stop.reached()
        return stop
    }

    // P2.1a: left after the tap, before the call is begun, and the call's thread is there first afterwards.
    @Test
    fun whatHadNotBegunWhenTheScreenWasLeftIsNeverSent() {
        for (change in both) {
            val calls = java.util.concurrent.LinkedBlockingQueue<Runnable>()
            val io = object : CoroutineDispatcher() {
                override fun dispatch(context: CoroutineContext, block: Runnable) { calls += block }
            }
            val rig = Rig()
            val state = state(io = io)
            state.opened(rig); calls.take().run(); state.done()
            state.start(change)
            val call = calls.take()
            on { state.leave(); call.run() } // nothing else gets the main thread in between
            assertEquals(change, emptyList<String>(), rig.changes())
            state.opened(rig); calls.take().run(); state.done()
            assertEquals(change, emptyList<String>(), rig.changes())
            assertEquals(change, 2, state.values().size)
            assertTrue(change, state.said().isEmpty() && on { !state.unsettled && !state.waiting })
        }
    }

    @Test
    fun openedAgainItWaitsAndSaysOnceWhatCameOfTheChange() {
        for (change in both) for (problem in listOf(null, MemoryProblem.UNREACHABLE, MemoryProblem.NO_GRANT)) {
            val all = "$change $problem"
            val rig = Rig().also { it.problem = problem }
            val state = state()
            val stop = state.at(rig, change)
            repeat(3) { // however often it is opened and left
                on { state.leave() }
                state.opened(rig)
                assertTrue(all, on { state.waiting && state.busy && state.items.isEmpty() && !state.loaded })
            }
            assertEquals("$all: nothing waits to be sent", listOf("page") + rig.changes(), rig.asked)
            stop.go.countDown()
            state.done()
            assertEquals(all, 3, rig.asked.size)
            assertEquals(all, rig.kept, on { state.items })
            assertEquals(all, listOf(earlier(change, problem)), state.said())
            assertFalse(all, on { state.waiting || state.unsettled })
            on { state.leave() }; state.opened(rig); state.done()
            assertEquals("$all: not drawn yet", listOf(earlier(change, problem)), state.said())
            on { state.drawn(); state.leave() }; state.opened(rig); state.done()
            assertEquals("$all: told", emptyList<String>(), state.said())
        }
    }

    // Two screens of the app show one state: nothing is told twice, and the one that stays keeps it.
    @Test
    fun twoScreensAreOne() {
        for (change in both) {
            val rig = Rig()
            val state = state()
            val stop = state.at(rig, change)
            state.opened(rig)
            on { state.leave() }
            assertTrue(on { state.items.size == 2 && state.busy && !state.waiting })
            stop.go.countDown()
            state.done()
            assertEquals(if (change == "save") PersonalMemoryText.CORRECTED else PersonalMemoryText.FORGOTTEN, on { state.notice })
            assertEquals(emptyList<String>(), state.said())
            assertEquals(2, rig.asked.size)
        }
    }

    // P2.2a: a call that never comes back, on the screen that made it.
    @Test
    fun theScreenThatAskedStopsWaitingToo() {
        for (change in both) {
            val rig = Rig()
            val state = state(patience = 150)
            val stop = state.at(rig, change)
            state.done()
            assertTrue(on { state.notice!! }.startsWith(PersonalMemoryText.of(MemoryProblem.UNKNOWN, true)))
            assertTrue("it may still be made", on { state.unsettled && state.loaded && state.items.size == 2 })
            // Nothing more is sent until it is known, and that is said.
            for (next in both) {
                state.start(next, 1); state.done()
                assertEquals(PersonalMemoryText.STILL_AT_IT, on { state.error })
            }
            assertEquals(1, rig.changes().size)
            val other = Rig()
            val elsewhere = state()
            elsewhere.opened(other); elsewhere.done(); elsewhere.start(change); elsewhere.done()
            assertEquals("another rig is not held back", 1, other.changes().size)
            stop.go.countDown()
            state.until { outcomes.any { it.text == earlier(change) } }
            assertEquals(listOf(earlier(change)), state.said())
            assertTrue("what is shown was read before it", on { state.unsettled })
            state.again()
            assertEquals(rig.kept, on { state.items })
            assertFalse(on { state.unsettled })
            state.start("forget"); state.done()
            assertEquals("and the rig can be asked again", 2, rig.changes().size)
        }
    }

    @Test
    fun aReadingThatNeverComesBackIsGivenUpAndItsAnswerNotUsed() {
        for (how in listOf("first", "more")) {
            val rig = Rig(3, pageSize = 2)
            val state = state(patience = 150)
            val stop = Stop()
            if (how == "more") { state.opened(rig); state.done() }
            rig.stopPage = stop
            if (how == "more") on { state.go { more() } } else state.opened(rig)
            stop.reached()
            state.done()
            assertEquals(PersonalMemoryText.of(MemoryProblem.UNREACHABLE, false), on { state.error })
            val shown = state.values()
            stop.go.countDown()
            Thread.sleep(50)
            assertEquals("$how: too late", shown, state.values())
            state.again()
            assertEquals(listOf("minde 1", "minde 2"), state.values())
        }
    }

    // A reading holds nobody back, and its answer does not land in the next visit.
    @Test
    fun aReadingThatWasLeftIsNotWaitedFor() {
        val rig = Rig()
        val state = state()
        val stop = Stop()
        rig.stopPage = stop
        state.opened(rig); stop.reached()
        on { state.leave() }
        synchronized(rig) { rig.kept = rig.kept.drop(1) }
        state.opened(rig); state.done()
        stop.go.countDown()
        Thread.sleep(50)
        assertEquals(listOf("minde 2"), state.values())
    }

    // P2.3a: the rig makes the change between two pages, and puts the corrected one on the page already read.
    @Test
    fun aListReadAcrossAChangeIsNotCalledSettled() {
        for (change in both) {
            val rig = Rig(51).also { it.problem = MemoryProblem.UNKNOWN }
            val state = state()
            state.opened(rig); state.done(); state.allPages()
            state.start(change, 50); state.done()
            assertEquals(50, state.values().size)
            assertTrue(on { state.unsettled })
            rig.makeItNow()
            state.allPages()
            assertTrue("the list has neither the old nor the new one", state.values().none { it == "minde 51" || it == "Kornblomst" })
            assertTrue("$change: and does not pass for the whole truth", on { state.unsettled })
            state.again(); state.allPages()
            assertEquals(rig.kept, on { state.items })
            assertFalse("$change: read from its beginning", on { state.unsettled })
        }
    }

    // The same, but the answer comes late instead of never, between the pages.
    @Test
    fun aLateAnswerBetweenThePagesDoesNotMakeTheListNew() {
        for (change in both) {
            val rig = Rig(51)
            val state = state(patience = 150)
            state.opened(rig); state.done(); state.allPages()
            val stop = Stop()
            rig.stopChange = stop
            state.start(change, 50); stop.reached(); state.done()
            stop.go.countDown()
            state.until { outcomes.any { it.text == earlier(change) } }
            state.allPages()
            assertTrue(on { state.unsettled })
            state.again(); state.allPages()
            assertEquals("only the end of it, not that it was unknown once", listOf(earlier(change)), state.said())
            assertEquals(rig.kept, on { state.items })
            assertFalse(on { state.unsettled })
        }
    }

    // The answer comes while the list, read before it, is on its way here.
    @Test
    fun aLateAnswerDuringAReadingDoesNotMakeItNew() {
        for (change in both) for (problem in listOf(null, MemoryProblem.UNREACHABLE)) {
            val rig = Rig().also { it.problem = problem }
            val state = state(patience = 1_500)
            val stop = state.at(rig, change)
            state.done()
            val page = Stop()
            rig.stopPage = page
            on { state.go { reload() } }; page.reached()
            stop.go.countDown()
            state.until { outcomes.any { it.text == earlier(change, problem) } }
            page.go.countDown(); state.done()
            assertEquals(listOf("minde 1", "minde 2"), state.values())
            assertEquals("$change $problem: only a change that was made leaves a doubt", problem == null, on { state.unsettled })
        }
    }

    // UNKNOWN, and the rig makes the change only after the list was read, across openings.
    @Test
    fun anUnclearEndIsSaidUntilTheListShowsIt() {
        for (change in both) {
            val rig = Rig().also { it.problem = MemoryProblem.UNKNOWN }
            val asked = PersonalMemoryRig()
            val state = state(rig = asked)
            val stop = state.at(rig, change)
            on { state.leave() }
            stop.go.countDown(); state.done()
            state.opened(rig); state.done()
            assertEquals(listOf(earlier(change, MemoryProblem.UNKNOWN)), state.said())
            repeat(2) { assertTrue(on { state.unsettled }); state.again() }
            on { state.leave() }; state.opened(rig); state.done()
            assertTrue("$change: and in the next opening", on { state.unsettled })
            rig.makeItNow(); state.again()
            assertEquals(rig.kept, on { state.items })
            assertFalse("$change: the list shows it", on { state.unsettled })
            assertTrue("$change: and nothing is open", on { asked.questions().isEmpty() })
        }
    }

    // The same memory again: only an answer that rules the first change out ends the doubt.
    @Test
    fun aNewTryEndsTheDoubtOnlyWhenItSaysSo() {
        for ((problem, doubt) in listOf(MemoryProblem.UNREACHABLE to true, MemoryProblem.UNKNOWN to true, null to false)) {
            val rig = Rig().also { it.problem = MemoryProblem.UNKNOWN }
            val asked = PersonalMemoryRig()
            val state = state(rig = asked)
            state.opened(rig); state.done(); state.start("forget"); state.done()
            assertTrue(on { state.unsettled })
            rig.problem = problem
            state.start("forget"); state.done()
            assertEquals("$problem", doubt, on { state.unsettled })
            assertEquals("$problem", doubt, on { asked.questions().isNotEmpty() })
        }
    }

    // P2.3b: a second change after the first was given up: both ends are told, each once.
    @Test
    fun noOutcomeReplacesAnother() {
        val rig = Rig(3)
        val state = state(patience = 150)
        val first = state.at(rig, "save")
        on { state.leave() }
        state.done() // it has stopped waiting, and nobody is there
        first.go.countDown()
        state.until { outcomes.any { it.text == earlier("save") } }
        state.opened(rig); state.done()
        val second = Stop()
        rig.stopChange = second
        state.start("forget", 1); second.reached()
        on { state.leave() }
        second.go.countDown(); state.done()
        state.opened(rig); state.done()
        assertEquals(listOf(earlier("save"), earlier("forget")), state.said())
        on { state.drawn() }; state.again()
        assertEquals(emptyList<String>(), state.said())
    }

    // P2.4a: a change that was given up ends with the access gone, while the list is open again.
    @Test
    fun accessThatIsLostLateClearsWhatIsOpen() {
        for (problem in listOf(MemoryProblem.NO_GRANT, MemoryProblem.UNPAIRED, MemoryProblem.OFF, MemoryProblem.DONE_ACCESS_ENDED)) for (reading in listOf(false, true)) {
            val rig = Rig().also { it.problem = problem }
            val state = state(patience = 150)
            val stop = state.at(rig, "forget")
            on { state.leave() }
            state.opened(rig); state.until { !busy && loaded }
            val old = on { state.items[0].also { state.edit(it); state.write("Kornblomst"); state.askToForget(it) } }
            val page = Stop()
            if (reading) { rig.stopPage = page; on { state.go { reload() } }; page.reached() }
            stop.go.countDown()
            state.until { items.isEmpty() }
            page.go.countDown()
            Thread.sleep(30)
            on {
                val all = "$problem $reading"
                assertEquals(all, listOf(earlier("forget", problem)), state.outcomes.map { it.text })
                assertNull(all, state.error)
                state.write("x"); state.edit(old); state.askToForget(old)
                assertTrue(all, state.items.isEmpty() && !state.loaded && !state.busy && state.editing == null && state.draft.isEmpty() && state.forgetting == null)
            }
            state.again() // a reading that the rig allows
            assertEquals(2, state.values().size)
        }
    }

    // P2.4b: after the screen is left, only ids, versions and the app's own words are held.
    @Test
    fun whatIsKeptSaysNothingOfTheMemories() {
        for (change in both) {
            val rig = Rig().also { it.kept = listOf(item(1, "Solsikke"), item(2, "Misser")) }
            val desk = PersonalMemoryDesk { state(rig = it) }
            val state = on { desk.take("http://rig:1/", "hemmelig-token") }
            val stop = state.at(rig, change)
            on { state.leave() }
            assertEquals("at once, also while it is at the rig", emptyList<String>(), state.values())
            stop.go.countDown(); state.done()
            assertEquals(listOf(earlier(change)), state.said())
            val held = on { reach(desk) }
            val text = held.filterIsInstance<String>()
            assertTrue("it does look: $text", earlier(change) in text && "m1" in text)
            for (secret in listOf("Solsikke", "Misser", "Kornblomst", "hemmelig-token")) assertTrue(secret, text.none { secret in it })
            assertTrue(held.none { it is PersonalMemoryApi || it is RememberedItem || it is MemoryAnswer<*> })
            assertTrue("no finished call", held.filterIsInstance<kotlinx.coroutines.Job>().all { job -> job.children.none() })
        }
    }

    /** Everything of ours that can be reached from [from], through collections and what Compose holds. */
    private fun reach(from: Any): Set<Any> {
        val seen = java.util.Collections.newSetFromMap(java.util.IdentityHashMap<Any, Boolean>())
        fun go(at: Any?) {
            if (at == null || !seen.add(at)) return
            when (at) {
                is String -> Unit
                is androidx.compose.runtime.State<*> -> go(at.value)
                is Map<*, *> -> at.forEach { (k, v) -> go(k); go(v) }
                is Iterable<*> -> at.forEach(::go)
                is kotlinx.coroutines.CoroutineScope -> go(at.coroutineContext[kotlinx.coroutines.Job])
                else -> if (at.javaClass.name.startsWith("dk.ternedal") && !at.javaClass.isSynthetic) {
                    generateSequence<Class<*>>(at.javaClass) { it.superclass }.flatMap { it.declaredFields.asSequence() }
                        .filter { !java.lang.reflect.Modifier.isStatic(it.modifiers) && !it.type.isPrimitive && !it.name.startsWith("this$") }
                        .filter { it.declaringClass.name.startsWith("dk.ternedal") && it.declaringClass != PersonalMemoryStateTest::class.java }
                        .forEach { it.isAccessible = true; go(it.get(at)) }
                }
            }
        }
        go(from)
        return seen
    }

    // P2.2b: one change at a rig, whichever pairing or turn of pairings asks for the next one.
    @Test
    fun noPairingSendsAnotherChangeWhileOneIsAtTheRig() {
        for (change in both) for (next in both) {
            val rig = Rig(3)
            val desk = PersonalMemoryDesk { state(patience = 300, rig = it) }
            val x = on { desk.take("http://rig:1/", "x") }
            assertSame(x, desk.look("http://rig:1", "x"))
            val stop = x.at(rig, change)
            desk.leave(x)
            // Paired anew: it reads at once, says that the list may be from before a change, and sends none.
            val y = on { desk.take("http://rig:1", "y") }
            assertNotSame(x, y)
            y.opened(rig); y.done()
            assertTrue(on { y.loaded && y.unsettled && y.items.size == 3 })
            y.start(next, 1); y.done()
            assertEquals(PersonalMemoryText.STILL_AT_IT, on { y.error })
            desk.leave(y)
            // Another rig is asked meanwhile.
            val other = Rig()
            val s = on { desk.take("http://other:1", "x") }
            s.opened(other); s.done(); s.start(next); s.done()
            assertEquals(1, other.changes().size)
            assertFalse(on { s.unsettled })
            desk.leave(s)
            // And back: the same one, which still waits or has stopped waiting, but sends nothing.
            assertSame("$change: the same pairing is the same state", x, on { desk.take("http://rig:1", "x") })
            x.opened(rig); x.done()
            assertTrue(on { x.unsettled })
            x.start(next, 1); x.done()
            assertEquals(PersonalMemoryText.STILL_AT_IT, on { x.error })
            assertEquals("$change $next", 1, rig.changes().size)
            stop.go.countDown()
            x.until { outcomes.any { it.text == earlier(change) } }
            val again = on { desk.take("http://rig:1", "y") }
            again.opened(rig); again.done()
            assertEquals("told to nobody else", emptyList<String>(), again.said())
            assertEquals(rig.kept, on { again.items })
            assertFalse(on { again.unsettled })
            again.start(next, 1); again.done()
            assertEquals("and now it can be asked", 2, rig.changes().size)
        }
    }

    // P2.4a across a change of rig: the late answer reaches the pairing that is open again, and only it.
    @Test
    fun accessThatIsLostLateReachesThePairingThatIsOpenAgain() {
        for (problem in listOf(MemoryProblem.NO_GRANT, MemoryProblem.DONE_ACCESS_ENDED)) for (reading in listOf(false, true)) {
            val rig = Rig().also { it.problem = problem }
            val desk = PersonalMemoryDesk { state(patience = 300, rig = it) }
            val x = on { desk.take("http://rig:1", "x") }
            val stop = x.at(rig, "forget")
            desk.leave(x)
            val s = on { desk.take("http://other:1", "x") }
            s.opened(Rig()); s.done()
            val y = on { desk.take("http://rig:1", "y") } // open in another activity
            y.opened(rig); y.done()
            val back = on { desk.take("http://rig:1", "x") }
            back.opened(rig); back.done()
            on { back.edit(back.items[0]); back.write("Kornblomst"); back.askToForget(back.items[0]) }
            val page = Stop()
            if (reading) { rig.stopPage = page; on { back.go { reload() } }; page.reached() }
            stop.go.countDown()
            back.until { items.isEmpty() && outcomes.any { it.text == earlier("forget", problem) } }
            page.go.countDown(); back.done()
            assertTrue(on { back.items.isEmpty() && back.draft.isEmpty() && back.editing == null && back.forgetting == null && !back.busy })
            assertEquals("the others are not touched", listOf(2, 2), on { listOf(s.items.size, y.items.size) })
        }
    }

    // Two activities, two pairings: a change from the one is a question for the list the other has or is reading.
    @Test
    fun aChangeFromAnotherOpenPairingIsKnownHere() {
        for (change in both) for (reading in listOf(false, true)) for (problem in listOf(null, MemoryProblem.UNREACHABLE)) {
            val rig = Rig().also { it.problem = problem }
            val desk = PersonalMemoryDesk { state(rig = it) }
            val x = on { desk.take("http://rig:1", "x") }
            val y = on { desk.take("http://rig:1", "y") }
            x.opened(rig); x.done()
            val page = Stop()
            if (reading) { rig.stopPage = page; y.opened(rig); page.reached() } else { y.opened(rig); y.done() }
            x.start(change); x.done()
            page.go.countDown(); y.done()
            assertEquals(2, y.values().size)
            assertEquals("$change $reading $problem", problem == null, on { y.unsettled })
            y.again()
            assertEquals(rig.kept, on { y.items })
            assertFalse(on { y.unsettled })
        }
    }

    // P2.1b: a reading that has not begun when the screen is left, or when the access is lost, never does.
    @Test
    fun aReadingThatHadNotBegunIsNotSent() {
        for (how in listOf("first", "reload", "more", "access", "timeout")) {
            val calls = java.util.concurrent.LinkedBlockingQueue<Runnable>()
            val io = object : CoroutineDispatcher() {
                override fun dispatch(context: CoroutineContext, block: Runnable) { calls += block }
            }
            val rig = Rig(3, pageSize = 2)
            val state = state(patience = if (how == "access") 400 else if (how == "timeout") 50 else 60_000, io = io)
            state.opened(rig)
            if (how == "timeout") {
                state.done()
                calls.take().run()
                assertEquals(how, emptyList<String>(), rig.asked)
                assertEquals(PersonalMemoryText.of(MemoryProblem.UNREACHABLE, false), on { state.trouble })
                continue
            }
            if (how != "first") { calls.take().run(); state.done() }
            if (how == "access") {
                rig.problem = MemoryProblem.NO_GRANT
                val stop = Stop()
                rig.stopChange = stop
                state.start("forget")
                val call = calls.take()
                val worker = kotlin.concurrent.thread { call.run() }
                stop.reached()
                val again = calls.take() // it has stopped waiting, and wants to read
                stop.go.countDown(); worker.join()
                state.until { items.isEmpty() }
                val asked = rig.asked.size
                again.run()
                assertEquals(how, asked, rig.asked.size)
            } else {
                if (how == "reload") on { state.go { reload() } }
                if (how == "more") on { state.go { more() } }
                val asked = rig.asked.size
                val call = calls.take()
                on { state.leave(); call.run() }
                assertEquals(how, asked, rig.asked.size)
            }
            assertFalse(how, on { state.busy })
        }
    }

    // P2.3c: whatever a change ended with, and however it was to be said, it is said until it has been drawn.
    @Test
    fun whatWasNeverDrawnIsSaidNextTime() {
        val ends = listOf(null, MemoryProblem.UNREACHABLE, MemoryProblem.UNKNOWN, MemoryProblem.NO_GRANT, MemoryProblem.UNPAIRED, MemoryProblem.OFF, MemoryProblem.DONE_ACCESS_ENDED)
        for (change in both) for (problem in ends) for (late in listOf(false, true)) for (drawn in listOf(false, true)) {
            val all = "$change $problem late=$late drawn=$drawn"
            val rig = Rig(3).also { it.problem = problem }
            val state = state(patience = if (late) 100 else 60_000)
            val stop = state.at(rig, change)
            if (late) {
                state.done()
                on { state.drawn() } // that it was not known then
            }
            stop.go.countDown()
            if (late) state.until { outcomes.any { it.text == earlier(change, problem) } } else state.done()
            on { if (drawn) state.drawn(); state.leave() }
            state.opened(rig); state.done()
            assertEquals(all, if (drawn) emptyList() else listOf(earlier(change, problem)), state.said())
            on { state.drawn(); state.leave() }; state.opened(rig); state.done()
            assertEquals("$all: once", emptyList<String>(), state.said())
        }
    }

    // P2.3d: what was drawn is told as it was drawn, not as it has become since.
    @Test
    fun onlyWhatWasDrawnCountsAsSeen() {
        val rig = Rig(3)
        val state = state(patience = 100)
        val stop = state.at(rig, "save")
        on { state.leave() }; state.done()
        state.opened(rig); state.done()
        val (before, visit) = on { state.outcomes to state.visit } // composed: UNKNOWN
        assertEquals(listOf(earlier("save", MemoryProblem.UNKNOWN)), before.map { it.text })
        stop.go.countDown()
        state.until { outcomes.any { it.text == earlier("save") } }
        on { state.saw(before, visit); state.leave() }
        state.opened(rig); state.done()
        assertEquals("its real end was never drawn", listOf(earlier("save")), state.said())
        on { state.saw(state.outcomes, visit); state.leave() } // from the visit before
        state.opened(rig); state.done()
        assertEquals("nor in this visit", listOf(earlier("save")), state.said())
        on { state.drawn(); state.saw(before, state.visit); state.leave() } // a second screen, a little behind
        state.opened(rig); state.done()
        assertEquals(emptyList<String>(), state.said())
    }

    @Test
    fun theDeskForgetsAPairingWithNothingLeftToSay() {
        val rig = Rig()
        val desk = PersonalMemoryDesk { state(rig = it) }
        val x = on { desk.take("http://rig:1", "x") }
        x.opened(rig); x.done(); assertFalse(on { x.idle })
        desk.leave(x)
        assertFalse(on { reach(desk) }.any { it === x || it is PersonalMemoryRig })
        assertNotSame(x, desk.look("http://rig:1", "x"))
    }

    // A turn by another rig, with a call still out or an end not yet drawn, does not make a second state.
    @Test
    fun theDeskKeepsAPairingThatIsNotDone() {
        val rig = Rig()
        val desk = PersonalMemoryDesk { state(patience = 100, rig = it) }
        val x = on { desk.take("http://rig:1", "x") }
        val stop = x.at(rig, "forget")
        x.done()
        on { x.drawn() }
        desk.leave(x)
        desk.look("http://other:1", "x")
        assertEquals("nothing to say yet", emptyList<String>(), x.said())
        assertSame("its call is out", x, desk.look("http://rig:1", "x"))
        stop.go.countDown()
        x.until { outcomes.any { it.text == earlier("forget") } }
        desk.look("http://other:1", "x")
        assertSame("it has something to say", x, desk.look("http://rig:1", "x"))
    }

    // P2.2c: several are given their state before any of them has entered, with another rig in between.
    @Test
    fun whoeverIsGivenAStateBeforeEnteringSharesIt() {
        for (firstIn in listOf(0, 1)) for (change in both) {
            val rig = Rig(3).also { it.problem = MemoryProblem.NO_GRANT }
            val desk = PersonalMemoryDesk { state(patience = 100, rig = it) }
            val (a, s, b, y) = on { listOf(desk.take("http://rig:1", "x"), desk.take("http://other:1", "x"), desk.take("http://rig:1", "x"), desk.take("http://rig:1", "y")) }
            assertSame(a, b)
            val order = if (firstIn == 0) listOf(a, b, y) else listOf(y, b, a)
            order.forEach { it.opened(rig) }; a.done(); y.done()
            assertEquals("read once for each pairing", 2, rig.asked.size)
            // From the one that was given its state last to the ones before, and one change at the rig.
            val stop = Stop()
            rig.stopChange = stop
            y.start(change); stop.reached(); y.done()
            assertTrue(on { a.unsettled })
            a.start(change, 1); a.done()
            assertEquals(PersonalMemoryText.STILL_AT_IT, on { a.trouble })
            assertEquals(1, rig.changes().size)
            stop.go.countDown()
            y.until { items.isEmpty() }
            assertEquals("x still has its access", 3, a.values().size)
            // And x's own late end reaches x, however it was looked up.
            val last = Stop()
            rig.stopChange = last
            a.start(change, 1); last.reached(); a.done()
            last.go.countDown()
            desk.look("http://rig:1", "x").until { items.isEmpty() }
            on { listOf(a, b, y).forEach { it.drawn(); it.leave() }; listOf(a, b, y, s).forEach(desk::back) }
            assertTrue("nothing is kept when all are done", on { reach(desk) }.none { it is PersonalMemoryRig || it is PersonalMemoryState })
        }
    }

    // A composition that was given its state and never came to the screen gives it back.
    @Test
    fun aLoanEndsAlsoWhenItWasNeverShown() {
        val desk = PersonalMemoryDesk { state(rig = it) }
        for (shown in listOf(true, false)) {
            val loan = on { desk.Loan("http://rig:1", "x") }
            assertSame(loan.state, desk.look("http://rig:1", "x"))
            on { if (shown) { loan.onRemembered(); loan.onForgotten() } else loan.onAbandoned() }
            assertTrue(on { reach(desk) }.none { it is PersonalMemoryState })
        }
    }

    // P2.3a.1: a list from before a memory was there says nothing about a change of it.
    @Test
    fun aListFromBeforeTheMemoryDoesNotAnswerForIt() {
        for (change in both) for (paged in listOf(false, true)) {
            val rig = Rig(2, pageSize = if (paged) 1 else 50)
            val desk = PersonalMemoryDesk { state(rig = it) }
            val (x, y) = on { desk.take("http://rig:1", "x") to desk.take("http://rig:1", "y") }
            val page = Stop()
            if (paged) { y.opened(rig); y.done(); rig.stopPage = page; on { y.go { more() } } }
            else { rig.stopPage = page; y.opened(rig) }
            page.reached()
            synchronized(rig) { rig.kept = listOf(item(0, "Husket imens")) + rig.kept; rig.problem = MemoryProblem.UNKNOWN }
            x.opened(rig); x.done()
            x.start(change); x.done()
            page.go.countDown(); y.done()
            assertEquals("$change $paged", listOf("minde 1", "minde 2"), y.values())
            assertTrue("$change $paged: it is from before the change", on { y.unsettled })
            val z = on { desk.take("http://rig:1", "z") }
            z.opened(rig); z.done(); z.allPages()
            assertTrue("$change $paged: and the question is still open", on { z.unsettled })
            rig.makeItNow()
            z.again(); z.allPages(); z.again(); z.allPages()
            assertEquals(rig.kept, on { z.items })
            assertFalse("$change $paged: a list begun after it does answer", on { z.unsettled })
        }
    }

    // P2.3a.2: that one version is gone says nothing about a question on a newer one.
    @Test
    fun aRefusedOldVersionDoesNotAnswerForANewerOne() {
        for (change in both) for (old in both) {
            val rig = Rig()
            val desk = PersonalMemoryDesk { state(rig = it) }
            val (x, y) = on { desk.take("http://rig:1", "x") to desk.take("http://rig:1", "y") }
            y.opened(rig); y.done()
            synchronized(rig) { rig.kept = listOf(rig.kept[0].copy(version = "7.0"), rig.kept[1]); rig.problem = MemoryProblem.UNKNOWN }
            x.opened(rig); x.done(); x.start(change); x.done()
            y.start(old); y.done()
            assertEquals(PersonalMemoryText.of(MemoryProblem.CHANGED, true), on { y.said!!.now })
            assertTrue(on { y.unsettled })
            val z = on { desk.take("http://rig:1", "z") }
            z.opened(rig); z.done()
            assertTrue("$change $old: it can still be made", on { z.unsettled })
            rig.makeItNow(); z.again()
            assertFalse(on { z.unsettled })
        }
    }

    // The very version it was unknown about is gone, so that question is over.
    @Test
    fun aRefusalOfTheSameVersionEndsTheQuestion() {
        val rig = Rig().also { it.problem = MemoryProblem.UNKNOWN }
        val shared = PersonalMemoryRig()
        val state = state(rig = shared)
        state.opened(rig); state.done(); state.start("save"); state.done()
        assertEquals(1, on { shared.questions().size })
        synchronized(rig) { rig.kept = rig.kept.map { it.copy(version = "7.0") } }
        val page = Stop()
        on { state.edit(state.items[0]); state.write("Kornblomst"); rig.stopPage = page; state.go { save() } }
        page.reached()
        assertEquals("already before the list is read", 0, on { shared.questions().size })
        page.go.countDown(); state.done()
    }

    // P2.3e: an end that was never drawn is in one place, whatever is done before the next frame.
    @Test
    fun whatIsDoneBeforeTheNextFrameDoesNotHideAnEnd() {
        for (change in both) for (problem in listOf(null, MemoryProblem.UNREACHABLE)) for (next in listOf("more", "reload", "save", "forget", "left during more")) {
            val all = "$change $problem $next"
            val rig = Rig(5, pageSize = 2).also { it.problem = problem }
            val state = state()
            state.opened(rig); state.done(); state.start(change); state.done()
            fun places() = on { state.outcomes.count { it.text == earlier(change, problem) } + if (state.said?.text == earlier(change, problem)) 1 else 0 }
            assertEquals(all, 1, places())
            val stop = Stop()
            if (next in both) { rig.stopChange = stop; rig.problem = MemoryProblem.NOT_CHANGEABLE; state.start(next, on { state.items.lastIndex }) }
            else { rig.stopPage = stop; on { state.go { if (next == "reload") reload() else more() } } }
            stop.reached()
            assertEquals("$all: while it is at the rig", 1, places())
            if (next == "left during more") on { state.leave() }
            stop.go.countDown(); state.done()
            assertEquals("$all: after it", 1, places())
            if (next != "left during more") on { state.leave() }
            state.opened(rig); state.done()
            assertEquals("$all: next time", 1, state.said().count { it == earlier(change, problem) })
            on { state.drawn(); state.leave() }; state.opened(rig); state.done()
            assertEquals("$all: once", emptyList<String>(), state.said())
        }
    }

    // Never sent: the other pairing is not left in doubt about it, but still about what it doubted before.
    @Test
    fun aChangeThatWasGivenUpLeavesNoDoubtElsewhere() {
        for (change in both) for (earlier in listOf(false, true)) {
            val calls = java.util.concurrent.LinkedBlockingQueue<Runnable>()
            val held = object : CoroutineDispatcher() {
                override fun dispatch(context: CoroutineContext, block: Runnable) { calls += block }
            }
            val rig = Rig(3)
            val shared = PersonalMemoryRig()
            val x = state(io = held, rig = shared)
            val y = state(rig = shared)
            on { shared.pairings["x"] = x; shared.pairings["y"] = y }
            y.opened(rig); y.done()
            if (earlier) { rig.problem = MemoryProblem.UNKNOWN; y.start("forget", 2); y.done() }
            x.opened(rig); calls.take().run(); x.done()
            x.start(change)
            val call = calls.take()
            assertTrue(on { y.unsettled })
            val before = rig.changes().size
            on { x.leave(); call.run() }
            assertEquals(before, rig.changes().size)
            assertEquals("$change $earlier", earlier, on { y.unsettled })
        }
    }

    @Test
    fun whatIsSaidIsAboutTheLastThing() {
        val rig = Rig(3).also { it.problem = MemoryProblem.UNKNOWN }
        val state = state(patience = 300)
        state.opened(rig); state.done(); state.start("forget"); state.done()
        assertTrue(on { state.lookedAgain })
        val stop = Stop()
        rig.stopPage = stop
        state.again() // not in time
        assertEquals(PersonalMemoryText.of(MemoryProblem.UNREACHABLE, false), on { state.trouble })
        rig.problem = null
        state.start("forget", 1); state.done()
        assertEquals(PersonalMemoryText.FORGOTTEN, on { state.notice })
        assertNull("the rig has answered since", on { state.trouble })
    }

    // P2.3f: the time runs out, and the call is back before the main thread gets to either.
    @Test
    fun aCallThatIsBackWhenItsTimeRunsOutHasTheLastWord() {
        val ends = listOf(null, MemoryProblem.UNREACHABLE, MemoryProblem.NO_GRANT, MemoryProblem.DONE_ACCESS_ENDED, MemoryProblem.UNKNOWN)
        for (change in both) for (problem in ends) for (reopened in listOf(false, true)) for (turn in listOf(main, queued)) {
            val all = "$change $problem reopened=$reopened queued=${turn === queued}"
            val rig = Rig().also { it.problem = problem }
            val shared = PersonalMemoryRig()
            val returned = CountDownLatch(1)
            val io = object : CoroutineDispatcher() { // says when a call is wholly over
                override fun dispatch(context: CoroutineContext, block: Runnable) {
                    kotlin.concurrent.thread { block.run(); if (rig.changes().isNotEmpty()) returned.countDown() }
                }
            }
            val state = state(patience = 300, io = io, rig = shared, on = turn)
            val stop = state.at(rig, change)
            if (reopened) { on { state.leave() }; state.opened(rig) }
            on {
                Thread.sleep(400) // its time runs out, and nobody is told yet
                stop.go.countDown()
                assertTrue(returned.await(WAIT, TimeUnit.SECONDS))
            }
            state.done()
            val lost = problem == MemoryProblem.NO_GRANT || problem == MemoryProblem.DONE_ACCESS_ENDED
            assertEquals("$all: one end, the real one", listOf(earlier(change, problem)), on { (state.outcomes + listOfNotNull(state.said)).map { it.text } })
            assertEquals(all, problem == MemoryProblem.UNKNOWN, on { shared.questions().isNotEmpty() })
            assertNull(all, on { shared.atIt })
            assertEquals("$all: nothing more is read when the access is known to be gone", if (lost) 1 else 2, rig.asked.count { it == "page" })
            assertEquals(all, if (lost) emptyList() else rig.kept, on { state.items })
            on { state.leave() }; state.opened(rig); state.done()
            assertEquals("$all: also next time", listOf(earlier(change, problem)), state.said())
        }
    }

    // P2.2d: both screens are there before either of them gets to ask for the list.
    @Test
    fun twoScreensThatComeTogetherReadOnce() {
        val rig = Rig()
        val state = state()
        repeat(2) {
            val before = rig.asked.size
            on { state.enter(rig); state.enter(rig); state.go { arrive() }; state.go { arrive() } }
            state.done()
            assertEquals(2, state.values().size)
            assertEquals("once for the visit", before + 1, rig.asked.size)
            on { state.leave() } // the other one stays, and nothing is read for that
            state.opened(rig); state.done()
            assertEquals(before + 1, rig.asked.size)
            on { state.leave(); state.leave() }
        }
        // What was asked for by a screen that has gone.
        on { state.go { arrive() }; state.go { reload() } }
        assertNull(on { state.trouble })
        assertEquals(2, rig.asked.size)
    }

    // A reading that was given up comes back after all, and says that the access is gone.
    @Test
    fun aLateRefusalOfAReadingClearsTheListUnlessItWasReadSince() {
        for (problem in listOf(MemoryProblem.NO_GRANT, MemoryProblem.UNPAIRED, MemoryProblem.OFF, MemoryProblem.UNAVAILABLE)) for (since in listOf("nothing", "read", "left")) {
            val all = "$problem $since"
            val rig = Rig()
            val state = state(patience = 150)
            state.opened(rig); state.done()
            val stop = Stop()
            rig.stopPage = stop
            rig.pageProblem = problem
            on { state.go { reload() } }; stop.reached(); state.done()
            assertTrue(all, on { state.stale && state.items.size == 2 })
            rig.pageProblem = null
            if (since == "read") state.again()
            if (since == "left") { on { state.leave() }; state.opened(rig); state.done() }
            stop.go.countDown()
            if (since == "nothing" && problem != MemoryProblem.UNAVAILABLE) {
                state.until { items.isEmpty() }
                assertEquals(all, PersonalMemoryText.of(problem, false), on { state.trouble })
            } else {
                Thread.sleep(30)
                assertEquals(all, 2, state.values().size)
                assertEquals(all, if (since == "nothing") PersonalMemoryText.of(MemoryProblem.UNREACHABLE, false) else null, on { state.trouble })
            }
        }
    }

    @Test
    fun aReadingThatIsBackWhenItsTimeRunsOutIsUsed() {
        for (problem in listOf(null, MemoryProblem.NO_GRANT)) for (turn in listOf(main, queued)) {
            val rig = Rig().also { it.pageProblem = problem }
            val returned = CountDownLatch(1)
            val io = object : CoroutineDispatcher() {
                override fun dispatch(context: CoroutineContext, block: Runnable) { kotlin.concurrent.thread { block.run(); returned.countDown() } }
            }
            val state = state(patience = 150, io = io, on = turn)
            val stop = Stop()
            rig.stopPage = stop
            state.opened(rig); stop.reached()
            on { Thread.sleep(250); stop.go.countDown(); assertTrue(returned.await(WAIT, TimeUnit.SECONDS)) }
            state.done()
            assertEquals(problem == null, on { state.loaded })
            assertEquals(problem?.let { PersonalMemoryText.of(it, false) }, on { state.trouble })
        }
    }

    // P2.3a.1 with the memory there, but as it was before.
    @Test
    fun aListWithAnOlderVersionDoesNotAnswerForTheNewerOne() {
        for (change in both) {
            val rig = Rig()
            val desk = PersonalMemoryDesk { state(rig = it) }
            val (x, y) = on { desk.take("http://rig:1", "x") to desk.take("http://rig:1", "y") }
            val page = Stop()
            rig.stopPage = page
            y.opened(rig); page.reached()
            synchronized(rig) { rig.kept = listOf(rig.kept[0].copy(version = "7.0"), rig.kept[1]); rig.problem = MemoryProblem.UNKNOWN }
            x.opened(rig); x.done(); x.start(change); x.done()
            page.go.countDown(); y.done()
            assertTrue(on { y.unsettled })
            val z = on { desk.take("http://rig:1", "z") }
            z.opened(rig); z.done()
            assertTrue(on { z.unsettled })
        }
    }

    /** Calls wait here until they are let go, each on a thread of its own. */
    private inner class Calls : CoroutineDispatcher() {
        private val waiting = java.util.concurrent.LinkedBlockingQueue<Runnable>()
        override fun dispatch(context: CoroutineContext, block: Runnable) { waiting += block }
        fun take(): Runnable = waiting.poll(WAIT, TimeUnit.SECONDS)!!
        fun start(call: Runnable = take()) = kotlin.concurrent.thread { call.run() }
    }

    private val refusals = listOf(MemoryProblem.NO_GRANT, MemoryProblem.UNPAIRED, MemoryProblem.OFF)
    private fun assertShut(all: String, state: PersonalMemoryState) = on {
        assertTrue(all, state.items.isEmpty() && state.next.isEmpty() && !state.loaded && state.draft.isEmpty() && state.editing == null && state.forgetting == null)
    }

    /** A list is shown, and a new reading of it was given up while it is at the rig, which will refuse it. */
    private fun PersonalMemoryState.withARefusalOnItsWay(rig: Rig, calls: Calls, refusal: MemoryProblem): Stop {
        opened(rig); calls.start(); done()
        val stop = Stop()
        rig.stopPage = stop
        rig.pageProblem = refusal
        on { go { reload() } }; calls.start(); stop.reached(); done()
        rig.pageProblem = null
        assertTrue(on { stale && items.isNotEmpty() })
        return stop
    }

    // P2.4a.3: the refusal comes when a change has been asked for, but its call has not begun.
    @Test
    fun noChangeIsBegunAfterALateRefusalOfAReading() {
        for (change in both) for (refusal in refusals) {
            val rig = Rig()
            val calls = Calls()
            val shared = PersonalMemoryRig()
            val state = state(patience = 300, io = calls, rig = shared)
            val stop = state.withARefusalOnItsWay(rig, calls, refusal)
            state.start(change)
            val call = calls.take()
            stop.go.countDown()
            state.until { items.isEmpty() }
            call.run()
            state.done()
            assertEquals("$change $refusal", emptyList<String>(), rig.changes())
            assertShut("$change $refusal", state)
            assertEquals(PersonalMemoryText.of(refusal, false), on { state.trouble })
            on { assertNull(shared.atIt); assertTrue(shared.questions().isEmpty()) }
            on { state.go { reload() } }; calls.start(); state.done()
            assertEquals("asked for again, and allowed", rig.kept, on { state.items })
        }
    }

    // P2.4a.3: the refusal comes when the change is at the rig. Its end is told, but nothing of it is shown.
    @Test
    fun aChangeAtTheRigIsOwnedAfterALateRefusalButPutsNothingOnTheScreen() {
        val ends = listOf(null, MemoryProblem.UNKNOWN, MemoryProblem.GONE, MemoryProblem.CHANGED, MemoryProblem.UNREACHABLE, MemoryProblem.NO_GRANT, MemoryProblem.DONE_ACCESS_ENDED)
        for (change in both) for (end in ends) for (then in listOf("nothing", "read", "left", "time runs out")) {
            if (then != "nothing" && end !in listOf(null, MemoryProblem.UNKNOWN, MemoryProblem.NO_GRANT)) continue
            val all = "$change $end $then"
            val rig = Rig(1)
            val calls = Calls()
            val shared = PersonalMemoryRig()
            val state = state(patience = 300, io = calls, rig = shared)
            val stop = state.withARefusalOnItsWay(rig, calls, MemoryProblem.NO_GRANT)
            rig.problem = end
            val atRig = Stop()
            rig.stopChange = atRig
            state.start(change); calls.start(); atRig.reached()
            stop.go.countDown()
            state.until { items.isEmpty() }
            assertShut(all, state)
            assertFalse("$all: the screen can be used", on { state.busy })
            assertTrue("$all: it is still the rig's one change, and that is said", on { shared.atIt != null && state.waiting })
            if (then == "read") {
                on { state.go { reload() } }; calls.start(); state.done()
                assertEquals(all, 1, state.values().size)
                state.start(change); state.done()
                assertEquals(all, PersonalMemoryText.STILL_AT_IT, on { state.trouble })
            }
            if (then == "left") { on { state.leave() }; state.opened(rig); calls.start(); state.done() }
            if (then == "time runs out") {
                val unknown = earlier(change, MemoryProblem.UNKNOWN)
                state.until { outcomes.any { it.text == unknown } } // while the call is still held
                assertEquals(all, listOf(unknown), state.said())
                assertShut(all, state)
                assertFalse(all, on { state.busy || state.waiting })
                assertTrue("$all: still owned", on { shared.atIt != null && shared.questions().size == 1 })
                on { state.drawn() } // seen, but its real end is something else
            }
            val asked = rig.asked.size
            atRig.go.countDown()
            state.until { shared.atIt == null && outcomes.any { it.text == earlier(change, end) } }
            assertNull(all, on { shared.atIt })
            assertFalse(all, on { state.waiting })
            assertEquals("$all: one end", 1, on { state.outcomes.size + listOfNotNull(state.said).size })
            assertEquals("$all: and nothing is read for it", asked, rig.asked.size)
            assertTrue(all, state.values().none { it == "Kornblomst" })
            if (then == "nothing" || then == "time runs out") assertShut(all, state)
            on { state.go { reload() } }; calls.start(); state.done()
            assertEquals("$all: asked for again", rig.kept, on { state.items })
        }
    }

    // P2.4a.4: only a list that the rig has given since outweighs a refusal, not that one was asked for.
    @Test
    fun askingAgainDoesNotOutweighARefusal() {
        for (refusal in refusals) for (again in listOf("never begun", "UNREACHABLE", "UNAVAILABLE", "waits to begin", "at the rig", "given", "given in pages")) {
            val all = "$refusal $again"
            val rig = Rig(3, pageSize = if (again == "given in pages") 2 else 50)
            val calls = Calls()
            val state = state(patience = 300, io = calls)
            val stop = state.withARefusalOnItsWay(rig, calls, refusal)
            on { state.edit(state.items[0]); state.write("Kornblomst"); state.askToForget(state.items[1]) }
            if (again.startsWith("UN")) rig.pageProblem = MemoryProblem.valueOf(again)
            on { state.go { reload() } }
            val call = calls.take()
            val atRig = Stop()
            when (again) {
                "never begun" -> { state.done(); call.run() } // its time ran out first
                "waits to begin" -> Unit
                "at the rig" -> { rig.stopPage = atRig; calls.start(call); atRig.reached() }
                else -> { calls.start(call); state.done() }
            }
            val more = Stop()
            if (again == "given in pages") { rig.stopPage = more; on { state.go { more() } }; calls.start(); more.reached() }
            val given = again.startsWith("given")
            val asked = rig.asked.size
            stop.go.countDown()
            if (given) Thread.sleep(30) else {
                state.until { items.isEmpty() }
                assertShut(all, state)
                assertEquals(all, PersonalMemoryText.of(refusal, false), on { state.trouble })
            }
            when (again) {
                "waits to begin" -> { call.run(); assertEquals("$all: and never does", asked, rig.asked.size); assertFalse(on { state.busy }) }
                "at the rig" -> atRig.go.countDown()
                "given in pages" -> more.go.countDown()
            }
            state.done()
            val fresh = given || again == "at the rig"
            if (!fresh) assertEquals("$all: and it still says why", PersonalMemoryText.of(refusal, false), on { state.trouble })
            assertEquals(all, if (fresh) rig.kept else emptyList(), on { state.items })
            assertEquals(all, fresh, on { state.loaded && state.trouble == null })
        }
    }

    // The next page of a list that has been taken away is not a list.
    @Test
    fun aNextPageIsNotShownWithoutTheOnesBefore() {
        val rig = Rig(5, pageSize = 2)
        val calls = Calls()
        val state = state(patience = 300, io = calls)
        state.opened(rig); calls.start(); state.done()
        val first = Stop()
        rig.stopPage = first; rig.pageProblem = MemoryProblem.NO_GRANT
        on { state.go { more() } }; calls.start(); first.reached(); state.done()
        rig.pageProblem = null
        val second = Stop()
        rig.stopPage = second
        on { state.go { more() } }; calls.start(); second.reached()
        first.go.countDown()
        state.until { items.isEmpty() }
        second.go.countDown()
        state.done(); Thread.sleep(30)
        assertShut("", state)
    }

    // The whole list had shown that it could not be made any more, and then its call ends unclearly.
    @Test
    fun anUnclearEndDoesNotReopenWhatAListHasAnswered() {
        for (change in both) {
            val rig = Rig(3, pageSize = 50).also { it.problem = MemoryProblem.UNKNOWN }
            val shared = PersonalMemoryRig()
            val state = state(patience = 150, rig = shared)
            val stop = state.at(rig, change)
            state.done()
            synchronized(rig) { rig.kept = rig.kept.drop(1) }
            state.again()
            assertFalse(on { state.unsettled })
            stop.go.countDown()
            state.until { outcomes.isNotEmpty() && shared.atIt == null }
            assertTrue(change, on { shared.questions().isEmpty() })
        }
    }

    // P2.2e: the same, but nobody is there when the time runs out. It is told at the next opening.
    @Test
    fun aChangeWhoseTimeRunsOutAfterTheScreenWasShutAndLeftIsToldNextTime() {
        for (change in both) {
            val rig = Rig()
            val calls = Calls()
            val shared = PersonalMemoryRig()
            val state = state(patience = 300, io = calls, rig = shared)
            val refusal = state.withARefusalOnItsWay(rig, calls, MemoryProblem.NO_GRANT)
            val atRig = Stop()
            rig.stopChange = atRig
            state.start(change); calls.start(); atRig.reached()
            refusal.go.countDown()
            state.until { items.isEmpty() }
            on { state.leave(); state.enter(rig) }
            assertTrue(on { state.waiting })
            on { state.leave() }
            state.until { outcomes.isNotEmpty() }
            state.opened(rig); calls.start(); state.done()
            assertFalse(on { state.waiting })
            assertEquals(listOf(earlier(change, MemoryProblem.UNKNOWN)), state.said())
            assertTrue(on { state.unsettled && shared.atIt != null })
            atRig.go.countDown()
            state.until { shared.atIt == null }
            assertEquals(listOf(earlier(change)), state.said())
        }
    }
}
