package dk.ternedal.modelrig.ui

import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.hasSetTextAction
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextReplacement
import dk.ternedal.modelrig.logic.PersonalMemoryText
import dk.ternedal.modelrig.net.MemoryAnswer
import dk.ternedal.modelrig.net.MemoryPage
import dk.ternedal.modelrig.net.MemoryProblem
import dk.ternedal.modelrig.net.PersonalMemoryApi
import dk.ternedal.modelrig.net.RememberedItem
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import kotlinx.coroutines.Dispatchers
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** U2-M1c-3: the real screen, against a rig that keeps its memories in a list. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w411dp-h914dp")
class PersonalMemoryScreenTest {
    @get:Rule
    val compose = createAndroidComposeRule<ComponentActivity>()

    private fun item(n: Int, value: String) = RememberedItem(
        "m$n", "$n.0", "user", "verbatim_user_statement", value, "confirmed", "user_explicit", 1.0, 1.0, null, true, true,
    )

    private inner class Rig(var kept: List<RememberedItem>, val pageSize: Int = 50) : PersonalMemoryApi {
        val asked = mutableListOf<String>()
        var pageProblem: MemoryProblem? = null
        var changeProblem: MemoryProblem? = null
        var beforeChange: () -> Unit = {}
        override fun page(cursor: String): MemoryAnswer<MemoryPage> {
            asked += "page $cursor"
            pageProblem?.let { return MemoryAnswer.No(it) }
            val from = cursor.ifEmpty { "0" }.toInt()
            val to = minOf(from + pageSize, kept.size)
            return MemoryAnswer.Ok(MemoryPage(kept.subList(from, to), if (to < kept.size) "$to" else ""))
        }
        override fun correct(item: RememberedItem, value: String): MemoryAnswer<RememberedItem> {
            asked += "correct ${item.id} ${item.version} $value"
            beforeChange()
            changeProblem?.let { return MemoryAnswer.No(it) }
            val now = item.copy(id = item.id + "b", version = "9.0", value = value)
            kept = listOf(now) + (kept - item)
            return MemoryAnswer.Ok(now)
        }
        override fun forget(item: RememberedItem): MemoryAnswer<Unit> {
            asked += "forget ${item.id} ${item.version}"
            beforeChange()
            changeProblem?.let { return MemoryAnswer.No(it) }
            kept = kept - item
            return MemoryAnswer.Ok(Unit)
        }
    }

    private fun opened(rig: PersonalMemoryApi) =
        PersonalMemoryState(Dispatchers.Unconfined, Dispatchers.Unconfined).also { it.enter(rig) }

    private fun show(rig: PersonalMemoryApi?) {
        compose.setContent { ModelRigTheme(dark = true) { PersonalMemoryContent(rig, onBack = {}, io = Dispatchers.Main) } }
        compose.waitForIdle()
    }

    private fun text(t: String) = compose.onNodeWithText(t)
    private fun tap(t: String) { text(t).performClick(); compose.waitForIdle() }
    private fun gone(t: String) = compose.onAllNodesWithText(t, substring = true).assertCountEquals(0)

    @Test
    fun forgettingAsksFirst() {
        val rig = Rig(listOf(item(1, "Solsikke")))
        show(rig)
        text("Solsikke").assertIsDisplayed()
        tap(PersonalMemoryText.FORGET)
        text(PersonalMemoryText.FORGET_TITLE).assertIsDisplayed()
        tap(PersonalMemoryText.KEEP)
        gone(PersonalMemoryText.FORGET_TITLE)
        assertEquals("nothing but the list was asked for", listOf("page "), rig.asked)
        tap(PersonalMemoryText.FORGET)
        compose.onAllNodesWithText(PersonalMemoryText.FORGET)[1].performClick()
        compose.waitForIdle()
        assertEquals("and the rig is asked before the list is called empty", listOf("page ", "forget m1 1.0", "page "), rig.asked)
        gone("Solsikke")
        text(PersonalMemoryText.FORGOTTEN).assertIsDisplayed()
        text(PersonalMemoryText.EMPTY).assertIsDisplayed()
    }

