package dk.ternedal.modelrig.ui

import android.content.Context
import android.content.Intent
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.data.TokenStore
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** U5-V6d: Android's own Back goes where the arrow on the screen goes, and not out of the app. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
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
            assertEquals("$screen", want, backFrom(screen, hasSource = { true }))
        }
        assertEquals("nothing to chat with", null, backFrom(Screen.Setup, hasSource = { false }))
    }

    /** The real app. Without a rig only the scanner can be reached from here. */
    @Test
    fun backFromTheScannerStaysInTheApp() {
        val context: Context = ApplicationProvider.getApplicationContext()
        context.deleteDatabase("modelrig.db")
        TokenStore(context).onboardingSeen = true
        val app = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_MAIN)).setup()
        val fields = { compose.onAllNodes(hasSetTextAction()).fetchSemanticsNodes().size }
        compose.waitUntil(10_000) { fields() >= 3 }

        compose.onNodeWithText("Skan QR fra riggen").performScrollTo().performClick()
        compose.waitForIdle()
        assertEquals("on the scanner", 1, compose.onAllNodesWithText("Skan QR").fetchSemanticsNodes().size)

        compose.runOnUiThread { app.get().onBackPressedDispatcher.onBackPressed() }
        compose.waitForIdle()
        assertFalse("Back left the app", app.get().isFinishing)
        assertEquals("back at pairing", true, fields() >= 3)

        app.pause().stop().destroy()
        context.deleteDatabase("modelrig.db")
    }
}
