package dk.ternedal.modelrig.ui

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
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.coroutines.CoroutineContext

/** The screen is left while the rig is changing a memory, and opened again. */
class PersonalMemoryChangesTest {
    private fun item(n: Int, value: String) = RememberedItem(
        "m$n", "$n.0", "user", "verbatim_user_statement", value, "confirmed", "user_explicit", 1.0, 1.0, null, true, true,
    )

    /** A rig whose changes stop at [go], and which can lose its answer and make the change [later]. */
    private inner class Rig(var held: Boolean = true) : PersonalMemoryApi {
        var kept = listOf(item(1, "Solsikke"), item(2, "Misser"))
        val asked = mutableListOf<String>()
        val at = CountDownLatch(1)
        val go = CountDownLatch(1)
        var problem: MemoryProblem? = null
        private var pending: (() -> Unit)? = null
        fun later() { pending!!(); pending = null }

        @Synchronized override fun page(cursor: String): MemoryAnswer<MemoryPage> {
            asked += "page"
            return MemoryAnswer.Ok(MemoryPage(kept, ""))
        }
        override fun correct(item: RememberedItem, value: String): MemoryAnswer<RememberedItem> {
            val now = item.copy(id = item.id + "b", version = "9.0", value = value)
            return change("correct ${item.id}", now) { kept = listOf(now) + (kept - item) }
        }
        override fun forget(item: RememberedItem) = change("forget ${item.id}", Unit) { kept = kept - item }

        private fun <T> change(what: String, answer: T, how: () -> Unit): MemoryAnswer<T> {
            synchronized(this) { asked += what }
            at.countDown()
            if (held) go.await(20, TimeUnit.SECONDS)
            return synchronized(this) {
                val no = problem
                if (no == null) how() else if (no == MemoryProblem.UNKNOWN) pending = how
                if (no == null) MemoryAnswer.Ok(answer) else MemoryAnswer.No(no)
            }
        }
    }

    private val changes = PersonalMemoryChanges()
    private val both = listOf("save", "forget")
    private fun screen(rig: Rig, by: String = "a", with: PersonalMemoryChanges = changes, io: CoroutineDispatcher = Dispatchers.IO) =
        PersonalMemoryState(rig, io, with, by)

    private fun PersonalMemoryState.choose(change: String) {
        if (change == "save") { edit(items[0]); write("Kornblomst") } else askToForget(items[0])
    }
    private suspend fun PersonalMemoryState.go(change: String) = if (change == "save") save() else forget()

    /** Opens the screen and leaves it with [change] at the rig. */
    private suspend fun CoroutineScope.leftWith(change: String, rig: Rig, by: String = "a", with: PersonalMemoryChanges = changes): Job {
        val state = screen(rig, by, with)
        state.reload()
        state.choose(change)
        val leaving = launch(Dispatchers.Default) { state.go(change) }
        assertTrue(rig.at.await(20, TimeUnit.SECONDS))
        leaving.cancel()
        return leaving
    }

    private suspend fun CoroutineScope.waits(state: PersonalMemoryState, what: suspend () -> Unit): Job {
        val job = launch(Dispatchers.Default) { what() }
        withTimeout(20_000) { while (!state.waiting) delay(2) }
        return job
    }

    @Test
    fun openedAgainItWaitsAndSaysWhatCameOfTheChange() = runBlocking {
        for (change in both) for (problem in listOf(null, MemoryProblem.UNREACHABLE)) {
            val all = "$change $problem"
            val rig = Rig().also { it.problem = problem }
            leftWith(change, rig)
            val again = screen(rig)
            val opening = waits(again) { again.reload() }
            assertTrue(all, again.busy && !again.loaded && again.items.isEmpty())
            rig.go.countDown()
            opening.join()
            assertEquals(all, listOf("page", if (change == "save") "correct m1" else "forget m1", "page"), rig.asked)
            assertEquals(all, rig.kept, again.items)
            val came = if (problem != null) PersonalMemoryText.of(problem, true) else if (change == "save") PersonalMemoryText.CORRECTED else PersonalMemoryText.FORGOTTEN
            assertEquals(all, PersonalMemoryText.LAST + came, again.notice)
            assertFalse(all, again.unsettled || again.waiting)
            again.reload()
            assertNull("$all: told once", again.notice)
        }
    }