    @Test
    fun correctingSendsTheVersionSeenAndShowsTheRigsAnswer() {
        val rig = Rig(listOf(item(1, "Solsikke"), item(2, "Misser")))
        show(rig)
        compose.onAllNodesWithText(PersonalMemoryText.CORRECT)[0].performClick()
        compose.waitForIdle()
        text(PersonalMemoryText.SAVE).assertIsNotEnabled()
        val field = compose.onNode(hasSetTextAction())
        for (bad in listOf("  ", " Solsikke ", "x".repeat(4001))) {
            field.performTextReplacement(bad)
            text(PersonalMemoryText.SAVE).assertIsNotEnabled()
        }
        field.performTextReplacement(" Kornblomst ")
        text(PersonalMemoryText.SAVE).assertIsEnabled()
        tap(PersonalMemoryText.SAVE)
        assertEquals(listOf("page ", "correct m1 1.0 Kornblomst"), rig.asked)
        text("Kornblomst").assertIsDisplayed()
        text("Misser").assertIsDisplayed()
        gone("Solsikke")
        text(PersonalMemoryText.CORRECTED).assertIsDisplayed()
    }

    // Nothing was changed: what was written is kept, to try again.
    @Test
    fun aRigThatCannotNowKeepsTheDraft() {
        val rig = Rig(listOf(item(1, "Solsikke")))
        show(rig)
        tap(PersonalMemoryText.CORRECT)
        compose.onNode(hasSetTextAction()).performTextReplacement("Kornblomst")
        rig.changeProblem = MemoryProblem.UNREACHABLE
        tap(PersonalMemoryText.SAVE)
        text(PersonalMemoryText.of(MemoryProblem.UNREACHABLE, true)).assertIsDisplayed()
        text("Kornblomst").assertIsDisplayed()
        rig.changeProblem = null
        tap(PersonalMemoryText.SAVE)
        text(PersonalMemoryText.CORRECTED).assertIsDisplayed()
        gone(PersonalMemoryText.of(MemoryProblem.UNREACHABLE, true))
    }

    // The list may be wrong: it is read again, and why is still said.
    @Test
    fun anUnclearChangeLooksAgain() {
        for (problem in listOf(MemoryProblem.UNKNOWN, MemoryProblem.CHANGED, MemoryProblem.GONE)) {
            val rig = Rig(listOf(item(1, "Solsikke")))
            val state = opened(rig)
            kotlinx.coroutines.runBlocking {
                state.reload()
                state.edit(state.items[0])
                state.write("Kornblomst")
                rig.changeProblem = problem
                rig.kept = listOf(item(7, "Rosenbusk"))
                state.save()
            }
            assertEquals(listOf("Rosenbusk"), state.items.map { it.value })
            assertEquals(PersonalMemoryText.of(problem, true) + " " + PersonalMemoryText.READ_AGAIN, state.notice)
            assertFalse(state.stale)
            assertNull(state.editing)
        }
        val rig = Rig(listOf(item(1, "Solsikke")))
        show(rig)
        rig.changeProblem = MemoryProblem.UNKNOWN
        tap(PersonalMemoryText.FORGET)
        rig.pageProblem = MemoryProblem.UNREACHABLE
        compose.onAllNodesWithText(PersonalMemoryText.FORGET)[1].performClick()
        compose.waitForIdle()
        // It could not look again: both are said, and the old list is said to be old.
        text("Solsikke").assertIsDisplayed()
        text(PersonalMemoryText.STALE).assertIsDisplayed()
        gone(PersonalMemoryText.READ_AGAIN)
        text(PersonalMemoryText.of(MemoryProblem.UNKNOWN, true)).assertIsDisplayed()
        text(PersonalMemoryText.of(MemoryProblem.UNREACHABLE, false)).assertIsDisplayed()
    }

