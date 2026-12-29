package dk.ternedal.modelrig.desktop

import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.text.AnnotatedString
import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import dk.ternedal.modelrig.desktop.net.MemoryAnswer
import dk.ternedal.modelrig.desktop.net.MemoryPage
import dk.ternedal.modelrig.desktop.net.MemoryProblem
import dk.ternedal.modelrig.desktop.net.PersonalMemoryApi
import dk.ternedal.modelrig.desktop.net.RememberedItem
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.runBlocking
import kotlin.coroutines.CoroutineContext
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** U2-M1c-4: the rendered window, against a rig that keeps its memories in a list. */
class PersonalMemoryDialogTest {
    private fun item(n: Int, value: String) = RememberedItem(
        "m$n", "$n.0", "user", "verbatim_user_statement", value, "confirmed", "user_explicit", 1.0, 1.0, null, true, true,
    )

    private class Rig(var kept: List<RememberedItem>, val pageSize: Int = 50) : PersonalMemoryApi {
        val asked = mutableListOf<String>()
        var pageProblem: MemoryProblem? = null
        var changeProblem: MemoryProblem? = null
        override fun page(cursor: String): MemoryAnswer<MemoryPage> {
            asked += "page $cursor"
            pageProblem?.let { return MemoryAnswer.No(it) }
            val from = cursor.ifEmpty { "0" }.toInt()
            val to = minOf(from + pageSize, kept.size)
            return MemoryAnswer.Ok(MemoryPage(kept.subList(from, to), if (to < kept.size) "$to" else ""))
        }
        override fun correct(item: RememberedItem, value: String): MemoryAnswer<RememberedItem> {
            asked += "correct ${item.id} ${item.version} $value"
            changeProblem?.let { return MemoryAnswer.No(it) }
            val now = item.copy(id = item.id + "b", version = "9.0", value = value)
            kept = listOf(now) + (kept - item)
            return MemoryAnswer.Ok(now)
        }
        override fun forget(item: RememberedItem): MemoryAnswer<Unit> {
            asked += "forget ${item.id} ${item.version}"
            changeProblem?.let { return MemoryAnswer.No(it) }
            kept = kept - item
            return MemoryAnswer.Ok(Unit)
        }
    }

    /** What the rig is asked waits here until [run], so the window can be looked at meanwhile. */
    private class Held : CoroutineDispatcher() {
        val waiting = ArrayDeque<Runnable>()
        override fun dispatch(context: CoroutineContext, block: Runnable) { waiting += block }
        fun run() = onUiThread { waiting.removeFirst().run() }
    }

