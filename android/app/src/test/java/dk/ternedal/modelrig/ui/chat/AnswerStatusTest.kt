package dk.ternedal.modelrig.ui.chat

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import com.github.takahirom.roborazzi.RobolectricDeviceQualifiers
import dk.ternedal.modelrig.logic.TurnStatus
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** The status in the empty answer: always words, and motion only while a request is out. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [36], qualifiers = RobolectricDeviceQualifiers.Pixel6)
class AnswerStatusTest {

    @get:Rule
    val compose = createComposeRule()

    private fun message(status: String, text: String = "", motion: Boolean = false) = compose.setContent {
        ModelRigTheme(dark = true) {
            AssistantMessage(
                ChatMessageUi(isUser = false, text = text, streaming = true),
                thinking = { AnswerStatus(status, motion = motion) },
            )
        }
    }

    @Test
    fun theStatusIsWordsOnThisAndroidVersion() {
        message(TurnStatus.RAG)
        compose.onNodeWithText(TurnStatus.RAG).assertIsDisplayed()
    }

    @Test
    fun aTurnNotSentYetNeitherThinksNorWrites() {
        message(TurnStatus.PREPARING)
        compose.onNodeWithText(TurnStatus.PREPARING).assertIsDisplayed()
        compose.onNodeWithText(TurnStatus.THINKING).assertDoesNotExist()
        compose.onNodeWithText("skriver \u2026").assertDoesNotExist()
    }

    @Test
    fun theFirstWordsReplaceTheStatus() {
        message(TurnStatus.THINKING, text = "Hej")
        compose.onNodeWithText("skriver \u2026").assertIsDisplayed()
        compose.onNodeWithText(TurnStatus.THINKING).assertDoesNotExist()
    }

    @Test
    fun theMovingFormStillShowsTheWords() {
        message(TurnStatus.THINKING, motion = true)
        compose.onNodeWithText(TurnStatus.THINKING).assertIsDisplayed()
    }

    @Test
    fun theMarkMovesOnlyWhileARequestIsOutAndAnimationsAreOn() {
        assertTrue(answerMarkMoves(TurnStatus.THINKING, motion = true))
        assertFalse(answerMarkMoves(TurnStatus.THINKING, motion = false))
        assertFalse(answerMarkMoves(TurnStatus.PREPARING, motion = true))
    }
}