    // A phone whose access has ended shows nothing of what it had read.
    @Test
    fun lostAccessClearsTheScreen() {
        val lost = listOf(MemoryProblem.NO_GRANT, MemoryProblem.UNPAIRED, MemoryProblem.OFF, MemoryProblem.DONE_ACCESS_ENDED)
        for (problem in lost) for (during in listOf("reload", "more", "save", "forget")) {
            val rig = Rig(listOf(item(1, "Solsikke"), item(2, "Misser")), pageSize = 1)
            val state = opened(rig)
            kotlinx.coroutines.runBlocking {
                state.reload()
                state.edit(state.items[0])
                state.write("Kornblomst")
                state.askToForget(state.items[0])
                rig.pageProblem = problem
                rig.changeProblem = problem
                when (during) { "reload" -> state.reload(); "more" -> state.more(); "save" -> state.save(); else -> state.forget() }
            }
            val all = "$problem $during"
            assertTrue(all, state.items.isEmpty() && state.next.isEmpty() && !state.loaded)
            assertTrue(all, state.editing == null && state.draft.isEmpty() && state.forgetting == null)
            assertEquals(all, PersonalMemoryText.of(problem, during == "save" || during == "forget"), state.error)
        }
    }

    @Test
    fun pagesAreFetchedOneAtATimeAndAnEmptiedPageGoesOn() {
        val rig = Rig((1..5).map { item(it, "minde $it") }, pageSize = 2)
        show(rig)
        text("minde 2").assertIsDisplayed()
        gone("minde 3")
        tap(PersonalMemoryText.MORE)
        text("minde 4").assertExists()
        assertEquals(listOf("page ", "page 2"), rig.asked)
        val alone = Rig((1..2).map { item(it, "minde $it") }, pageSize = 1)
        val state = opened(alone)
        kotlinx.coroutines.runBlocking {
            state.reload()
            state.askToForget(state.items[0])
            state.forget()
        }
        assertEquals("not empty while the rig has more", listOf("minde 2"), state.items.map { it.value })
        assertEquals(PersonalMemoryText.FORGOTTEN, state.notice)
    }

    @Test
    fun saysWhatIsNotUsedAndWhatCannotBeChanged() {
        show(Rig(listOf(
            item(1, "gammel").copy(expiresAt = 5.0, canCorrect = false),
            item(2, "gæt").copy(reviewStatus = "pending", predicate = "favorit_farve"),
            item(3, "låst").copy(canCorrect = false, canForget = false),
        )))
        text("Udløbet – bruges ikke").assertIsDisplayed()
        text("Kalivs eget forslag – bruges ikke").assertIsDisplayed()
        text("favorit farve").assertIsDisplayed()
        text(PersonalMemoryText.LOCKED).assertIsDisplayed()
        compose.onAllNodesWithText(PersonalMemoryText.CORRECT).assertCountEquals(1)
        compose.onAllNodesWithText(PersonalMemoryText.FORGET).assertCountEquals(2)
    }

    @Test
    fun aFailedLoadDoesNotSayThatNothingIsRemembered() {
        val rig = Rig(emptyList())
        rig.pageProblem = MemoryProblem.UNREACHABLE
        show(rig)
        text(PersonalMemoryText.of(MemoryProblem.UNREACHABLE, false)).assertIsDisplayed()
        gone(PersonalMemoryText.EMPTY)
        rig.pageProblem = null
        compose.onNodeWithContentDescription("Mere").performClick()
        compose.waitForIdle()
        text(PersonalMemoryText.EMPTY).assertIsDisplayed()
    }

    @Test
    fun withoutARigNothingIsAsked() {
        show(null)
        text(PersonalMemoryText.NO_RIG).assertIsDisplayed()
        gone(PersonalMemoryText.EMPTY)
    }

    // Taps from before the access was lost.
    @Test
    fun oldTapsBringNothingBack() {
        val rig = Rig(listOf(item(1, "Solsikke")))
        val state = opened(rig)
        kotlinx.coroutines.runBlocking {
            state.reload()
            val old = state.items[0]
            state.edit(old)
            rig.pageProblem = MemoryProblem.NO_GRANT
            state.reload()
            state.write("Kornblomst"); state.edit(old); state.askToForget(old)
            state.save(); state.forget()
        }
        assertTrue(state.items.isEmpty() && state.editing == null && state.draft.isEmpty() && state.forgetting == null)
        assertEquals(listOf("page ", "page "), rig.asked)
    }