    // The rig is done before the screen that was left has got to hear that it was left.
    @Test
    fun theNextOpeningIsToldAlsoWhenTheRigIsFirst() = runBlocking {
        for (change in both) {
            val turns = java.util.concurrent.LinkedBlockingQueue<Runnable>()
            val main = object : CoroutineDispatcher() {
                override fun dispatch(context: CoroutineContext, block: Runnable) { turns += block }
            }
            val rig = Rig()
            val state = screen(rig)
            state.reload()
            state.choose(change)
            val leaving = launch(main) { state.go(change) }
            turns.take().run()
            assertTrue(rig.at.await(20, TimeUnit.SECONDS))
            leaving.cancel()
            rig.go.countDown()
            val again = screen(rig)
            again.reload()
            val told = again.notice
            while (!leaving.isCompleted) turns.poll(20, TimeUnit.MILLISECONDS)?.run()
            assertEquals(PersonalMemoryText.LAST + if (change == "save") PersonalMemoryText.CORRECTED else PersonalMemoryText.FORGOTTEN, told)
            again.reload()
            assertNull("told once", again.notice)
        }
    }

    // One that hears it itself: nobody else is told.
    @Test
    fun aScreenThatStaysIsToldAndNoOther() = runBlocking {
        for (change in both) {
            val rig = Rig(held = false)
            val state = screen(rig)
            state.reload()
            state.choose(change)
            state.go(change)
            assertEquals(if (change == "save") PersonalMemoryText.CORRECTED else PersonalMemoryText.FORGOTTEN, state.notice)
            val next = screen(rig)
            next.reload()
            assertNull(next.notice)
        }
    }

    // Those who wait are gone when the change is over: neither a reading nor a change of theirs is sent.
    @Test
    fun whatWasLeftWhileItWaitedIsNeverAsked() = runBlocking {
        for (change in both) {
            val rig = Rig()
            val second = screen(rig)
            second.reload()
            second.choose(change)
            leftWith("forget", rig)
            val waiters = List(4) { screen(rig) }.map { state -> waits(state) { state.reload() } } + waits(second) { second.go(change) }
            waiters.forEach { it.cancel() }
            waiters.forEach { it.join() } // now, not when the rig is done
            // Another rig is not held back, and the same rig paired anew waits but is not told.
            val other = Rig()
            val elsewhere = screen(other, "b", PersonalMemoryChanges())
            elsewhere.reload()
            assertTrue(elsewhere.loaded)
            val anew = screen(rig, "b")
            val opening = waits(anew) { anew.reload() }
            rig.go.countDown()
            opening.join()
            assertEquals(listOf("page", "page", "forget m1", "page"), rig.asked)
            assertEquals(listOf("Misser"), anew.items.map { it.value })
            assertNull(anew.notice)
            val old = screen(rig)
            old.reload()
            assertNull("nor is anybody later", old.notice)
        }
    }

    // Nothing has taken the change up yet when the screen is left.
    @Test
    fun aChangeThatHadNotBegunIsNotSent() = runBlocking {
        for (change in both) {
            val waiting = ArrayDeque<Runnable>()
            val slow = object : CoroutineDispatcher() {
                override fun dispatch(context: CoroutineContext, block: Runnable) { waiting += block }
            }
            val rig = Rig(held = false)
            val state = screen(rig, io = slow)
            val opening = launch(Dispatchers.Unconfined) { state.reload() }
            waiting.removeFirst().run()
            opening.join()
            state.choose(change)
            val leaving = launch(Dispatchers.Unconfined) { state.go(change) }
            assertEquals(1, waiting.size)
            leaving.cancel()
            leaving.join()
            val again = screen(rig)
            again.reload() // does not wait for it
            while (waiting.isNotEmpty()) waiting.removeFirst().run()
            assertEquals(listOf("page", "page"), rig.asked)
            assertNull(again.notice)
            assertTrue(again.loaded && !again.unsettled)
        }
    }

