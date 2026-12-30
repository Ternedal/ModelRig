package dk.ternedal.modelrig.ui.chat

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.platform.ClipboardManager
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.test.click
import androidx.compose.ui.test.getBoundsInRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.dp
import com.github.takahirom.roborazzi.RobolectricDeviceQualifiers
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** The chat's icon buttons: 48 dp each, side by side without overlap, and named. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [36], qualifiers = RobolectricDeviceQualifiers.Pixel6)
class ChatTouchTargetTest {

    @get:Rule
    val compose = createComposeRule()

    private fun bounds(name: String) = compose.onNodeWithContentDescription(name).getBoundsInRoot()

    private fun assertFull(name: String) {
        val b = bounds(name)
        // Half a pixel of rounding at this density.
        assertTrue("$name: ${b.right - b.left} x ${b.bottom - b.top}", b.right - b.left >= 47.5.dp && b.bottom - b.top >= 47.5.dp)
    }

    @Test
    fun theComposersButtonsAreFullTargets() {
        var mic = 0
        compose.setContent {
            ModelRigTheme(dark = true) {
                ChatComposer("", "Skriv", onAttach = {}, onMic = { mic++ }, onSend = {}, sendEnabled = false)
            }
        }
        assertFull("Vedh\u00e6ft")
        assertFull("Stemme")
        assertTrue("the microphone reaches into Send", bounds("Stemme").right <= bounds("Send").left)
        compose.onNodeWithContentDescription("Stemme").performClick()
        assertEquals(1, mic)
    }

    @Test
    fun anAnswersActionsAreFullTargetsWithoutOverlap() {
        compose.setContent {
            ModelRigTheme(dark = true) {
                Column { AssistantMessage(ChatMessageUi(isUser = false, text = "Hej"), onRetry = {}) }
            }
        }
        assertFull("Kopi\u00e9r svar")
        assertFull("Genk\u00f8r")
        assertTrue(bounds("Kopi\u00e9r svar").right <= bounds("Genk\u00f8r").left + 0.5.dp)
    }

    /** Review 6558724945 on #2687: in the real list, on a phone, no part of a target is off the screen. */
    @Test
    fun anAnswersActionsAreReachedToTheirEdgesOnAPhone() {
        var copied = 0
        var retried = 0
        val clipboard = object : ClipboardManager {
            override fun setText(annotatedString: AnnotatedString) { copied++ }
            override fun getText(): AnnotatedString? = null
        }
        compose.setContent {
            ModelRigTheme(dark = true) {
                CompositionLocalProvider(LocalClipboardManager provides clipboard) {
                    ReadingList(rememberLazyListState(), Modifier.fillMaxSize()) {
                        item { AssistantMessage(ChatMessageUi(isUser = false, text = "Hej"), onRetry = { retried++ }) }
                    }
                }
            }
        }
        val screen = compose.onRoot().getBoundsInRoot()
        for (name in listOf("Kopi\u00e9r svar", "Genk\u00f8r")) {
            assertFull(name)
            val b = bounds(name)
            assertTrue("$name: ${b.left}..${b.right} of ${screen.right}", b.left >= screen.left && b.right <= screen.right)
            compose.onNodeWithContentDescription(name).performTouchInput { click(Offset(1f, centerY)) }
            compose.onNodeWithContentDescription(name).performTouchInput { click(Offset(right - 2f, centerY)) }
        }
        assertEquals("copy, at its left and right edge", 2, copied)
        assertEquals("retry, at its left and right edge", 2, retried)
    }

    @Test
    fun stopIsNamedWhileAnAnswerRuns() {
        var stopped = 0
        compose.setContent {
            ModelRigTheme(dark = true) {
                ChatComposer("", "Skriv", null, null, onSend = {}, sendEnabled = false, busy = true, onStop = { stopped++ })
            }
        }
        compose.onNodeWithContentDescription("Stop svaret").performClick()
        assertEquals(1, stopped)
    }
}