    // The rig's routes work also where chat neither reads nor writes memory: a correction is no promise about chat.
    @Test
    fun theTextsPromiseNothingAboutWhatTheModelUses() {
        val said = listOf(PersonalMemoryText.CORRECT_NOTE, PersonalMemoryText.CORRECTED, PersonalMemoryText.INTRO, PersonalMemoryText.FORGET_BODY)
        assertTrue(said.toString(), said.none { it.contains("bruge", ignoreCase = true) || "fra nu af" in it })
        assertTrue("på riggen" in PersonalMemoryText.CORRECT_NOTE && "gamle tekst" in PersonalMemoryText.CORRECT_NOTE)
    }

    @Test
    fun theLengthIsCountedAsTheRigCounts() {
        assertTrue(PersonalMemoryText.canSave("a", " " + "😀".repeat(4000) + " "))
        assertFalse(PersonalMemoryText.canSave("a", "😀".repeat(4001)))
    }

    @Test
    fun whileItLoadsItDoesNotSayThatNothingIsRemembered() {
        val never = object : kotlinx.coroutines.CoroutineDispatcher() {
            override fun dispatch(context: kotlin.coroutines.CoroutineContext, block: Runnable) = Unit
        }
        compose.setContent { ModelRigTheme(dark = true) { PersonalMemoryContent(Rig(emptyList()), onBack = {}, io = never) } }
        compose.waitForIdle()
        text(PersonalMemoryText.INTRO).assertIsDisplayed()
        gone(PersonalMemoryText.EMPTY)
    }

    // The last one shown is forgotten, and then the rig is away: nobody knows whether there are more.
    @Test
    fun anEmptiedListIsNotCalledEmptyBeforeTheRigHasSaidSo() {
        val rig = Rig(listOf(item(1, "Solsikke")))
        show(rig)
        tap(PersonalMemoryText.FORGET)
        rig.pageProblem = MemoryProblem.UNREACHABLE
        compose.onAllNodesWithText(PersonalMemoryText.FORGET)[1].performClick()
        compose.waitForIdle()
        text(PersonalMemoryText.FORGOTTEN).assertIsDisplayed()
        text(PersonalMemoryText.of(MemoryProblem.UNREACHABLE, false)).assertIsDisplayed()
        gone(PersonalMemoryText.EMPTY)
        gone(PersonalMemoryText.STALE)
        rig.pageProblem = null
        compose.onNodeWithContentDescription("Mere").performClick()
        compose.waitForIdle()
        text(PersonalMemoryText.EMPTY).assertIsDisplayed()
    }

    @Test
    fun aListThatCouldNotBeReadAgainIsSaidToBeOldUntilItIs() {
        val rig = Rig(listOf(item(1, "Solsikke"), item(2, "Misser")))
        show(rig)
        gone(PersonalMemoryText.STALE)
        rig.pageProblem = MemoryProblem.UNAVAILABLE
        compose.onNodeWithContentDescription("Mere").performClick()
        compose.waitForIdle()
        text(PersonalMemoryText.STALE).assertIsDisplayed()
        text("Solsikke").assertIsDisplayed()
        // One change that goes well does not make the rest of it new.
        compose.onAllNodesWithText(PersonalMemoryText.FORGET)[0].performClick()
        compose.waitForIdle()
        compose.onAllNodesWithText(PersonalMemoryText.FORGET)[2].performClick()
        compose.waitForIdle()
        gone("Solsikke")
        text(PersonalMemoryText.STALE).assertIsDisplayed()
        rig.pageProblem = null
        compose.onNodeWithContentDescription("Mere").performClick()
        compose.waitForIdle()
        gone(PersonalMemoryText.STALE)
    }

