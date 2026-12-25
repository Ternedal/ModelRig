package dk.ternedal.modelrig.desktop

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
        fun write(text: String) {
            val field = scene.nodes().single { it.config.getOrNull(SemanticsActions.SetText) != null }
            onUiThread { field.config.getOrNull(SemanticsActions.SetText)!!.action!!.invoke(AnnotatedString(text)) }
            draw()
        }
    }

    private fun window(rig: PersonalMemoryApi, onDismiss: () -> Unit = {}, io: CoroutineDispatcher = UiThreadDispatcher, check: Window.() -> Unit) {
        val scene = UiThreadScene(900, 760) { DesktopExperienceTheme(true) { PersonalMemoryDialog(rig, onDismiss, io) } }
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
                state.forgetting = state.items[0]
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
                state.draft = "Kornblomst"
                state.forgetting = state.items[0]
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