    private class Window(val scene: UiThreadScene) {
        fun draw() = repeat(6) { scene.render().close(); onUiThread { } }
        fun texts() = scene.nodes().flatMap { n -> n.config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text } }
        fun shows(text: String) = texts().any { it == text }
        private fun buttons(label: String) = scene.nodes().filter {
            it.config.getOrNull(SemanticsActions.OnClick) != null && it.tree().any { n -> n.config.getOrNull(SemanticsProperties.Text)?.any { t -> t.text == label } == true }
        }
        fun count(label: String) = buttons(label).size
        fun enabled(label: String, n: Int = 0) = buttons(label)[n].config.getOrNull(SemanticsProperties.Disabled) == null
        fun click(label: String, n: Int = 0) {
            val button = buttons(label)[n]
            assertTrue(button.config.getOrNull(SemanticsProperties.Disabled) == null, "$label is off")
            onUiThread { button.config.getOrNull(SemanticsActions.OnClick)!!.action!!.invoke() }
            draw()
        }
        /** The button's own action as it is now, to be used later, whatever the button looks like then. */
        fun action(label: String, n: Int = 0): () -> Unit = buttons(label)[n].config.getOrNull(SemanticsActions.OnClick)!!.action!!.let { { it() } }
        fun typing(): (String) -> Unit =
            scene.nodes().single { it.config.getOrNull(SemanticsActions.SetText) != null }.config.getOrNull(SemanticsActions.SetText)!!.action!!.let { { text -> it(AnnotatedString(text)) } }
        fun write(text: String) {
            val field = scene.nodes().single { it.config.getOrNull(SemanticsActions.SetText) != null }
            onUiThread { field.config.getOrNull(SemanticsActions.SetText)!!.action!!.invoke(AnnotatedString(text)) }
            draw()
        }
    }

    private fun window(
        rig: PersonalMemoryApi, onDismiss: () -> Unit = {}, io: CoroutineDispatcher = UiThreadDispatcher,
        current: () -> Boolean = { true }, check: Window.() -> Unit,
    ) {
        val scene = UiThreadScene(900, 760) { DesktopExperienceTheme(true) { PersonalMemoryDialog(rig, onDismiss, current, io) } }
        try { Window(scene).apply { draw(); check() } } finally { scene.close() }
    }

    @Test
    fun forgettingAsksFirst() {
        val rig = Rig(listOf(item(1, "Solsikke")))
        window(rig) {
            assertTrue(shows("Solsikke") && shows(PersonalMemoryText.INTRO))
            click(PersonalMemoryText.FORGET)
            assertTrue(shows(PersonalMemoryText.FORGET_TITLE))
            click(PersonalMemoryText.KEEP)
            assertFalse(shows(PersonalMemoryText.FORGET_TITLE))
            assertEquals(listOf("page "), rig.asked, "nothing but the list was asked for")
            click(PersonalMemoryText.FORGET)
            click(PersonalMemoryText.FORGET, 1)
            assertEquals(listOf("page ", "forget m1 1.0", "page "), rig.asked, "the rig is asked before the list is called empty")
            assertTrue(!shows("Solsikke") && shows(PersonalMemoryText.FORGOTTEN) && shows(PersonalMemoryText.EMPTY))
        }
    }

    @Test
    fun correctingSendsTheVersionSeenAndShowsTheRigsAnswer() {
        val rig = Rig(listOf(item(1, "Solsikke"), item(2, "Misser")))
        window(rig) {
            click(PersonalMemoryText.CORRECT)
            assertTrue(shows(PersonalMemoryText.CORRECT_NOTE))
            for (bad in listOf("Solsikke", "  ", " Solsikke ", "x".repeat(4001))) {
                write(bad)
                assertFalse(enabled(PersonalMemoryText.SAVE), bad.take(20))
            }
            write(" Kornblomst ")
            click(PersonalMemoryText.SAVE)
            assertEquals(listOf("page ", "correct m1 1.0 Kornblomst"), rig.asked)
            assertTrue(shows("Kornblomst") && shows("Misser") && !shows("Solsikke") && shows(PersonalMemoryText.CORRECTED))
        }
    }

    // Nothing was changed: what was written is kept, to try again.
    @Test
    fun aRigThatCannotNowKeepsTheDraft() {
        val rig = Rig(listOf(item(1, "Solsikke")))
        window(rig) {
            click(PersonalMemoryText.CORRECT)
            write("Kornblomst")
            rig.changeProblem = MemoryProblem.UNREACHABLE
            click(PersonalMemoryText.SAVE)
            assertTrue(shows(PersonalMemoryText.of(MemoryProblem.UNREACHABLE, true)))
            rig.changeProblem = null
            click(PersonalMemoryText.SAVE)
            assertTrue(shows(PersonalMemoryText.CORRECTED) && shows("Kornblomst"))
        }
    }

    @Test
    fun theWarningStaysWhileTheRigIsAsked() {
        val rig = Rig(listOf(item(1, "Solsikke"), item(2, "Misser")))
        val held = Held()
        window(rig, io = held) {
            fun answer() { held.run(); draw() }
            assertTrue(shows(PersonalMemoryText.LOADING) && !shows(PersonalMemoryText.EMPTY), "nothing is known yet")
            answer()
            assertFalse(shows(PersonalMemoryText.LOADING))
            rig.pageProblem = MemoryProblem.UNREACHABLE
            click(PersonalMemoryText.RELOAD)
            assertFalse(shows(PersonalMemoryText.STALE), "an ordinary reading: nothing says yet that the list is old")
            answer()
            assertTrue(shows(PersonalMemoryText.STALE) && shows("Solsikke"))
            rig.pageProblem = null
            click(PersonalMemoryText.RELOAD)
            assertTrue(shows(PersonalMemoryText.STALE))
            answer()
            assertFalse(shows(PersonalMemoryText.STALE))
            // An unclear change: old from the moment that is known.
            rig.changeProblem = MemoryProblem.UNKNOWN
            click(PersonalMemoryText.FORGET)
            click(PersonalMemoryText.FORGET, 2)
            answer()
            assertTrue(shows("Solsikke") && shows(PersonalMemoryText.STALE))
            answer()
            assertTrue(!shows(PersonalMemoryText.STALE) && shows(PersonalMemoryText.of(MemoryProblem.UNKNOWN, true) + " " + PersonalMemoryText.READ_AGAIN))
        }
    }

    // The next page of a list that was given up would be shown as if it were the whole one.
    @Test
    fun aListThatCouldNotBeReadAgainHasNoNextPageAndIsNotCalledEmpty() {
        for (how in listOf("reload", "last shown forgotten", "unclear change")) {
            val rig = Rig((1..3).map { item(it, "minde $it") }, pageSize = 1)
            val state = PersonalMemoryState(rig, Dispatchers.Unconfined)
            runBlocking {
                state.reload()
                assertEquals("1", state.next)
                rig.pageProblem = MemoryProblem.UNREACHABLE
                if (how == "unclear change") rig.changeProblem = MemoryProblem.UNKNOWN
                state.askToForget(state.items[0])
                if (how == "reload") state.reload() else state.forget()
                rig.pageProblem = null
                val shown = state.items
                val asked = rig.asked.size
                assertEquals(listOf<Any>("", shown.isNotEmpty(), false), listOf(state.next, state.stale, state.loaded), how)
                state.more()
                assertEquals(asked, rig.asked.size, "$how: nothing was fetched")
                state.reload()
            }
            assertTrue(state.loaded && !state.stale && state.next == "1" && state.items == rig.kept.take(1), how)
        }
    }

    // A pc whose access has ended shows nothing of what it had read.
    @Test
    fun lostAccessClearsTheWindow() {
        val lost = listOf(MemoryProblem.NO_GRANT, MemoryProblem.UNPAIRED, MemoryProblem.OFF, MemoryProblem.DONE_ACCESS_ENDED)
        for (problem in lost) for (during in listOf("reload", "more", "save", "forget")) {
            val rig = Rig(listOf(item(1, "Solsikke"), item(2, "Misser")), pageSize = 1)
            val state = PersonalMemoryState(rig, Dispatchers.Unconfined)
            runBlocking {
                state.reload()
                state.edit(state.items[0])
                state.write("Kornblomst")
                state.askToForget(state.items[0])
                rig.pageProblem = problem
                rig.changeProblem = problem
                when (during) { "reload" -> state.reload(); "more" -> state.more(); "save" -> state.save(); else -> state.forget() }
            }
            val all = "$problem $during"
            assertTrue(state.items.isEmpty() && state.next.isEmpty() && !state.loaded && !state.stale, all)
            assertTrue(state.editing == null && state.draft.isEmpty() && state.forgetting == null, all)
            assertEquals(PersonalMemoryText.of(problem, during == "save" || during == "forget"), state.error, all)
        }
    }

    @Test
    fun pagesAndWhatCannotBeChanged() {
        val rig = Rig(listOf(
            item(1, "gammel").copy(expiresAt = 5.0, canCorrect = false), item(2, "gæt").copy(reviewStatus = "pending", predicate = "favorit_farve"),
            item(3, "låst").copy(canCorrect = false, canForget = false),
        ), pageSize = 2)
        window(rig) {
            assertTrue(shows("Udløbet – bruges ikke") && shows("Kalivs eget forslag – bruges ikke") && shows("favorit farve") && !shows("låst"))
            click(PersonalMemoryText.MORE)
            assertEquals(listOf("page ", "page 2"), rig.asked)
            assertTrue(shows("låst") && shows(PersonalMemoryText.LOCKED))
            assertEquals(listOf(1, 2, 0), listOf(PersonalMemoryText.CORRECT, PersonalMemoryText.FORGET, PersonalMemoryText.MORE).map(::count))
        }
    }

    // Opened again, the window would show the list from before the change as if it were new.
    @Test
    fun theWindowStaysUntilAChangeIsClearedUp() {
        for (unclear in listOf(false, true)) {
            val rig = Rig(listOf(item(1, "Solsikke"), item(2, "Misser")))
            val held = Held()
            var closed = 0
            window(rig, onDismiss = { closed++ }, io = held) {
                fun answer() { held.run(); draw() }
                assertTrue(enabled(PersonalMemoryText.CLOSE), "a reading may be left")
                answer()
                click(PersonalMemoryText.CORRECT)
                write("Kornblomst")
                if (unclear) rig.changeProblem = MemoryProblem.UNKNOWN
                click(PersonalMemoryText.SAVE)
                fun mayNotClose() = assertTrue(!enabled(PersonalMemoryText.CLOSE) && shows(PersonalMemoryText.WAITING), "unclear=$unclear")
                mayNotClose()
                answer()
                if (unclear) { // and while it is being found out what came of it
                    mayNotClose()
                    answer()
                }
                assertFalse(shows(PersonalMemoryText.WAITING))
                click(PersonalMemoryText.CLOSE)
                assertEquals(1, closed)
            }
        }
    }

    /** Asserts that nothing of the memories is left, in what is shown and in what is held. */
    private fun Window.isOver(what: String, maybeChanged: Boolean) {
        assertTrue(shows(PersonalMemoryText.REBOUND), what)
        assertTrue(texts().none { "Solsikke" in it || "Kornblomst" in it || it == PersonalMemoryText.FORGET_TITLE } && !shows(PersonalMemoryText.EMPTY), "$what: ${texts()}")
        assertFalse(enabled(PersonalMemoryText.RELOAD), what)
        assertEquals(maybeChanged, shows(PersonalMemoryText.MAYBE_CHANGED), what)
    }

    // Still waiting for a thread when the pairing changes: the old rig is never asked.
    @Test
    fun whatHasNotBegunIsNotAskedOfTheOldRig() {
        for (queued in listOf("nothing", "reload", "more", "save", "forget")) for (drawn in listOf(true, false)) {
            val rig = Rig(listOf(item(1, "Solsikke"), item(2, "Misser")), pageSize = 1)
            val held = Held()
            val current = mutableStateOf(true)
            window(rig, io = held, current = { current.value }) {
                fun answer() { held.run(); draw() }
                answer()
                when (queued) {
                    "reload" -> click(PersonalMemoryText.RELOAD)
                    "more" -> click(PersonalMemoryText.MORE)
                    "save" -> { click(PersonalMemoryText.CORRECT); write("Kornblomst"); click(PersonalMemoryText.SAVE) }
                    "forget" -> { click(PersonalMemoryText.FORGET); click(PersonalMemoryText.FORGET, 1) }
                }
                onUiThread { current.value = false }
                if (drawn) { draw(); isOver(queued, maybeChanged = false) } // else the thread comes before the next drawing
                if (queued != "nothing") answer() else draw()
                assertEquals(listOf("page "), rig.asked, "$queued, drawn=$drawn")
                isOver(queued, maybeChanged = false)
                assertTrue(held.waiting.isEmpty() && enabled(PersonalMemoryText.CLOSE), queued)
                onUiThread { current.value = true } // the old pairing again: the window is still over
                draw()
                isOver(queued, maybeChanged = false)
            }
        }
    }

    // Already at the rig when the pairing changes: waited for, and its answer is nobody's.
    @Test
    fun whatHasBegunIsWaitedForAndNotShown() {
        for (begun in listOf("reload", "save", "forget", "unclear")) {
            val rig = Rig(listOf(item(1, "Solsikke")))
            val at = java.util.concurrent.CountDownLatch(1)
            val go = java.util.concurrent.CountDownLatch(1)
            val slow = object : PersonalMemoryApi {
                private fun <T> hold(what: () -> T): T { at.countDown(); go.await(20, java.util.concurrent.TimeUnit.SECONDS); return what() }
                override fun page(cursor: String) = if (begun == "reload" && rig.asked.isNotEmpty()) hold { rig.page(cursor) } else rig.page(cursor)
                override fun correct(item: RememberedItem, value: String) = hold { rig.correct(item, value) }
                override fun forget(item: RememberedItem) = hold { rig.forget(item) }
            }
            if (begun == "unclear") rig.changeProblem = MemoryProblem.UNKNOWN
            val threads = java.util.concurrent.Executors.newSingleThreadExecutor()
            val current = mutableStateOf(true)
            var closed = 0
            try {
                window(slow, onDismiss = { closed++ }, io = threads.asCoroutineDispatcher(), current = { current.value }) {
                    fun until(seen: () -> Boolean) {
                        val end = System.nanoTime() + 20_000_000_000
                        while (!seen()) { assertTrue(System.nanoTime() < end, "$begun: ${texts()}"); Thread.sleep(10); draw() }
                    }
                    until { shows("Solsikke") && enabled(PersonalMemoryText.RELOAD) }
                    when (begun) {
                        "reload" -> click(PersonalMemoryText.RELOAD)
                        "save" -> { click(PersonalMemoryText.CORRECT); write("Kornblomst"); click(PersonalMemoryText.SAVE) }
                        else -> { click(PersonalMemoryText.FORGET); click(PersonalMemoryText.FORGET, 1) }
                    }
                    assertTrue(at.await(20, java.util.concurrent.TimeUnit.SECONDS))
                    onUiThread { current.value = false }
                    draw()
                    val change = begun != "reload"
                    isOver(begun, change)
                    assertEquals(!change, enabled(PersonalMemoryText.CLOSE), begun)
                    go.countDown()
                    until { enabled(PersonalMemoryText.CLOSE) }
                    Thread.sleep(50)
                    draw()
                    isOver(begun, change)
                    assertEquals(listOf("page ", when (begun) { "reload" -> "page "; "save" -> "correct m1 1.0 Kornblomst"; else -> "forget m1 1.0" }), rig.asked, "and the old rig is not asked again")
                    click(PersonalMemoryText.CLOSE)
                    assertEquals(1, closed)
                }
            } finally { go.countDown(); threads.shutdownNow() }
        }
    }

    // The old pairing is back before the thread is free: what was given up is not asked after all.
    @Test
    fun whatWasGivenUpStaysGivenUp() {
        val rig = Rig(listOf(item(1, "Solsikke")))
        val held = Held()
        val current = mutableStateOf(true)
        window(rig, io = held, current = { current.value }) {
            held.run(); draw()
            click(PersonalMemoryText.FORGET)
            click(PersonalMemoryText.FORGET, 1)
            onUiThread { current.value = false }
            draw()
            onUiThread { current.value = true }
            held.run(); draw()
            assertEquals(listOf("page "), rig.asked)
            isOver("back again", maybeChanged = false)
        }
    }

    // The pairing changes while the rig answers, and nothing is drawn before the answer is there.
    @Test
    fun anAnswerFromTheOldRigIsNotTakenIn() {
        var bound = true
        val rig = Rig(listOf(item(1, "Solsikke")))
        val state = PersonalMemoryState(object : PersonalMemoryApi by rig {
            override fun page(cursor: String) = rig.page(cursor).also { bound = false }
        }, Dispatchers.Unconfined) { bound }
        runBlocking { state.reload() }
        assertTrue(state.over && state.items.isEmpty() && !state.loaded && state.error == PersonalMemoryText.REBOUND)
    }

    // "Din seneste ændring kan være gennemført" is said when nobody knows, and only then.
    @Test
    fun anEndedWindowSaysWhetherAChangeMayHaveBeenMade() {
        for ((problem, maybe) in listOf(null to false, MemoryProblem.CHANGED to false, MemoryProblem.UNREACHABLE to false, MemoryProblem.UNKNOWN to true)) {
            val rig = Rig(listOf(item(1, "Solsikke"), item(2, "Misser")))
            val held = Held()
            val current = mutableStateOf(true)
            window(rig, io = held, current = { current.value }) {
                held.run(); draw()
                rig.changeProblem = problem
                click(PersonalMemoryText.FORGET)
                click(PersonalMemoryText.FORGET, 2)
                held.run(); draw() // the rig has answered; after some answers the list is about to be read again
                onUiThread { current.value = false }
                draw()
                isOver("$problem", maybe)
                while (held.waiting.isNotEmpty()) { held.run(); draw() }
                isOver("$problem", maybe)
                assertEquals(listOf("page ", "forget m1 1.0"), rig.asked, "$problem")
            }
        }
    }

    // The last one shown is forgotten, and the list is being read again: that it was forgotten is known.
    @Test
    fun aChangeThatIsKnownToBeMadeIsNotCalledUnclear() {
        val rig = Rig(listOf(item(1, "Solsikke")))
        val held = Held()
        val current = mutableStateOf(true)
        window(rig, io = held, current = { current.value }) {
            held.run(); draw()
            click(PersonalMemoryText.FORGET)
            click(PersonalMemoryText.FORGET, 1)
            held.run(); draw()
            assertTrue(held.waiting.isNotEmpty() && !enabled(PersonalMemoryText.CLOSE), "it is being read again, and the window stays")
            onUiThread { current.value = false }
            draw()
            isOver("forgotten", maybeChanged = false)
            held.run(); draw()
            assertTrue(enabled(PersonalMemoryText.CLOSE))
            assertEquals(listOf("page ", "forget m1 1.0"), rig.asked)
        }
    }

    // A click that was on its way while "Luk" was still on.
    @Test
    fun aCloseFromBeforeTheChangeDoesNotCloseTheWindow() {
        for (change in listOf("save", "forget")) {
            val held = Held()
            var closed = 0
            window(Rig(listOf(item(1, "Solsikke"), item(2, "Misser"))), onDismiss = { closed++ }, io = held) {
                held.run(); draw()
                if (change == "save") { click(PersonalMemoryText.CORRECT); write("Kornblomst") } else click(PersonalMemoryText.FORGET)
                val close = action(PersonalMemoryText.CLOSE)
                val go = if (change == "save") action(PersonalMemoryText.SAVE) else action(PersonalMemoryText.FORGET, 2)
                onUiThread { go() }
                onUiThread { } // the change has started, and nothing has been drawn since
                onUiThread { close() }
                draw()
                assertEquals(0, closed, change)
                held.run(); draw()
                onUiThread { close() }
                assertEquals(1, closed, "$change: cleared up, and it closes")
            }
        }
    }

    // The text is the one that was there when "Gem" was pressed.
    @Test
    fun aCorrectionIsWhatWasWrittenWhenItWasSaved() {
        val rig = Rig(listOf(item(1, "Solsikke")))
        val held = Held()
        window(rig, io = held) {
            held.run(); draw()
            click(PersonalMemoryText.CORRECT)
            write("Kornblomst")
            val type = typing()
            click(PersonalMemoryText.SAVE)
            onUiThread { type("Rosenbusk") } // on its way since before
            held.run(); draw()
            assertEquals("correct m1 1.0 Kornblomst", rig.asked.last())
        }
    }

    private object TestProtector : dk.ternedal.modelrig.desktop.data.CredentialProtector {
        override fun protect(plaintext: String): String = dk.ternedal.modelrig.desktop.data.CREDENTIAL_ENVELOPE_PREFIX + plaintext
        override fun unprotect(envelope: String): String = envelope.removePrefix(dk.ternedal.modelrig.desktop.data.CREDENTIAL_ENVELOPE_PREFIX)
    }

    // Every way in, from before the window was over: nothing comes back, and nothing is asked.
    @Test
    fun aWindowThatIsOverAsksNothingAndTakesNothingIn() {
        for (backAgain in listOf(false, true)) {
            var bound = true
            val rig = Rig((1..3).map { item(it, "minde $it") }, pageSize = 1)
            val state = PersonalMemoryState(rig, Dispatchers.Unconfined) { bound }
            fun empty() = assertTrue(
                state.over && state.items.isEmpty() && state.next.isEmpty() && state.editing == null && state.draft.isEmpty() &&
                    state.forgetting == null && state.error == PersonalMemoryText.REBOUND && state.notice == null && !state.loaded,
            )
            runBlocking {
                state.reload()
                val first = state.items[0]
                state.edit(first)
                state.write("Kornblomst")
                bound = false
                if (backAgain) { state.giveUp(); bound = true }
                state.write("Kornblomst")
                empty()
                state.edit(first); empty()
                state.askToForget(first); empty()
                state.reload(); state.more(); state.save(); state.forget(); empty()
            }
            assertEquals(listOf("page "), rig.asked)
        }
    }

    // The same clicks through the window itself.
    @Test
    fun oldClicksBringNothingBack() {
        val current = mutableStateOf(true)
        window(Rig(listOf(item(1, "Solsikke"), item(2, "Misser"))), current = { current.value }) {
            click(PersonalMemoryText.CORRECT)
            val old = listOf(action(PersonalMemoryText.FORGET), action(PersonalMemoryText.CORRECT), action(PersonalMemoryText.RELOAD))
            val type = typing()
            onUiThread { current.value = false }
            onUiThread { old.forEach { it() }; type("Kornblomst") } // before the next drawing
            draw()
            isOver("before it was drawn", maybeChanged = false)
            onUiThread { old.forEach { runCatching { it() } } } // those of the memories are gone, and say so themselves
            draw()
            isOver("after", maybeChanged = false)
        }
    }

    // The whole program: a pairing begun in Indstillinger is finished while the memories are shown.
    @Test
    fun aLatePairingEndsTheOpenWindow() {
        val go = java.util.concurrent.CountDownLatch(1)
        val asked = java.util.Collections.synchronizedList(mutableListOf<String>())
        val server = com.sun.net.httpserver.HttpServer.create(java.net.InetSocketAddress("127.0.0.1", 0), 0).apply {
            executor = java.util.concurrent.Executors.newCachedThreadPool()
            createContext("/") { x ->
                val body = when (x.requestURI.path) {
                    "/api/v1/pair/start" -> """{"code":"123456"}"""
                    "/api/v1/pair/claim" -> { go.await(20, java.util.concurrent.TimeUnit.SECONDS); """{"token":"new"}""" }
                    "/api/v1/memories/list" -> {
                        asked += x.requestHeaders.getFirst("Authorization")
                        """{"memories":[{"id":"m1","version":"5.0","subject":"user","predicate":"p","value":"Solsikke","kind":"note","review_status":"confirmed","source_type":"user_explicit","created_at":5.0,"updated_at":5.0,"expires_at":null,"can_correct":true,"can_forget":true}],"next_cursor":""}"""
                    }
                    else -> ""
                }.toByteArray()
                x.sendResponseHeaders(if (body.isEmpty()) 404 else 200, body.size.toLong().takeIf { it > 0 } ?: -1)
                x.responseBody.use { it.write(body) }
            }
            start()
        }
        try {
            DesktopChatDb(":memory:", TestProtector).use { db ->
                db.putSetting("localUrl", "http://127.0.0.1:${server.address.port}")
                db.putSetting("localPath", "/api/v1/chat")
                db.putSetting("deviceToken", "old")
                val scene = UiThreadScene(1240, 820) { DesktopWorkspace(db) { null } }
                try {
                    Window(scene).apply {
                        fun until(what: String, seen: () -> Boolean) {
                            val end = System.nanoTime() + 20_000_000_000
                            while (!seen()) { assertTrue(System.nanoTime() < end, "$what: ${texts()}"); Thread.sleep(20); draw() }
                        }
                        draw()
                        click("Indstillinger")
                        click("Par med rig (udvikler)")
                        click(PersonalMemoryText.TITLE)
                        until("the memories") { shows("Solsikke") }
                        go.countDown()
                        until("the end of the window") { shows(PersonalMemoryText.REBOUND) }
                        assertFalse(shows("Solsikke"))
                        click(PersonalMemoryText.CLOSE)
                        click(PersonalMemoryText.TITLE)
                        until("the memories again") { shows("Solsikke") }
                        assertEquals(listOf("Bearer old", "Bearer new"), asked.toList())
                    }
                } finally { scene.close() }
            }
        } finally {
            go.countDown()
            server.stop(0)
        }
    }

    // The rig's routes work also where chat neither reads nor writes memory: a correction is no promise about chat.
    @Test
    fun theTextsPromiseNothingAboutWhatTheModelUses() {
        val said = listOf(PersonalMemoryText.CORRECT_NOTE, PersonalMemoryText.CORRECTED, PersonalMemoryText.INTRO, PersonalMemoryText.FORGET_BODY)
        assertTrue(said.none { it.contains("bruge", ignoreCase = true) || "fra nu af" in it }, said.toString())
        assertTrue("på riggen" in PersonalMemoryText.CORRECT_NOTE && "gamle tekst" in PersonalMemoryText.CORRECT_NOTE)
    }

    @Test
    fun closingAndTheWayIn() {
        var closed = 0
        window(Rig(listOf(item(1, "Solsikke"))), onDismiss = { closed++ }) {
            click(PersonalMemoryText.CLOSE)
            assertEquals(1, closed)
        }
        DesktopChatDb(":memory:").use { db ->
            db.putSetting("localUrl", "invalid address")
            val scene = UiThreadScene(1240, 820) { DesktopWorkspace(db) { null } }
            try {
                Window(scene).apply {
                    draw()
                    assertFalse(shows(PersonalMemoryText.INTRO))
                    click(PersonalMemoryText.TITLE)
                    assertTrue(shows(PersonalMemoryText.INTRO))
                    assertTrue("bliver i samtalen, og kan læses på dine andre enheder" in PersonalMemoryText.INTRO) // a condition of Anders' choice of 29/12
                    click(PersonalMemoryText.CLOSE)
                    assertFalse(shows(PersonalMemoryText.INTRO))
                }
            } finally { scene.close() }
        }
    }

    @Test
    fun theLengthIsCountedAsTheRigCounts() {
        assertTrue(PersonalMemoryText.canSave("a", " " + "😀".repeat(4000) + " "))
        assertFalse(PersonalMemoryText.canSave("a", "😀".repeat(4001)))
    }
}