    private val secure = android.view.WindowManager.LayoutParams.FLAG_SECURE

    @Test
    fun theScreenAndItsDialogAreKeptOutOfScreenshotsAndOnlyThey() {
        val open = androidx.compose.runtime.mutableStateOf(false)
        val rig = Rig(listOf(item(1, "Solsikke")))
        compose.setContent { ModelRigTheme(dark = true) { if (open.value) PersonalMemoryContent(rig, onBack = {}, io = Dispatchers.Main) } }
        fun flags() = compose.activity.window.attributes.flags and secure
        compose.waitForIdle()
        assertEquals(0, flags())
        open.value = true
        compose.waitForIdle()
        assertEquals(secure, flags())
        tap(PersonalMemoryText.FORGET)
        assertEquals(secure, org.robolectric.shadows.ShadowDialog.getLatestDialog().window!!.attributes.flags and secure)
        tap(PersonalMemoryText.KEEP)
        open.value = false
        compose.waitForIdle()
        assertEquals("other screens as before", 0, flags())
        compose.runOnUiThread { compose.activity.window.addFlags(secure) }
        open.value = true
        compose.waitForIdle()
        open.value = false
        compose.waitForIdle()
        assertEquals("a protection somebody else set stays", secure, flags())
    }

    @Test
    fun theKeyboardIsAskedNotToLearn() {
        show(Rig(listOf(item(1, "Solsikke"))))
        tap(PersonalMemoryText.CORRECT)
        compose.onNode(hasSetTextAction()).performClick()
        compose.waitForIdle()
        val info = android.view.inputmethod.EditorInfo()
        compose.runOnUiThread { assertTrue(compose.activity.window.decorView.findFocus().onCreateInputConnection(info) != null) }
        val ask = android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
        assertEquals(ask, info.imeOptions and ask)
        text("${PersonalMemoryText.CORRECT_NOTE} ${PersonalMemoryText.KEYBOARD_NOTE}").assertIsDisplayed()
    }

    // The next page of a list that was given up would be shown as if it were the whole one.
    @Test
    fun aListThatCouldNotBeReadAgainHasNoNextPage() {
        for (how in listOf("reload", "last shown forgotten", "unclear change")) {
            val rig = Rig((1..3).map { item(it, "minde $it") }, pageSize = 1)
            val state = opened(rig)
            kotlinx.coroutines.runBlocking {
                state.reload()
                assertEquals("1", state.next)
                rig.pageProblem = MemoryProblem.UNREACHABLE
                if (how == "unclear change") rig.changeProblem = MemoryProblem.UNKNOWN
                state.askToForget(state.items[0])
                if (how == "reload") state.reload() else state.forget()
                rig.pageProblem = null
                val shown = state.items
                val asked = rig.asked.size
                assertEquals(how, "", state.next)
                assertEquals(how, shown.isNotEmpty(), state.stale)
                assertFalse(how, state.loaded)
                state.more()
                assertEquals("$how: nothing was fetched", asked, rig.asked.size)
                assertEquals(how, shown, state.items)
                state.reload()
            }
            assertTrue(how, state.loaded && !state.stale && state.next == "1" && state.items == rig.kept.take(1))
        }
    }

    /** What the rig is asked waits here until [run], so the screen can be looked at meanwhile. */
    private class Held : kotlinx.coroutines.CoroutineDispatcher() {
        val waiting = ArrayDeque<Runnable>()
        override fun dispatch(context: kotlin.coroutines.CoroutineContext, block: Runnable) { waiting += block }
        fun run() = waiting.removeFirst().run()
    }

