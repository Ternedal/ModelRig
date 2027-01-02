package dk.ternedal.modelrig.ui.chat

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.unit.dp
import com.github.takahirom.roborazzi.RobolectricDeviceQualifiers
import com.github.takahirom.roborazzi.captureRoboImage
import dk.ternedal.modelrig.ui.theme.KalivTheme
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * Skaerm 1 (Tom-tilstand) samlet 1:1 — baseline sammenlignes visuelt mod
 * mockup-kontaktarkets skaerm 1 i begge temaer (DDR-001-afvigelser undtaget).
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [36], qualifiers = RobolectricDeviceQualifiers.Pixel6)
class ChatScreen1ScreenshotTest {

    @get:Rule
    val compose = createComposeRule()

    @Composable
    private fun Screen1(last: String? = null, keyboard: Boolean = false) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .background(KalivTheme.colors.background),
        ) {
            Spacer(Modifier.height(12.dp)) // statusbar-zone (systemets i drift)
            ChatTopBar(leading = Leading("Åbn menu", dk.ternedal.modelrig.R.drawable.ic_kaliv_menu) {}, onOverflow = {})
            ChatChipRow(modelLabel = "qwen3:14b", onModel = {}, onRag = {}, onTools = {})
            ChatEmptyState(
                source = dk.ternedal.modelrig.logic.AnswerSource.LOCAL,
                suggestions = listOf(
                    "Opsumm\u00e9r et dokument",
                    "Forklar en fejl i min kode",
                    "Udkast til en e-mail",
                ),
                onSuggestion = {},
                modifier = Modifier.weight(1f),
                last = last?.let { dk.ternedal.modelrig.data.ChatDb.Continue(1, it) },
            )
            ChatComposer(
                text = "",
                placeholder = "Skriv til Kaliv \u2026",
                onAttach = {},
                onMic = {},
                onSend = {},
                sendEnabled = false,
            )
            Spacer(Modifier.height(if (keyboard) 320.dp else 10.dp))
        }
    }

    @Test
    fun screen1Dark() {
        compose.setContent { ModelRigTheme(dark = true) { Screen1() } }
        compose.onRoot().captureRoboImage()
    }

    @Test
    fun screen1Light() {
        compose.setContent { ModelRigTheme(dark = false) { Screen1() } }
        compose.onRoot().captureRoboImage()
    }

    /** U5-V4b: with a conversation to go on with; the long title is cut to one line. */
    @Test
    fun screen1ContinueDark() {
        compose.setContent { ModelRigTheme(dark = true) { Screen1("Ferie på Bornholm med to børn, en hund og tre cykler") } }
        compose.onRoot().captureRoboImage()
    }

    @Test
    fun screen1ContinueLight() {
        compose.setContent { ModelRigTheme(dark = false) { Screen1("Ferie på Bornholm") } }
        compose.onRoot().captureRoboImage()
    }

    /** With about the room a keyboard takes: the ankh is gone, and the rest scrolls. */
    @Test
    fun screen1ContinueAboveTheKeyboard() {
        compose.setContent { ModelRigTheme(dark = true) { Screen1("Ferie på Bornholm", keyboard = true) } }
        compose.onRoot().captureRoboImage()
    }
}
