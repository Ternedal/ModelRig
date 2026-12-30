package dk.ternedal.modelrig.ui.chat

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.assertHasClickAction
import androidx.compose.ui.test.getBoundsInRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.github.takahirom.roborazzi.RobolectricDeviceQualifiers
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.logic.AnswerSource
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** U5-V4b: the start screen in the space it is given, down to what a keyboard leaves of a small phone. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [36], qualifiers = RobolectricDeviceQualifiers.Pixel6)
class StartScreenSpaceTest {
    @get:Rule
    val compose = createComposeRule()

    private val cards = listOf("Opsummér et dokument", "Forklar en fejl i min kode", "Udkast til en e-mail")
    private val pressed = mutableListOf<String>()

    private fun show(height: Dp, fontScale: Float = 1f, last: String? = "Ferie på Bornholm") = compose.setContent {
        CompositionLocalProvider(LocalDensity provides Density(LocalDensity.current.density, fontScale)) {
            ModelRigTheme(dark = true) {
                Column(Modifier.fillMaxWidth().height(height)) {
                    ChatEmptyState(
                        AnswerSource.LOCAL, cards, { pressed += it }, Modifier.weight(1f),
                        last = last?.let { ChatDb.Continue(1, it) }, onContinue = { pressed += "last" },
                    )
                }
            }
        }
    }

    /** Whole, inside the space, and it answers: a card that was cut or squeezed does not. */
    private fun reachAll(height: Dp) {
        for (text in listOf("Ferie på Bornholm") + cards) {
            val b = compose.onNodeWithText(text).performScrollTo().assertHasClickAction().getBoundsInRoot()
            assertTrue("$text is ${b.bottom - b.top} high", b.bottom - b.top >= 47.5.dp)
            assertTrue("$text: ${b.top}..${b.bottom} of $height", b.top >= (-0.5).dp && b.bottom <= height + 0.5.dp)
            compose.onNodeWithText(text).performClick()
        }
        assertEquals(listOf("last") + cards, pressed)
    }

    @Test
    fun everyCardIsReachedAboveTheKeyboard() {
        show(220.dp)
        reachAll(220.dp)
        compose.onAllNodesWithTag(START_ANKH).fetchSemanticsNodes().let { assertEquals("the ankh gives way", 0, it.size) }
    }

    @Test
    fun everyCardIsReachedAboveTheKeyboardWithTextAtTwiceTheSize() {
        show(220.dp, fontScale = 2f)
        reachAll(220.dp)
    }

    @Test
    fun withRoomEnoughAllIsSeenAndCentred() {
        show(640.dp)
        val top = compose.onNodeWithTag(START_ANKH).getBoundsInRoot().top
        val bottom = compose.onNodeWithText(cards.last()).getBoundsInRoot().bottom
        assertTrue("$top above, ${640.dp - bottom} below", top > 0.dp && kotlin.math.abs((top - (640.dp - bottom)).value) < 1.5f)
    }

    @Test
    fun nothingToGoOnWithIsNotOffered() {
        show(640.dp, last = null)
        assertEquals(0, compose.onAllNodesWithText("Fortsæt", substring = true).fetchSemanticsNodes().size)
    }

    /** P2.1 on #2788: the offer changes, and the old card is pressed before it is drawn again. */
    @Test
    fun aPressIsForTheConversationTheCardShowed() {
        var offer by mutableStateOf(ChatDb.Continue(1, "Ferie"))
        val got = mutableListOf<ChatDb.Continue>()
        compose.setContent {
            ModelRigTheme(dark = true) {
                ChatEmptyState(AnswerSource.LOCAL, cards, {}, last = offer, onContinue = { got += it })
            }
        }
        val press = compose.onNodeWithText("Ferie").fetchSemanticsNode().config[SemanticsActions.OnClick].action!!
        compose.runOnUiThread {
            offer = ChatDb.Continue(2, "Skat")
            press()
        }
        compose.waitForIdle()
        assertEquals(listOf(ChatDb.Continue(1, "Ferie")), got)
        compose.onNodeWithText("Skat").performClick()
        assertEquals(2L, got.last().id)
    }

    @Test
    fun aConversationWithoutATitleIsStillNamed() {
        show(640.dp, last = "")
        compose.onNodeWithText("(uden titel)").performClick()
        assertEquals(listOf("last"), pressed)
    }
}