    @Test
    fun theWarningStaysWhileTheRigIsAsked() {
        val rig = Rig(listOf(item(1, "Solsikke"), item(2, "Misser")))
        val held = Held()
        compose.setContent { ModelRigTheme(dark = true) { PersonalMemoryContent(rig, onBack = {}, io = held) } }
        fun answer() { compose.waitForIdle(); compose.runOnUiThread { held.run() }; compose.waitForIdle() }
        fun reload() { compose.onNodeWithContentDescription("Mere").performClick(); compose.waitForIdle() }
        answer()
        reload()
        gone(PersonalMemoryText.STALE) // an ordinary reading: nothing says yet that the list is old
        rig.pageProblem = MemoryProblem.UNREACHABLE
        answer()
        text(PersonalMemoryText.STALE).assertIsDisplayed()
        reload()
        text(PersonalMemoryText.STALE).assertIsDisplayed()
        rig.pageProblem = null
        answer()
        gone(PersonalMemoryText.STALE)
        // An unclear change: old from the moment that is known.
        rig.changeProblem = MemoryProblem.UNKNOWN
        compose.onAllNodesWithText(PersonalMemoryText.FORGET)[0].performClick()
        compose.waitForIdle()
        compose.onAllNodesWithText(PersonalMemoryText.FORGET)[2].performClick()
        answer()
        text("Solsikke").assertIsDisplayed()
        text(PersonalMemoryText.STALE).assertIsDisplayed()
        text(PersonalMemoryText.of(MemoryProblem.UNKNOWN, true)).assertIsDisplayed() // and why, while it looks again
        answer()
        gone(PersonalMemoryText.STALE)
        text(PersonalMemoryText.of(MemoryProblem.UNKNOWN, true) + " " + PersonalMemoryText.READ_AGAIN).assertIsDisplayed()
    }

    // Said on the screen as it happened, so not once more when it is opened again.
    @Test
    fun whatTheScreenHasSaidIsNotSaidAgain() {
        for (problem in listOf(null, MemoryProblem.UNREACHABLE)) {
            val rig = Rig(listOf(item(1, "Solsikke"), item(2, "Misser")))
            rig.changeProblem = problem
            val state = PersonalMemoryState(Dispatchers.Main)
            compose.runOnUiThread { shown.value = state to rig }
            if (problem == null) compose.setContent { ModelRigTheme(dark = true) { shown.value?.let { (s, r) -> androidx.compose.runtime.key(s) { PersonalMemoryContent(r, onBack = {}, state = s) } } } }
            compose.waitForIdle()
            compose.onAllNodesWithText(PersonalMemoryText.FORGET)[0].performClick()
            compose.waitForIdle()
            compose.onAllNodesWithText(PersonalMemoryText.FORGET)[2].performClick()
            compose.waitForIdle()
            text(if (problem == null) PersonalMemoryText.FORGOTTEN else PersonalMemoryText.of(problem, true)).assertIsDisplayed()
            gone(PersonalMemoryText.EARLIER_FORGET)
            shown.value = null
            compose.waitForIdle()
            shown.value = state to rig
            compose.waitForIdle()
            text("Misser").assertIsDisplayed()
            gone(PersonalMemoryText.EARLIER_FORGET)
        }
    }

    // As the app does it: two screens are given their state in one composition, before either has entered.
    @Test
    fun theScreensHoldTheirStateFromTheFirstComposition() {
        val rig = Rig(listOf(item(1, "Solsikke")))
        val desk = PersonalMemoryDesk { PersonalMemoryState(Dispatchers.Main, rig = it) }
        val open = androidx.compose.runtime.mutableStateOf(true)
        val given = mutableListOf<PersonalMemoryState>()
        compose.setContent {
            ModelRigTheme(dark = true) {
                if (open.value) for (base in listOf("http://rig:1", "http://other:1", "http://rig:1")) {
                    val state = androidx.compose.runtime.remember { desk.Loan(base, "x") }.state
                    androidx.compose.runtime.SideEffect { given += state }
                    PersonalMemoryContent(rig, onBack = {}, state = state)
                }
            }
        }
        compose.waitForIdle()
        assertTrue(given[0] === given[2] && given[0] !== given[1])
        assertEquals("read once for each", 2, rig.asked.size)
        open.value = false
        compose.waitForIdle()
        compose.runOnUiThread {
            val anew = desk.take("http://rig:1", "x")
            assertTrue("all of them have given it back", anew !== given[0])
            desk.back(anew)
        }
    }

