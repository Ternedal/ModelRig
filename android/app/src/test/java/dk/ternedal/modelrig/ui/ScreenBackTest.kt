package dk.ternedal.modelrig.ui

import android.content.Context
import android.content.Intent
import androidx.compose.ui.test.assertWidthIsAtLeast
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.unit.dp
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.data.FakeKeystore
import dk.ternedal.modelrig.data.TokenStore
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config

/** U5-V6d: Android's own Back goes where the arrow on the screen goes, and not out of the app. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w411dp-h891dp-xxhdpi")
class ScreenBackTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    @Test
    fun everyScreenHasItsPlace() {
        val out = setOf(Screen.Splash, Screen.Chat, Screen.Onboarding)
        val toSetup = setOf(Screen.QrScan, Screen.ControlCenter)
        for (screen in Screen.entries) {
            val want = when (screen) {
                in out -> null
                in toSetup -> Screen.Setup
                else -> Screen.Chat
            }
            assertEquals("$screen", want, backFrom(screen, hasSource = true))
        }
        assertEquals("nothing to chat with", null, backFrom(Screen.Setup, hasSource = false))
    }

    private val context: Context = ApplicationProvider.getApplicationContext()
    private lateinit var app: ActivityController<MainActivity>

    @Before
    fun clean() {
        FakeKeystore.install()
        context.deleteDatabase("modelrig.db")
        TokenStore(context).onboardingSeen = true
        TokenStore(context).lastUpdateCheckAt = System.currentTimeMillis() // no update check from a test
    }

    @After
    fun close() {
        if (::app.isInitialized) app.pause().stop().destroy()
        FakeKeystore.remove()
        context.deleteDatabase("modelrig.db")
    }

    private fun shown(text: String) = compose.onAllNodesWithText(text).fetchSemanticsNodes().isNotEmpty()

    private fun until(text: String) = compose.waitUntil("\"$text\" is shown", 10_000) { shown(text) }

    private fun back() {
        compose.runOnUiThread { app.get().onBackPressedDispatcher.onBackPressed() }
        compose.waitForIdle()
    }

    /** True when the app has no use for Back itself: then Android takes the user out of it. */
    private fun backLeavesTheApp() = !app.get().onBackPressedDispatcher.hasEnabledCallbacks()

    private fun open() {
        app = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_MAIN)).setup()
    }

    /** The app with what is stored, from the chat into Indstillinger. */
    private fun settings(rig: Boolean, cloud: Boolean) {
        val store = TokenStore(context)
        // Nothing listens on that port, so no request gets anywhere.
        if (rig) assertTrue(store.saveRigConnection("http://127.0.0.1:1", "token"))
        if (cloud) assertTrue(store.saveCloudConfiguration("key", "m"))
        open()
        until("Hvad kan jeg hjælpe med?")
        assertTrue("from the chat Back leaves the app", backLeavesTheApp())
        compose.onNodeWithContentDescription("Åbn menu").performClick()
        until("Indstillinger")
        compose.onNodeWithText("Indstillinger").performScrollTo().performClick()
        until("Ollama Cloud")
        assertTrue(shown(TO_CHAT))
        assertFalse(backLeavesTheApp())
    }

    private fun clearCloud() {
        compose.onNodeWithText("Ollama Cloud").performScrollTo().performClick()
        until("Ryd")
        compose.onNodeWithText("Ryd").performScrollTo().performClick()
        compose.waitForIdle()
    }

    private fun clearRig() {
        // It once had no width, so nobody could press it.
        compose.onNodeWithText("Afbryd").performScrollTo().assertWidthIsAtLeast(48.dp).performClick()
        compose.waitForIdle()
    }

    private fun theChatIsShown() {
        until("Hvad kan jeg hjælpe med?")
        assertFalse(app.get().isFinishing)
    }

    @Test
    fun withNothingLeftNeitherBackNorTheArrowLeadsToTheChat() {
        settings(rig = false, cloud = true)
        clearCloud()
        assertFalse("the arrow is still there", shown(TO_CHAT))
        assertTrue("Back still leads to the chat", backLeavesTheApp())
    }

    @Test
    fun withTheLastRigGoneToo() {
        settings(rig = true, cloud = false)
        clearRig()
        assertFalse(shown(TO_CHAT))
        assertFalse("the Control Center needs the rig", shown(CONTROL))
        assertTrue(backLeavesTheApp())
    }

    @Test
    fun theRigIsEnoughWhenTheCloudIsGone() {
        settings(rig = true, cloud = true)
        clearCloud()
        assertTrue(shown(TO_CHAT))
        back()
        theChatIsShown()
    }

    @Test
    fun theCloudIsEnoughWhenTheRigIsGone() {
        settings(rig = true, cloud = true)
        assertTrue(shown(CONTROL))
        clearRig()
        assertTrue(shown(TO_CHAT))
        assertFalse("the Control Center needs the rig", shown(CONTROL))
        back()
        theChatIsShown()
    }

    @Test
    fun backFromTheControlCenterLeadsToTheSettings() {
        settings(rig = true, cloud = false)
        compose.onNodeWithText(CONTROL).performScrollTo().performClick()
        compose.waitForIdle()
        assertFalse(shown("Din rig"))
        back()
        until("Din rig")
        assertTrue(shown(TO_CHAT))
    }

    @Test
    fun backFromTheScannerStaysInTheApp() {
        open()
        until("Skan QR fra riggen")
        assertTrue("nothing to go back to", backLeavesTheApp())
        compose.onNodeWithText("Skan QR fra riggen").performScrollTo().performClick()
        until("Skan QR")
        back()
        until("Skan QR fra riggen")
        assertFalse(app.get().isFinishing)
    }

    private companion object {
        const val TO_CHAT = "Til chat →"
        const val CONTROL = "Åbn Control Center"
    }
}
