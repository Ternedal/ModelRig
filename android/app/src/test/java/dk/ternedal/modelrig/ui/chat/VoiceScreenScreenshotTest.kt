package dk.ternedal.modelrig.ui.chat

import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshots.Snapshot
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.assertHasClickAction
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.unit.Density
import com.github.takahirom.roborazzi.RobolectricDeviceQualifiers
import com.github.takahirom.roborazzi.captureRoboImage
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** U5-V8b: the voice screen's four states against the approved design. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [36], qualifiers = RobolectricDeviceQualifiers.Pixel6)
class VoiceScreenScreenshotTest {
    @get:Rule
    val compose = createComposeRule()

    private var taps = 0
    private var closed = 0

    private fun show(state: VoiceState, dark: Boolean = true, font: Float = 1f, cloud: Boolean = false, error: String? = null, saying: String = SAID) =
        compose.setContent {
            val d = LocalDensity.current
            CompositionLocalProvider(LocalDensity provides Density(d.density, font)) {
                ModelRigTheme(dark = dark) {
                    VoiceOverlayContent(
                        state, cloud, heard = "Hvordan undgår jeg underventil?", saying = saying, error = error,
                        onMainTap = { taps++ }, onClose = { closed++ }, motion = false,
                    )
                }
            }
        }

    private fun picture() = compose.onRoot().captureRoboImage()

    @Test fun readyDark() { show(VoiceState.READY); picture() }
    @Test fun listeningDark() { show(VoiceState.LISTENING); picture() }
    @Test fun thinkingDark() { show(VoiceState.THINKING); picture() }
    @Test fun speakingDark() { show(VoiceState.SPEAKING); picture() }
    @Test fun speakingLight() { show(VoiceState.SPEAKING, dark = false); picture() }
    @Test fun listeningLightCloud() { show(VoiceState.LISTENING, dark = false, cloud = true); picture() }
    @Test fun errorLargeText() { show(VoiceState.READY, font = 2f, error = "Rig'en gemte ikke stemmeturen i samtalen. Prøv igen."); picture() }

    @Config(sdk = [36], qualifiers = "w891dp-h411dp-land-xxhdpi")
    @Test fun speakingOnItsSide() { show(VoiceState.SPEAKING); picture() }

    /** Whatever the words need, the button and the way out are there. */
    @Config(sdk = [36], qualifiers = "w640dp-h320dp-land-xhdpi")
    @Test fun aSmallPhoneOnItsSideWithLargeText() {
        show(VoiceState.SPEAKING, font = 2f, saying = SAID.repeat(6))
        compose.onNodeWithText("Tryk for at afbryde").assertIsDisplayed().assertHasClickAction().performClick()
        compose.onNodeWithContentDescription("Luk stemme").assertIsDisplayed().performClick()
        assertEquals(1 to 1, taps to closed)
        compose.onNodeWithText("Kaliv").performScrollTo().assertIsDisplayed()
    }

    /** Between two sentences the words go at once; the state only when it lasts. An open microphone never waits. */
    @Test
    fun aBreathIsNotANewThought() {
        var state by mutableStateOf(VoiceState.SPEAKING)
        fun now(next: VoiceState) { compose.runOnUiThread { state = next; Snapshot.sendApplyNotifications() } }
        compose.mainClock.autoAdvance = false
        compose.setContent {
            ModelRigTheme(dark = true) {
                VoiceOverlayContent(state, false, heard = "Hvad?", saying = SAID, error = null, onMainTap = {}, onClose = {}, motion = false)
            }
        }
        compose.mainClock.advanceTimeBy(100)
        compose.onNodeWithText(SAID).assertExists()
        now(VoiceState.THINKING)
        compose.mainClock.advanceTimeBy(200)
        compose.onNodeWithText("Taler").assertExists()
        compose.onNodeWithText(SAID).assertDoesNotExist()
        compose.mainClock.advanceTimeBy(400)
        compose.onNodeWithText("Tænker").assertExists()
        now(VoiceState.SPEAKING)
        compose.mainClock.advanceTimeBy(100)
        now(VoiceState.LISTENING)
        compose.mainClock.advanceTimeBy(50)
        compose.onNodeWithText("Lytter").assertExists()
        now(VoiceState.SPEAKING)
        compose.mainClock.advanceTimeBy(100)
        now(VoiceState.THINKING)
        compose.mainClock.advanceTimeBy(100)
        now(VoiceState.READY)
        compose.mainClock.advanceTimeBy(50)
        compose.onNodeWithText("Klar").assertExists()
    }

    @Test
    fun theOpenMicrophoneIsSaidFirst() {
        for (busy in listOf(false, true)) for (speaking in listOf(false, true))
            assertEquals(VoiceState.LISTENING, VoiceState.of(recording = true, busy = busy, speaking = speaking))
        assertEquals(VoiceState.SPEAKING, VoiceState.of(false, busy = true, speaking = true))
        assertEquals(VoiceState.THINKING, VoiceState.of(false, busy = true, speaking = false))
        assertEquals(VoiceState.READY, VoiceState.of(false, busy = false, speaking = false))
    }

    private companion object { const val SAID = "Hold gæringstemperaturen stabil, og giv gæren tid nok." }
}