    // The app's own way in borrows the state of the pairing, and gives it back.
    @Test
    fun theAppsScreenHasTheStateOnLoan() {
        val base = "http://127.0.0.1:1"
        val store = dk.ternedal.modelrig.data.TokenStore(compose.activity).apply { baseUrl = base }
        val open = androidx.compose.runtime.mutableStateOf(true)
        compose.setContent { ModelRigTheme(dark = true) { if (open.value) dk.ternedal.modelrig.ui.PersonalMemoryScreen(store, onBack = {}) } }
        compose.waitForIdle()
        fun holders() = compose.runOnUiThread<Int> { PersonalMemoryDesk.app.run { take(base, "").let { it.holders.also { _ -> back(it) } } } }
        assertEquals("the screen and this one", 2, holders())
        open.value = false
        compose.waitForIdle()
        assertEquals("only this one", 1, holders())
    }

    private val shown = androidx.compose.runtime.mutableStateOf<Pair<PersonalMemoryState, PersonalMemoryApi>?>(null)

    // Opened while a change from an earlier opening is at the rig, and nobody hears the end of it.
    @Test
    fun theScreenSaysThatItWaitsAndThatTheListMayBeFromBefore() {
        val rig = Rig(listOf(item(1, "Solsikke"), item(2, "Misser")))
        val held = Held()
        val state = PersonalMemoryState(held)
        rig.changeProblem = MemoryProblem.UNKNOWN
        val open = androidx.compose.runtime.mutableStateOf(true)
        compose.setContent { ModelRigTheme(dark = true) { if (open.value) PersonalMemoryContent(rig, onBack = {}, state = state) } }
        fun answer() { compose.waitForIdle(); compose.runOnUiThread { held.run() }; compose.waitForIdle() }
        text(PersonalMemoryText.LOADING).assertIsDisplayed()
        answer()
        gone(PersonalMemoryText.LOADING)
        compose.onAllNodesWithText(PersonalMemoryText.FORGET)[0].performClick()
        compose.waitForIdle()
        compose.onAllNodesWithText(PersonalMemoryText.FORGET)[2].performClick()
        compose.waitForIdle()
        val atTheRig = java.util.concurrent.CountDownLatch(1)
        val go = java.util.concurrent.CountDownLatch(1)
        rig.beforeChange = { atTheRig.countDown(); go.await(20, java.util.concurrent.TimeUnit.SECONDS) }
        val worker = kotlin.concurrent.thread { held.run() }
        assertTrue(atTheRig.await(20, java.util.concurrent.TimeUnit.SECONDS))
        open.value = false
        compose.waitForIdle()
        open.value = true
        compose.waitForIdle()
        text(PersonalMemoryText.WAITING).assertIsDisplayed()
        gone("Solsikke")
        assertTrue("and the list is not asked for yet", held.waiting.isEmpty())
        go.countDown()
        worker.join()
        compose.waitUntil("the list is asked for", 10_000) { compose.waitForIdle(); held.waiting.isNotEmpty() }
        answer()
        gone(PersonalMemoryText.WAITING)
        text("Solsikke").assertIsDisplayed()
        text(PersonalMemoryText.EARLIER_FORGET + PersonalMemoryText.of(MemoryProblem.UNKNOWN, true)).assertIsDisplayed()
        text(PersonalMemoryText.UNSETTLED).assertIsDisplayed()
        // What came of it has been said now; that nobody knows is said until it is known.
        open.value = false
        compose.waitForIdle()
        open.value = true
        answer()
        text(PersonalMemoryText.UNSETTLED).assertIsDisplayed()
        gone(PersonalMemoryText.EARLIER_FORGET)
    }
}

/** The lines the screen shows, as [PersonalMemoryContent] puts them together. */
internal val PersonalMemoryState.error get() = trouble ?: said?.takeIf { it.bad }?.now
internal val PersonalMemoryState.notice get() = said?.takeIf { !it.bad }?.let { it.now + if (lookedAgain) " " + PersonalMemoryText.READ_AGAIN else "" }
