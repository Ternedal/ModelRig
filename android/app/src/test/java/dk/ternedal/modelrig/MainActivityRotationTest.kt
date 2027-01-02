package dk.ternedal.modelrig

import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.performTextInput
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.data.TokenStore
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config

/**
 * U5-V7b: the real activity, with the real manifest, is turned. If Android starts it again,
 * everything that lives in the screen is gone: what was typed, the answer being written, a card
 * waiting for an answer. No rig is paired here, so what is typed is the pairing code.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w800dp-h1280dp-port-hdpi")
class MainActivityRotationTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    private val context: Context = ApplicationProvider.getApplicationContext()
    private lateinit var app: ActivityController<MainActivity>

    @Before
    fun open() {
        context.deleteDatabase("modelrig.db")
        TokenStore(context).onboardingSeen = true
        app = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_MAIN)).setup()
        compose.waitUntil(10_000) { compose.onAllNodes(hasSetTextAction()).fetchSemanticsNodes().size >= 3 }
    }

    @After
    fun close() {
        app.pause().stop().destroy()
        context.deleteDatabase("modelrig.db")
    }

    /** What Android reports; Robolectric restarts the activity unless its manifest handles it. */
    private fun change(edit: Configuration.() -> Unit) {
        val next = Configuration(app.get().resources.configuration).apply(edit)
        app.configurationChange(next)
        compose.waitForIdle()
    }

    private fun survives(what: String, edit: Configuration.() -> Unit) {
        val before = app.get()
        compose.onNode(hasSetTextAction() and hasText("XXXX-XXXX")).performTextInput("ABCD-1234")
        change(edit)
        assertSame("$what started the app again", before, app.get())
        assertEquals("$what lost what was typed", 1, compose.onAllNodesWithText("ABCD-1234").fetchSemanticsNodes().size)
    }

    @Test
    fun turningTheTabletKeepsWhatIsOnTheScreen() = survives("turning") {
        orientation = Configuration.ORIENTATION_LANDSCAPE
        screenWidthDp = 1280
        screenHeightDp = 800
    }

    @Test
    fun sharingTheScreenWithAnotherAppKeepsWhatIsOnTheScreen() = survives("split screen") {
        screenWidthDp = 400
        smallestScreenWidthDp = 400
        screenLayout = (screenLayout and Configuration.SCREENLAYOUT_SIZE_MASK.inv()) or Configuration.SCREENLAYOUT_SIZE_NORMAL
    }

    @Test
    fun aKeyboardThatIsConnectedKeepsWhatIsOnTheScreen() = survives("a keyboard") {
        keyboard = Configuration.KEYBOARD_QWERTY
        keyboardHidden = Configuration.KEYBOARDHIDDEN_NO
        hardKeyboardHidden = Configuration.HARDKEYBOARDHIDDEN_NO
    }
}
