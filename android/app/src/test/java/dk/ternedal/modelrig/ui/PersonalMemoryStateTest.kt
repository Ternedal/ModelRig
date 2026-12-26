package dk.ternedal.modelrig.ui

import dk.ternedal.modelrig.logic.PersonalMemoryText
import dk.ternedal.modelrig.net.MemoryAnswer
import dk.ternedal.modelrig.net.MemoryPage
import dk.ternedal.modelrig.net.MemoryProblem
import dk.ternedal.modelrig.net.PersonalMemoryApi
import dk.ternedal.modelrig.net.RememberedItem
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.asCoroutineDispatcher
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
    private val main = thread.asCoroutineDispatcher()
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
        private var pending: (() -> Unit)? = null
        @Synchronized fun makeItNow() { pending!!(); pending = null }
        @Synchronized fun changes() = asked.filter { it != "page" }

        override fun page(cursor: String): MemoryAnswer<MemoryPage> {
            val answer = synchronized(this) {
                asked += "page"
                val after = if (cursor.isEmpty()) kept else kept.filter { it.id.filter(Char::isDigit).toInt() > cursor.toInt() && 'b' !in it.id }
                val page = after.take(pageSize)
                MemoryAnswer.Ok(MemoryPage(page, if (after.size > page.size) page.last().id.filter(Char::isDigit) else ""))
            }
            stopPage?.also { stopPage = null }?.here()
            return answer
        }
        override fun correct(item: RememberedItem, value: String): MemoryAnswer<RememberedItem> {
            val now = item.copy(id = item.id + "b", version = "9.0", value = value)
            return change("correct ${item.id}", now) { if (item in kept) kept = listOf(now) + (kept - item) }
        }
        override fun forget(item: RememberedItem) = change("forget ${item.id}", Unit) { kept = kept - item }

        private fun <T> change(what: String, answer: T, how: () -> Unit): MemoryAnswer<T> {
            synchronized(this) { asked += what }
            stopChange?.also { stopChange = null }?.here()
            return synchronized(this) {
                val no = problem
                if (no == null) how() else if (no == MemoryProblem.UNKNOWN) pending = how
                if (no == null) MemoryAnswer.Ok(answer) else MemoryAnswer.No(no)
            }
        }
    }

    private fun state(patience: Long = 60_000, io: CoroutineDispatcher = Dispatchers.IO, rig: PersonalMemoryRig = PersonalMemoryRig()) =
        PersonalMemoryState(io, main, patience, rig)

    private fun <T> on(what: () -> T): T = runBlocking(main) { what() }
    private fun PersonalMemoryState.until(what: PersonalMemoryState.() -> Boolean) {
        val end = System.nanoTime() + WAIT * 1_000_000_000
        while (!on { what() }) { check(System.nanoTime() < end) { "it did not happen" }; Thread.sleep(1) }
    }
    private fun PersonalMemoryState.done() = until { !busy }
    private fun PersonalMemoryState.opened(rig: PersonalMemoryApi) = on { enter(rig); go { arrive() } }
    private fun PersonalMemoryDesk.opened(base: String, token: String, rig: PersonalMemoryApi) =
        on { acquire(base, token, rig).also { it.go { arrive() } } }
    private fun PersonalMemoryState.start(change: String, n: Int = 0) = on {
        if (change == "save") { edit(items[n]); write("Kornblomst"); go { save() } } else { askToForget(items[n]); go { forget() } }
    }
    private fun PersonalMemoryState.values() = on { items.map { it.value } }
    private fun PersonalMemoryState.drawn() = saw(messages().mapNotNull { it.outcome }, visit)
    private fun PersonalMemoryState.said() = on { outcomes.map { it.text } }
    private fun PersonalMemoryState.again() { on { go { reload() } }; done() }
    private fun PersonalMemoryState.allPages() { while (on { next.isNotEmpty() }) { on { go { more() } }; done() } }
    private fun earlier(change: String, problem: MemoryProblem? = null) =
        (if (change == "save") PersonalMemoryText.EARLIER_CORRECT else PersonalMemoryText.EARLIER_FORGET) +
            if (problem != null) PersonalMemoryText.of(problem, true) else if (change == "save") PersonalMemoryText.CORRECTED else PersonalMemoryText.FORGOTTEN

    /** Opened and read, with [change] at the rig. */
    private fun PersonalMemoryState.at(rig: Rig, change: String): Stop {
        opened(rig)
        return atOpened(rig, change)
    }

    private fun PersonalMemoryState.atOpened(rig: Rig, change: String): Stop {
        done()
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
            val lost = problem == MemoryProblem.NO_GRANT
            assertEquals(all, if (lost) 2 else 3, rig.asked.size)
            assertEquals(all, if (lost) emptyList() else rig.kept, on { state.items })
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
            val state = desk.opened("http://rig:1/", "hemmelig-token", rig)
            val stop = state.atOpened(rig, change)
            on { state.leave() }
            assertEquals("at once, also while it is at the rig", emptyList<String>(), state.values())
            stop.go.countDown(); state.done()
            assertEquals(listOf(earlier(change)), state.said())
            val held = on { reach(desk) }
            val text = held.filterIsInstance<String>()
            assertTrue("it does look: $text", (if (change == "save") PersonalMemoryText.CORRECTED else PersonalMemoryText.FORGOTTEN) in text && "m1" in text)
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
            val x = desk.opened("http://rig:1/", "x", rig)
            assertSame(x, on { desk.acquire("http://rig:1", "x", rig).also { it.leave() } })
            val stop = x.atOpened(rig, change)
            on { x.leave() }
            // Paired anew: it reads at once, says that the list may be from before a change, and sends none.
            val y = desk.opened("http://rig:1", "y", rig)
            assertNotSame(x, y)
            y.done()
            assertTrue(on { y.loaded && y.unsettled && y.items.size == 3 })
            y.start(next, 1); y.done()
            assertEquals(PersonalMemoryText.STILL_AT_IT, on { y.error })
            on { y.leave() }
            // Another rig is asked meanwhile.
            val other = Rig()
            val s = desk.opened("http://other:1", "x", other)
            s.done(); s.start(next); s.done()
            assertEquals(1, other.changes().size)
            assertFalse(on { s.unsettled })
            on { s.leave() }
            // And back: the same one, which still waits or has stopped waiting, but sends nothing.
            assertSame("$change: the same pairing is the same state", x, desk.opened("http://rig:1", "x", rig))
            x.done()
            assertTrue(on { x.unsettled })
            x.start(next, 1); x.done()
            assertEquals(PersonalMemoryText.STILL_AT_IT, on { x.error })
            assertEquals("$change $next", 1, rig.changes().size)
            stop.go.countDown()
            x.until { outcomes.any { it.text == earlier(change) } }
            val again = desk.opened("http://rig:1", "y", rig)
            again.done()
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
            val x = desk.opened("http://rig:1", "x", rig)
            val stop = x.atOpened(rig, "forget")
            on { x.leave() }
            val s = desk.opened("http://other:1", "x", Rig())
            s.done()
            val y = desk.opened("http://rig:1", "y", rig) // open in another activity
            y.done()
            val back = desk.opened("http://rig:1", "x", rig)
            assertSame(x, back)
            back.done()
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
        for (change in both) for (reading in listOf(false, true)) for (problem in listOf(null, MemoryProblem.UNREACHABLE)) for (reverse in listOf(false, true)) {
            val rig = Rig().also { it.problem = problem }
            val desk = PersonalMemoryDesk { state(rig = it) }
            val a = on { desk.acquire("http://rig:1", "x", rig) }
            val b = on { desk.acquire("http://rig:1", "y", rig) }
            val (x, y) = if (reverse) b to a else a to b
            on { x.go { arrive() } }; x.done()
            val page = Stop()
            if (reading) { rig.stopPage = page; on { y.go { arrive() } }; page.reached() } else { on { y.go { arrive() } }; y.done() }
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
        for (how in listOf("first", "reload", "more", "access")) {
            val calls = java.util.concurrent.LinkedBlockingQueue<Runnable>()
            val io = object : CoroutineDispatcher() {
                override fun dispatch(context: CoroutineContext, block: Runnable) { calls += block }
            }
            val rig = Rig(3, pageSize = 2)
            val state = state(patience = if (how == "access") 400 else 60_000, io = io)
            state.opened(rig)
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
        val x = desk.opened("http://rig:1", "x", rig)
        x.done(); on { x.leave() }
        assertSame(x, on { desk.acquire("http://rig:1", "x", rig).also { it.leave() } })
        on { desk.acquire("http://other:1", "x", null).leave() }
        assertFalse(on { reach(desk) }.any { it === x || it == "http://rig:1" })
    }

    // A turn by another rig, with a call still out or an end not yet drawn, does not make a second state.
    @Test
    fun theDeskKeepsAPairingThatIsNotDone() {
        val rig = Rig()
        val desk = PersonalMemoryDesk { state(patience = 100, rig = it) }
        val x = desk.opened("http://rig:1", "x", rig)
        val stop = x.atOpened(rig, "forget")
        x.done()
        on { x.drawn(); x.leave(); desk.acquire("http://other:1", "x", null).leave() }
        assertEquals("nothing to say yet", emptyList<String>(), x.said())
        assertSame("its call is out", x, on { desk.acquire("http://rig:1", "x", rig).also { it.leave() } })
        stop.go.countDown()
        x.until { outcomes.any { it.text == earlier("forget") } }
        on { desk.acquire("http://other:1", "x", null).leave() }
        assertSame("it has something to say", x, on { desk.acquire("http://rig:1", "x", rig).also { it.leave() } })
    }

    // P2.2c: acquire R/X, S/X, R/X and R/Y before any of them has started reading.
    @Test
    fun acquiringBeforeEitherScreenArrivesCannotSplitTheRig() {
        for (change in both) {
            val desk = PersonalMemoryDesk { state(rig = it) }
            val rig = Rig(3)
            val a = on { desk.acquire("http://rig:1/", "x", rig) }
            val other = on { desk.acquire("http://other:1", "x", Rig()) }
            val b = on { desk.acquire("http://rig:1", "x", rig) }
            val y = on { desk.acquire("http://rig:1", "y", rig) }
            assertSame(a, b)
            on { a.go { arrive() }; b.go { arrive() } }
            a.done()
            assertEquals("one first page, also with two leases", listOf("page"), synchronized(rig) { rig.asked.toList() })
            on { y.go { arrive() } }; y.done()
            val stop = a.atOpened(rig, change)
            on { a.leave() } // the second screen still owns the same pairing
            assertEquals(3, b.values().size)
            assertTrue(on { y.unsettled })
            y.start(change, 1); y.done()
            assertEquals(PersonalMemoryText.STILL_AT_IT, on { y.error })
            assertEquals(1, rig.changes().size)
            on { b.leave(); other.leave() }
            val back = desk.opened("http://rig:1", "x", rig)
            assertSame(a, back)
            rig.problem = MemoryProblem.NO_GRANT
            stop.go.countDown()
            back.until { !busy && outcomes.any { it.text == earlier(change, MemoryProblem.NO_GRANT) } }
            assertTrue("the current visit loses access too", on { back.items.isEmpty() })
            assertEquals("no second mutation", 1, rig.changes().size)
        }
    }

    // P2.3a.1: a completed old list is not evidence about a question arising during its read.
    @Test
    fun anOldWholeListCannotSettleAQuestionItNeverKnew() {
        for (change in both) for (olderVersion in listOf(false, true)) {
            val rig = Rig(1)
            if (olderVersion) rig.kept = rig.kept + item(2).copy(version = "1.0")
            val desk = PersonalMemoryDesk { state(rig = it) }
            val page = Stop()
            rig.stopPage = page
            val y = desk.opened("http://rig:1", "y", rig)
            page.reached()
            val newer = item(2)
            synchronized(rig) { rig.kept = listOf(item(1), newer) }
            val x = desk.opened("http://rig:1", "x", rig); x.done()
            rig.problem = MemoryProblem.UNKNOWN
            x.start(change, 1); x.done()
            assertTrue(on { x.unsettled })
            page.go.countDown(); y.done()
            assertTrue("the old list, $change $olderVersion", on { y.unsettled })
            val z = desk.opened("http://rig:1", "z", rig); z.done()
            assertTrue("the question is still open for a fresh pairing", on { z.unsettled && newer in z.items })
            rig.makeItNow()
            z.again()
            assertFalse("a genuinely fresh whole list can settle it", on { z.unsettled })
            assertFalse(on { newer in z.items })
        }
    }

    @Test
    fun anOldFirstPageCannotSettleANewerQuestionWhenTheLastPageArrives() {
        for (change in both) {
            val rig = Rig(2, pageSize = 1)
            val desk = PersonalMemoryDesk { state(rig = it) }
            val y = desk.opened("http://rig:1", "y", rig); y.done()
            val newer = item(1).copy(version = "8.0")
            synchronized(rig) { rig.kept = listOf(newer, item(2)) }
            val x = desk.opened("http://rig:1", "x", rig); x.done()
            rig.problem = MemoryProblem.UNKNOWN
            x.start(change); x.done()
            y.allPages()
            assertTrue(on { y.unsettled })
            val z = desk.opened("http://rig:1", "z", rig); z.done()
            assertTrue("last page of an old list must not remove the question", on { z.unsettled && newer in z.items })
            rig.makeItNow()
        }
    }

    // P2.3a.2: CHANGED for v1 proves nothing about an UNKNOWN for v2 of the same id.
    @Test
    fun aConflictForAnOlderVersionDoesNotSettleTheNewerVersion() {
        for (change in both) {
            val rig = Rig(2)
            val desk = PersonalMemoryDesk { state(rig = it) }
            val y = desk.opened("http://rig:1", "y", rig); y.done()
            val newer = item(1).copy(version = "8.0")
            synchronized(rig) { rig.kept = listOf(newer, item(2)) }
            val x = desk.opened("http://rig:1", "x", rig); x.done()
            rig.problem = MemoryProblem.UNKNOWN
            x.start(change); x.done()
            rig.problem = MemoryProblem.CHANGED
            y.start(change); y.done()
            assertTrue(on { y.unsettled && newer in y.items })
            val z = desk.opened("http://rig:1", "z", rig); z.done()
            assertTrue(on { z.unsettled && newer in z.items })
            rig.makeItNow()
            z.again()
            assertFalse(on { z.unsettled || newer in z.items })
        }
    }

    // P2.3e: no composition between the change result and the successful More action.
    @Test
    fun moreCannotEraseAnUndrawnResultOrAcknowledgeAnInvisibleOne() {
        for (change in both) {
            val rig = Rig(3, pageSize = 2).also { it.problem = MemoryProblem.UNREACHABLE }
            val state = state()
            state.opened(rig); state.done()
            state.start(change); state.done()
            val result = on { state.said!! }
            on { state.go { more() } }; state.done()
            val lines = on { state.messages() }
            assertEquals(1, lines.count { it.outcome === result })
            assertEquals(PersonalMemoryText.of(MemoryProblem.UNREACHABLE, true), lines.single { it.outcome === result }.text)
            // The status lines have still not been drawn. Leave before their SideEffect.
            on { state.leave() }
            state.opened(rig); state.done()
            assertEquals(listOf(earlier(change, MemoryProblem.UNREACHABLE)), state.said())
            assertEquals(1, on { state.messages().count { it.outcome === result } })
            on { state.drawn(); state.leave() }
            state.opened(rig); state.done()
            assertTrue(on { state.messages().none { it.outcome != null } })
        }
    }

    @Test
    fun aReloadOrAnotherChangeMovesAnUndrawnResultInsteadOfShowingItTwice() {
        for (change in both) for (nextChange in listOf(false, true)) {
            val rig = Rig(3).also { it.problem = MemoryProblem.UNREACHABLE }
            val state = state()
            state.opened(rig); state.done()
            state.start(change); state.done()
            val result = on { state.said!! }
            val stop = Stop()
            if (nextChange) {
                rig.stopChange = stop
                state.start(change, 1)
            } else {
                rig.stopPage = stop
                on { state.go { reload() } }
            }
            stop.reached()
            val lines = on { state.messages() }
            assertEquals(listOf(earlier(change, MemoryProblem.UNREACHABLE)), lines.map { it.text })
            assertSame(result, lines.single().outcome)
            on { state.saw(lines.mapNotNull { it.outcome }, state.visit) }
            stop.go.countDown(); state.done()
            on { state.leave() }
            state.opened(rig); state.done()
            assertFalse(on { state.messages().any { it.outcome === result } })
        }
    }


    // N: winning the claim at leave() removes only the reservation that was never sent.
    @Test
    fun leavingBeforeTheCallRemovesOnlyItsCrossPairingDoubt() {
        for (change in both) {
            val calls = java.util.concurrent.LinkedBlockingQueue<Runnable>()
            val held = object : CoroutineDispatcher() {
                override fun dispatch(context: CoroutineContext, block: Runnable) { calls += block }
            }
            val rig = Rig(3)
            var first = true
            val desk = PersonalMemoryDesk {
                val io = if (first) held else Dispatchers.IO
                first = false
                state(io = io, rig = it)
            }
            val x = desk.opened("http://rig:1", "x", rig)
            calls.poll(WAIT, TimeUnit.SECONDS)!!.run(); x.done()
            val y = desk.opened("http://rig:1", "y", rig); y.done()
            x.start(change)
            val call = calls.poll(WAIT, TimeUnit.SECONDS)!!
            assertTrue(on { y.unsettled })
            on { x.leave(); call.run() }
            assertFalse(on { y.unsettled })
            assertTrue(rig.changes().isEmpty())
            // A previous UNKNOWN must survive the removal of an unrelated reservation.
            rig.problem = MemoryProblem.UNKNOWN
            y.start(change); y.done()
            val again = desk.opened("http://rig:1", "x", rig)
            calls.poll(WAIT, TimeUnit.SECONDS)!!.run(); again.done()
            assertTrue(on { y.unsettled && again.unsettled })
            again.start(change, 1)
            val second = calls.poll(WAIT, TimeUnit.SECONDS)!!
            on { again.leave(); second.run() }
            assertTrue(on { y.unsettled })
            assertEquals(1, rig.changes().size)
        }
    }

}