    // Left at the very moment it begins: either it is not sent, or the next opening waits for it.
    @Test
    fun leavingAndBeginningAgree() = runBlocking {
        var known = 0
        val sent = java.util.concurrent.atomic.AtomicInteger()
        repeat(3_000) {
            val leaving = launch(Dispatchers.Default) {
                changes.make(item(1, "Solsikke"), "a", Dispatchers.IO, {}) { sent.incrementAndGet(); MemoryAnswer.Ok(Unit) }
            }
            repeat(it % 40) { Thread.onSpinWait() }
            leaving.cancel()
            leaving.join()
            assertTrue(changes.free())
            known = sent.get()
            Thread.yield()
            assertEquals("nothing was sent after that", known, sent.get())
        }
        assertTrue("both happened: $known", known in 1 until 3_000)
    }

    // The rig's answer is lost, and it makes the change only after the list was read again.
    @Test
    fun anUnclearEndIsSaidUntilTheListShowsIt() = runBlocking {
        for (change in both) for (by in listOf("a", "b")) {
            val rig = Rig().also { it.problem = MemoryProblem.UNKNOWN }
            leftWith(change, rig)
            rig.go.countDown()
            val again = screen(rig, by)
            again.reload()
            assertEquals(listOf("Solsikke", "Misser"), again.items.map { it.value })
            assertTrue("$change: not shown as the end of it", again.unsettled)
            assertEquals(if (by == "a") PersonalMemoryText.LAST + PersonalMemoryText.of(MemoryProblem.UNKNOWN, true) else null, again.notice)
            again.reload()
            assertTrue("$change: also when it is read once more", again.unsettled)
            val third = screen(rig, by)
            third.reload()
            assertTrue("$change: and in the next opening", third.unsettled)
            synchronized(rig) { rig.later() }
            third.reload()
            assertEquals(rig.kept, third.items)
            assertFalse("$change: the list shows it", third.unsettled)
        }
    }

    // The same memory again: only an answer that rules the first change out ends the doubt.
    @Test
    fun aNewTryEndsTheDoubtOnlyWhenItSaysSo() = runBlocking {
        for ((problem, doubt) in listOf(MemoryProblem.UNREACHABLE to true, MemoryProblem.UNKNOWN to true, null to false)) {
            val rig = Rig(held = false).also { it.problem = MemoryProblem.UNKNOWN }
            val state = screen(rig)
            state.reload()
            state.choose("forget")
            state.forget()
            assertTrue(state.unsettled)
            rig.problem = problem
            state.choose("forget")
            state.forget()
            assertEquals("$problem", doubt, state.unsettled)
            assertEquals("$problem", doubt, changes.unsettled)
            if (doubt) { synchronized(rig) { rig.later() }; state.reload() }
        }
    }

    // Whatever holds a change up, waiting for it ends.
    @Test
    fun waitingHasAnEnd() = runBlocking {
        for (change in both) {
            val short = PersonalMemoryChanges(patience = 100)
            val rig = Rig()
            val second = screen(rig, with = short)
            second.reload()
            second.choose("forget")
            leftWith(change, rig, with = short)
            val again = screen(rig, with = short)
            again.reload()
            assertEquals(listOf("Solsikke", "Misser"), again.items.map { it.value })
            assertTrue(again.loaded && again.unsettled && !again.waiting)
            second.forget()
            assertEquals(PersonalMemoryText.of(MemoryProblem.UNAVAILABLE, true), second.error)
            assertEquals("one change only", 1, rig.asked.count { it != "page" })
            rig.go.countDown()
            withTimeout(20_000) { while (synchronized(rig) { rig.kept.any { it.value == "Solsikke" } } || !short.free()) delay(2) }
            assertTrue("what is shown was read before it", again.unsettled)
            again.reload()
            assertEquals(rig.kept, again.items)
            assertFalse(again.unsettled)
        }
    }
}
